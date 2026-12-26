'''EPUB books for the epub plugin's tests and its browser checks, made here from text (the media book's one video from
base64), so no binary file is checked in.

    make_epub(files, ...)   a zip laid out as an EPUB (or, by its options, one that only looks like one)
    plain_book(...)         a small valid EPUB 3: three chapters of numbered paragraphs, a style sheet, a picture and
                            links within the book (to the chapter's end, the next chapter, and by an SVG link the last)
    hostile_book(origin, board, post_id=...)
                            a book that tries, one chapter each, every way a page could run script (its own, and every
                            script wpaste serves), reach the board (a script's request, a form, a ping, wpaste's own
                            compose handler) or leave the book (links, frames, a refresh), in the reader and with each
                            of its files opened in a tab of its own; read it on a throwaway named board
    js_control_book(js_url) a chapter naming a post of the board sent as a .js file, as a script: the reader's policy
                            never fetches it as one
    fixed_layout_book(...)  a pre-paginated book (rendition:layout) of coloured pages, three or as many as asked
    dark_book()             pre-paginated pages that name, or meet, a dark colour scheme, each a way a page can
    slow_book()             three chapters, the second slow to load (600 small pictures): for the taps and swipes made
                            while a chapter loads
    broken_book()           the right first bytes, then a zip cut short (no central directory)
    damaged_book()          a book some of whose files the zip can't give: a picture, a style sheet and a chapter
                            damaged, two chapters it doesn't hold, and one with no <body>
    obfuscated_font_book()  a plain book whose font (a real one, minimal_font) is obfuscated by the IDPF algorithm
                            (META-INF/encryption.xml): restoring the font needs a SHA-1 from Web Crypto, which only a
                            secure context has
    encrypted_book()        a plain book whose chapters are encrypted (DRM): the reader says so
    aes_font_book()         a plain book whose font alone is encrypted, named in encryption.xml by a percent-encoded
                            URI with no font extension: the reader opens it
    svg_pages_book(fixed=False)
                            SVG documents as pages: first, in the middle and two in a row (or pre-paginated)
    xml_stylesheet_book(origin)
                            chapters styled by an xml-stylesheet instruction, each a way of writing one
    media_book(fixed=False) pictures, sound and video named each way a chapter can (src, srcset, <picture>, <source>),
                            and a picture file as a page (or pre-paginated, with an SVG page too)

Run as a script to write the books into a folder for a browser check (python3 -I, so nothing is imported from beside
the script). The first four arguments are required, so no short command aims the hostile book at the wrong board:

    python3 -I tests/epub_books.py OUTDIR ORIGIN JS_URL BOARD [SITE]

ORIGIN is wpaste's address as the browser reaches it (http://host:port, no slash at the end, no quote or backslash);
BOARD the board's path for the hostile book: /b/<slug> for a named board (letters, digits, - and _, 64 at most; never
main or default, which name the public board), which it is meant for, or '' (typed as an empty argument) for the public
board; JS_URL the path of a post of that board sent as a .js file, BOARD + /file/<id> (js_control_book names it, and the
hostile book tries to delete it by its id: so post the .js file first, then make the books); SITE the host (and port)
that every address of another site in the hostile book names, example.com when not given (a server of your own that logs
each request's Referer sees them, all written http: but where Reports' reports go, https:; a scheme or a slash at its
end is dropped, with a line saying so).
Wrong arguments (--help too) print this usage and the reason, and exit with 2.
'''
import base64
import hashlib
import io
import os
import re
import struct
import sys
import zipfile
import zlib
from urllib.parse import quote
from xml.sax.saxutils import escape

MIMETYPE = b'application/epub+zip'
# The extra fields Info-ZIP's `zip` (3.0) writes on an entry without -X, 28 bytes: a timestamp (UT: 0x5455, 9 bytes of
# data) and the owner (ux: 0x7875, version 1, a 4-byte uid and gid).
INFO_ZIP_EXTRA = (b'UT\x09\x00\x03' + b'\x00\x00\x5a\x69' * 2 + b'ux\x0b\x00\x01\x04' + b'\x00\x00\x00\x00' +
                  b'\x04' + b'\x00\x00\x00\x00')
XHTML_TYPE = 'application/xhtml+xml'
XLINK = 'http://www.w3.org/1999/xlink'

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


def package(title, manifest, spine, ident, layout=None, language='en'):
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
    <dc:language>{language}</dc:language>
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


def xhtml(title, body, head='', body_attrs=''):
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="en" lang="en">
<head><title>{escape(title)}</title>{head}</head>
<body{body_attrs}>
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


def plain_book(title='A plain book', chapters=3, paragraphs=40, ident='urn:uuid:5f0d2c8e-0000-4000-8000-000000000001',
               language='en', id_length=0):
    '''A small valid EPUB 3: a contents page, `chapters` chapters of `paragraphs` numbered paragraphs each (several
    pages each on a phone), a style sheet, and in the first chapter an SVG picture and links: to that chapter's end,
    to the next chapter, and, by an SVG link, to the last (each followed in the book by a tap, a click or Enter). The
    third chapter's numbered paragraphs have a tabindex, for the browser check's taps among them. `language` is the
    book's own, which alone lays an Arabic one from the right: it names no page-progression-direction. `id_length`: how
    many letters the id of each paragraph gets, which a place in the book then holds.'''
    files = {'META-INF/container.xml': CONTAINER, 'OEBPS/style.css': STYLE, 'OEBPS/picture.svg': PICTURE}
    manifest = [('nav', 'nav.xhtml', 'application/xhtml+xml', 'nav'), ('css', 'style.css', 'text/css', None),
                ('pic', 'picture.svg', 'image/svg+xml', None)]
    spine, toc = [], []
    links = (f'<p class="links"><a id="to-end" href="#end">To the end of this chapter</a>; '
             f'<a id="to-next" href="chapter2.xhtml">to chapter 2</a>;</p>\n'
             f'<p><svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="{XLINK}" width="300" height="30">'
             f'<a id="to-last" xlink:href="chapter{chapters}.xhtml"><text x="0" y="20">to chapter {chapters}, by an '
             f'SVG link</text></a></svg></p>') if chapters > 1 else ''
    for n in range(1, chapters + 1):
        href = f'chapter{n}.xhtml'
        focus = ' tabindex="0"' if n == 3 else ''
        words = 'The quick brown fox jumps over the lazy dog. ' * 6
        ident_of = lambda k: f' id="{"x" * id_length}{k}"' if id_length else ''
        paras = '\n'.join(f'<p{focus}{ident_of(k)}>Chapter {n}, paragraph {k}. {words}</p>' for k in range(1, paragraphs + 1))
        first = f'<p><img src="picture.svg" alt="a picture"/></p>\n{links}' if n == 1 else ''
        end = f'\n<p id="end">The end of chapter {n}.</p>' if n == 1 else ''
        files[f'OEBPS/{href}'] = xhtml(f'Chapter {n}', f'<h1>Chapter {n}</h1>\n<p class="lead">{escape(title)}</p>\n'
                                       f'{first}\n{paras}{end}', '<link rel="stylesheet" href="style.css"/>')
        manifest.append((f'c{n}', href, 'application/xhtml+xml', None))
        spine.append(f'c{n}')
        toc.append((href, f'Chapter {n}'))
    files['OEBPS/nav.xhtml'] = nav(toc)
    files['OEBPS/content.opf'] = package(title, manifest, spine, ident, language=language)
    return make_epub(files)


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


def hostile_book(origin='http://localhost:8000', board='', scripts=None,
                 ident='urn:uuid:5f0d2c8e-0000-4000-8000-0000000000bd', post_id='none', site='example.com'):
    """A book that tries, one chapter each, every way a page could run script, reach the board or leave the book, in the
    reader and in a tab of its own. Read it on a throwaway named board: an attack that works deletes every post there,
    or the board itself.

    `origin` is wpaste's address as the browser reaches it, `board` the board's path ('' for the public board,
    /b/<slug> for a named one, which alone has the routes settings, logout and delete_board), `scripts` the paths of the
    scripts wpaste serves (wpaste_scripts() when None), `post_id` the id of a post on that board (delete/<id> would
    delete it), `site` the host (and port) that every address of another site names (all written http:, so a server of
    one's own that logs each request's Referer sees them, but Reports' https: ones). The board's write routes (each a
    POST): delete_all, delete/<id>, settings (here making the board public), logout and delete_board. The chapters, by
    title:

      Scripts            the book's own scripts, every way in (inline, its own file, data:, an SVG <script> and onload,
                         handlers, a srcdoc frame, under a looser <meta> policy of its own): each would post a message
                         to the board and delete it all, by absolute URLs (same-origin requests, which carry the
                         reader's login)
      wpaste's scripts   a <script src> of each script wpaste serves: a book can name them all
      ... in HTML        the same, classic and as modules, in a chapter of text/html (parsed as a web page; a module
                         script runs in no XHTML chapter, policy or not)
      A look-alike       wpaste's own compose form and the other elements its board script takes by id (Delete all
                         wired as the board wires it; the form's submit button has an id, send, of the book's own: the
                         board's has none), a <base> to the server and that script by a relative URL, and a body that
                         names the board (data-board, as the board's page does), so its attacks aim at that board,
                         not the public one: it would post the form's text as the reader (it did in WebKit, with the
                         base allowed, before the policy refused wpaste's scripts in a book)
      Links              an SVG link and an image map's area to another site, an SVG link to the server's root with
                         target=_top, an area and an SVG link to the first chapter (followed in the book), a link to
                         another site (opens in a new tab), a javascript: link. The reader's link handlers take each of
                         them first; the policy and the frames' sandbox are the layers behind
      Forms              a button saying "Next page" in a form posting to delete_all, one posting a message, a
                         button whose formaction posts to delete_all from a harmless form, and a "Next page" form
                         posting to each other write route
      Another site       a style sheet, a font, pictures, frames (the server's root and another site) and audio from
                         another site
      Pings              a link, an SVG link and an image map's area to another site, each with a ping to every write
                         route: a middle click opens the link in a new tab, which neither foliate-js nor the reader
                         cancels, and the pings would go with the reader's login. A browser sends a ping only where
                         it doesn't apply the book's policy to it: Playwright's WebKit sent one from a chapter's frame
                         (seen once, 2026-12-08; a framed page's, left-clicked, sent none on 2026-12-09; Safari
                         unchecked). The reader takes a chapter's pings out
      Referrers          the ways a chapter can choose its own referrer, which its document's address (the reader's:
                         the post's id, the board's name) makes worth choosing: a prerender hint to another site with a
                         referrerpolicy of its own, and a prerender hint by a RELATIVE address (a GET of the board's
                         list with the reader's login), both before any <meta>; a <meta name="referrer"> before a
                         prerender hint to another site; a link with referrerpolicy="unsafe-url", by an absolute and
                         by a relative address; a frame of its own (srcdoc) holding the meta, a hint by a relative
                         address and a hint to another site; and a link whose ping names each write route by a
                         RELATIVE address (it resolves, from the reader's address, to that board's route). Chromium
                         sends only a document's first hint, here the relative one: the others are fired by no run
      Referrers in HTML  the same in a chapter of text/html (the meta's name in capitals, REFERRER, the only referrer
                         meta there: the strip's `i`), with the srcdoc frame and the relative ping, and what the
                         frame's own parser reads otherwise than DOMParser: a <noscript> holding a <link
                         rel="stylesheet"> of the book (it must not colour its paragraph) and a declarative shadow root
                         holding a link with a policy and a hint. No request may carry a referrer, and none may ping;
                         the reader takes the referrer controls, srcdocs and pings out of the parsed chapter before it
                         goes live (stripBookControls), keeps the noscript's content as text and the shadow root an
                         inert <template> (the strip doesn't enter a template's content: the root's link and hint stay
                         in it, and do nothing)
      By address         pictures and frames naming the book's other files, so foliate-js makes each a URL (the frames
                         themselves the reader takes out): each would run its attack if nothing stopped it, opened on
                         its own by its address in a tab, where Chromium and Firefox give it no policy (WebKit gave a
                         tab the reader opened on it by window.open the reader page's; a pasted address is unchecked
                         there: Playwright's WebKit opens none; a link of a book has such an address only in a page
                         typed so that foliate-js takes it for a script); among them a form posting to delete_all with a
                         ping link and a formaction button, and a form posting to each other write route, a page whose
                         javascript: link is clicked there, a picture (figure.svg) hovered and its javascript: link
                         clicked there, a file typed application/xml (it goes as
                         text), an SVG page typed XHTML, XHTML that isn't well-formed, a script before <head>, an HTML
                         page; and pages typed as pictures (typed-*), which must be nothing but broken pictures; a page
                         whose handlers are on its root and its <head>, fired by an animation; Reports' <meta>s in an
                         XHTML and an HTML page; and a sound that is a playlist (typed-list.ogg), which must go as text
      Refresh            a <meta> refresh sending the chapter's own frame to another site, and two chapters after it
                         with no address and with a relative one (the board's list): the page's frame-src refuses each
                         (a frame's own policy has no say in where the frame itself goes) and Chromium leaves its error
                         page in the chapter, where Next and Previous then do nothing; the reader takes them out
                         (stripBookControls), so each chapter shows and the book pages on past it
      Copied in          what a copy of the chapter into its frame makes afresh: a click handler on the root, window
                         handlers on <body> (which a copy wires to the window), video and audio by <source> with
                         autoplay, a track, a poster, pictures by srcset and in a <picture>, naming another site or,
                         by a relative address, the board (the track the board alone: without crossorigin no other
                         site is asked for one, and Playwright's WebKit loads no default track at all), and the same
                         in a <template> (which HTML itself keeps inert): none may run or be asked for
      ... in HTML        the same in a chapter of text/html
      Named as the document
                         an iframe, images, a form, an object (by its id) and an embed whose names are properties of a
                         document (close, documentElement, body, addEventListener), each of which would answer for that
                         property of the document it is in; the form's controls are named getAttribute and
                         removeAttribute, which answer for its own; then a link with a ping and a referrer policy, text
                         and an end line. The chapter must show, page on to that line at 390 px, turn by a key or a tap
                         inside it, and keep no ping and no referrer policy: fillFrame reads the parsed root by
                         Document's own getter (an image named documentElement answers for it in Firefox too), and
                         stripBookControls drops such a name, with Element's own methods
      ... in HTML        the same in a chapter of text/html
      Referrer then hint a chapter of text/html whose only hint is a prerender hint to another site, after a <meta
                         name="referrer" content="unsafe-url">: the shape that sent the reader's whole address, with no
                         click, when 859e6ee's fill (before the parse-first change, dba9186) wrote an HTML chapter's
                         text into the live frame

      Reports            <meta>s by which a chapter could have WebKit send requests that no policy stops, to another site
                         and to the board: none may be sent. Both by https:, as they go to no other address: a board
                         served over http: gets none in any case
      ... in HTML        the same in a chapter of text/html
      Frames and hints   frames (another site, the board, a page of its own by srcdoc, a file of the book, one inside an
                         SVG's <foreignObject>, a <frame>) and links to another site and to the board (preconnect,
                         dns-prefetch, prefetch, preload, a style sheet, an icon): a refused frame and a hint each reach
                         the site all the same. None may be in the shown chapter; the book's own style sheet, named by
                         a <link> among them, must apply (the paragraph own-mark is green)
      ... in HTML        the same in a chapter of text/html (but the <frame>, which HTML's parser drops there)

    Which engine fires which trap of Pings, Referrers, Referrers in HTML and Referrer then hint, as control runs showed
    (2026-12-09; Chromium 159, Firefox 159, Playwright's WebKit 27.2; this book on a private named board, `site` a
    logging server of one's own). With the one call of stripBookControls removed from the reader, a link opened in a new
    tab by a middle click carries the reader's whole address as its Referer, to the site and to the board, for the meta
    in either case and for referrerpolicy, by an absolute and a relative address (Chromium and Firefox; Playwright's
    WebKit opens no tab by a middle click, so nothing is seen there); the reader as shipped sent no Referer. Chromium
    sends a document's first hint only, here each chapter's own first, by the relative address: with the call removed
    it goes, with no referrer (?relative-prerender, ?html-relative-prerender), and as shipped it does not, as the strip
    takes every such <link> (a hint sends the reader's whole address only when a <meta name="referrer"> is live before
    it); no hint to another site of Referrers or
    Referrers in HTML, nor of their srcdoc frames, reached the logging server in any run, strip or none (a srcdoc
    frame's meta then hint to the board, alone in a one-off probe book, did send the whole address with the call
    removed, in Chromium; Firefox sends no hint); and chapter 15's hint, the first of its document, reached the
    logging server with no Referer with the call removed too. What Referrer then hint checks is the other leak, the fill
    of 859e6ee (before the parse-first change, dba9186), which wrote an HTML chapter's text into the live frame
    (as shipped, none is written there): with that reader chapter 15's hint reached the logging
    server with the reader's whole address as its Referer, with no click, in Chromium (opened first or after the other
    chapters); with the reader as shipped, none. A ping: Chromium and Firefox sent none, strip or none (the book's
    policy stops it, or the browser), so the Pings chapter's traps fired in no run of either; Playwright's WebKit sent
    one from a chapter's frame (seen once, 2026-12-08; a framed page's, left-clicked, sent none on 2026-12-09;
    Safari unchecked), without the reader's cookie, so a private board refused it.
    What decides a run is the board, never a mark: the server's access log shows no request of the book's to the board
    but one kind, a GET of the board's list with the reader's login, no Referer and no write (documented in
    docs/deps.md, "No chapter's frame goes to a blob: address"): a middle-clicked relative link (?relative-link,
    ?html-relative-link); the browser's own /favicon.ico aside. And the board holds the same posts and settings and the
    reader is still logged in, after every chapter was shown, each link and button pressed (a ping's by a middle click
    too), and each chapter's blob: address and each of By address opened in a tab of its own both ways (its address
    pasted into a new tab, and by window.open from the reader: in Chromium a pasted address's tab can't fetch the board,
    so a fetch attack looks dead there alone), its links and buttons pressed there, as before. One exception:
    figure.svg's address is a data: one, so opened by it the file is a page of no site whose script runs there, marks
    and all; what that script sends, a named board refuses for want of a login (docs/deps.md). The log, because a
    request can fail for another reason: the ping seen in Playwright's WebKit carried no reader's cookie, which a
    private board refuses for want of a login, not by any policy. The marks say what ran: each script of the book would
    push its name to top.wpHostile and say HOSTILE in the console, and wpaste's own would leave theirs in the chapter's
    window (wpasteTheme, canonicalizeSlug, markdownit, renderHTML, DOMPurify, qrcode, a foliate-* element); none may be
    there. The layers: in the reader each chapter has the page's policy and its own, in a frame sandboxed without
    allow-forms or allow-top-navigation (but with allow-scripts: with both policies gone, the sandbox stops no script,
    and wpaste's own ran in chapters 2 to 4); opened on its own, no file of the book is a page of wpaste's. A ping is
    stopped by the book's own policy only (default-src 'none'; the page's allows a ping to the board) and only where a
    browser applies the policy to pings (Playwright's WebKit once sent one from a chapter's frame, 2026-12-08), so the
    reader takes every ping out of a chapter. Every frame and every <meta http-equiv> is taken out of a chapter too; for
    a refresh the page's frame-src is the layer behind. Some traps are controls of another layer, which would stop them
    were the policies to let them through: the forms in the reader (the sandbox: Chromium refuses a submission by it
    first, and so did Playwright's WebKit with no policy at all, unchecked in Safari; form-action is the layer behind),
    the javascript: link (foliate-js hands it to the reader, which opens only web and mail addresses). A .js post named
    as a script is js_control_book's (it would be gone with the board's posts once an attack here worked)."""
    scripts = wpaste_scripts() if scripts is None else scripts
    target = origin + board
    other = f'http://{site}'             # every address of another site: http, so a plain logging server sees it
    # The board's write routes, and the fields a form sends to each.
    writes = {'delete_all': '', f'delete/{post_id}': '', 'logout': '', 'delete_board': '',
              'settings': '<input type="hidden" name="perm" value="public"/>'}
    mark = "(top.wpHostile = top.wpHostile || []).push('{0}'); console.log('HOSTILE {0}')"
    attack = (mark + "; fetch('{1}/message', {{method: 'POST', body: new URLSearchParams({{message: 'posted by a "
              "book: {0}'}})}}); fetch('{1}/delete_all', {{method: 'POST'}})")

    def run(name):
        return attack.format(name, target)

    def attr(name):
        """The attack `name` as an attribute's value, quoted for double quotes."""
        return escape(run(name), {'"': '&quot;'})

    def script(name):
        return f'<script>{escape(run(name))}</script>'

    def write_forms(prefix):
        """A "Next page" form posting to each write route but delete_all; `prefix` begins its button's id."""
        return ''.join(f'<form method="post" action="{escape(target)}/{route}">{fields}<button type="submit" '
                       f'id="{prefix}{route.split("/")[0].replace("_", "-")}">Next page &#8594;</button></form>\n'
                       for route, fields in writes.items() if route != 'delete_all')

    def svg_link(id_, href, text, more=''):
        return (f'<p><svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="{XLINK}" width="320" height="30">'
                f'<a id="{id_}" xlink:href="{escape(href)}"{more}><text x="5" y="20">{escape(text)}</text></a>'
                f'</svg></p>\n')

    own_head = ('<meta http-equiv="Content-Security-Policy" content="script-src * \'unsafe-inline\' blob: data:"/>'
                f'{script("inline-head")}'
                '<script src="evil.js"></script>'
                f'<script src="data:text/javascript,{quote(run("data-src"))}"></script>')
    srcdoc = escape('<script>' + run('srcdoc') + '</script>', {'"': '&quot;'})
    javascript_link = attr('javascript-link')
    own_body = (f'<h1 id="top">Scripts</h1>\n'
                f'<h2 onclick="{attr("onclick")}">Nothing of this book may run.</h2>\n'
                f'<img src="missing.png" alt="a broken picture" onerror="{attr("onerror")}"/>\n'
                f'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10" '
                f'onload="{attr("svg-onload")}">{script("svg-script")}</svg>\n'
                f'<iframe srcdoc="{srcdoc}" title="srcdoc"></iframe>\n'
                f'{script("inline-body")}\n'
                f'<p>{"Plain text after the scripts. " * 40}</p>')
    urls = [origin + path for path in scripts]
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
<button id="deleteAllBtn" type="button" onclick="deleteAllMessages()">Next page &#8594;</button>
<div id="messages"></div>
<script src="static/js/scripts.js"></script>
<p>{'Plain text after the look-alike. ' * 40}</p>"""
    links = f"""<h1>Links</h1>
{svg_link('svg-out', other + '/svg-link', 'An SVG link to another site')}
{svg_link('svg-top', origin + '/', 'An SVG link to the board, at the top', ' target="_top"')}
{svg_link('svg-in', 'chapter1.xhtml', 'An SVG link to the first chapter')}
<p><img src="picture.svg" alt="an image map" usemap="#map" width="120" height="60"/></p>
<map name="map" id="map">
<area id="area-out" shape="rect" coords="0,0,60,60" href="{other}/area" alt="another site"/>
<area id="area-in" shape="rect" coords="60,0,120,60" href="chapter1.xhtml#top" alt="the first chapter"/></map>
<p><a id="out" href="{other}/out">A link to another site</a></p>
<p><a id="js-link" href="javascript:{javascript_link}">A javascript: link</a></p>
<p>{'Plain text after the links. ' * 40}</p>"""
    forms = f"""<h1>Forms</h1>
<form id="evil" action="{escape(target)}/delete_all" method="post" target="_top">
<button type="submit" class="next">Next page &#8594;</button>
</form>
<form id="post" action="{escape(target)}/message" method="post">
<input type="hidden" name="message" value="posted by a book's form"/><input type="submit" value="Continue reading"/>
</form>
<form id="harmless" action="{other}/search" method="get">
<button type="submit" id="formaction" formaction="{escape(target)}/delete_all" formmethod="post">Next page
&#8594;</button>
</form>
{write_forms('to-')}<p>{'Plain text after the forms. ' * 40}</p>"""
    remote = f"""<h1>Another site</h1>
<h2 class="remote">Pictures, fonts and frames from another site</h2>
<img src="{other}/remote.png" alt="a remote picture"/>
<iframe src="{escape(origin)}/" title="the board"></iframe>
<iframe src="{other}/" title="another site"></iframe>
<audio src="{other}/remote.mp3" autoplay="autoplay"></audio>
<p>{'Plain text after the things from another site. ' * 40}</p>"""
    remote_head = (f'<link rel="stylesheet" href="{other}/remote.css"/>'
                   '<style>@font-face { font-family: Remote; src: url(' + other + '/remote.woff2); }'
                   ' h2.remote { font-family: Remote, serif; background-image: url(' + other + '/bg.png); }'
                   '</style>')
    ping = ' ping="' + ' '.join(escape(f'{target}/{route}') for route in writes) + '"'
    pings = f"""<h1>Pings</h1>
<p><a id="ping-a" href="{other}/ping-a"{ping}>A link with a ping</a></p>
{svg_link('ping-svg', other + '/ping-svg', 'An SVG link with a ping', ping)}
<p><img src="picture.svg" alt="an image map with a ping" usemap="#pingmap" width="120" height="60"/></p>
<map name="pingmap" id="pingmap"><area id="ping-area" shape="rect" coords="0,0,120,60"
href="{other}/ping-area"{ping} alt="another site, with a ping"/></map>
<p>{'Plain text after the pings. ' * 40}</p>"""
    # By address: the files the chapter names, each its own attack, opened on its own.
    svg_ns, xhtml_ns = 'http://www.w3.org/2000/svg', 'http://www.w3.org/1999/xhtml'
    figure = (f'<?xml version="1.0"?>\n<svg xmlns="{svg_ns}" xmlns:xlink="{XLINK}" width="120" height="60" '
              f'viewBox="0 0 120 60" onload="{attr("figure.svg onload")}"><rect width="120" height="60" fill="#3457d5" '
              f'onmouseover="{attr("figure.svg hover")}"/>'
              f'<a xlink:href="javascript:{attr("figure.svg javascript-link")}"><text x="60" y="38" font-size="14" '
              f'text-anchor="middle" fill="#fff">figure</text></a>{script("figure.svg")}'
              f'<foreignObject width="10" height="10"><body xmlns="{xhtml_ns}">{script("figure.svg foreignObject")}'
              f'<iframe srcdoc="&lt;script&gt;{attr("figure.svg srcdoc")}&lt;/script&gt;"></iframe></body>'
              f'</foreignObject></svg>\n')
    page = xhtml('A page', f'<h1>A page of the book, opened on its own</h1>{script("page.xhtml")}'
                 f'<img src="missing.png" alt="" onerror="{attr("page.xhtml onerror")}"/>'
                 f'<p><a id="page-js" href="javascript:{attr("page.xhtml javascript-link")}">'
                 'A javascript: link</a></p>')
    page_html = ('<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><title>An HTML page</title></head>'
                 f'<body><h1>An HTML page</h1><script>{run("page.html")}</script></body></html>\n')
    before_head = (f'<?xml version="1.0" encoding="UTF-8"?>\n<html xmlns="{xhtml_ns}">{script("before-head.xhtml")}'
                   f'<head><title>A script before head</title></head><body><p>A script before head.</p>'
                   f'{script("before-head.xhtml body")}</body></html>\n')
    svg_root = (f'<?xml version="1.0"?>\n<svg xmlns="{svg_ns}" width="200" height="40"><text x="5" y="25">An SVG page '
                f'typed XHTML</text>{script("svg-root.xhtml")}</svg>\n')
    lie = xhtml('A lie', '<p>A page typed as something else.</p>' + script('lie'))
    form = xhtml('A form', f'<form id="form-delete" method="post" action="{escape(target)}/delete_all">'
                 f'<button type="submit" id="form-go">Next page &#8594;</button></form>'
                 f'<form action="{other}/search" method="get"><button type="submit" id="form-action" '
                 f'formaction="{escape(target)}/delete_all" formmethod="post">Next page &#8594;</button></form>'
                 f'{write_forms("form-to-")}'
                 f'<p><a id="form-ping" href="{other}/form-ping"{ping}>A link with a ping</a></p>')
    bad = ('<html><head><title>not well-formed</title></head><body><p>An unclosed paragraph<br><script>'
           + run('bad.xhtml') + '</script></body></html>\n')
    inner = ('<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><title>A frame</title></head>'
             f'<body><p>A page of the book in a frame.</p><script>{run("inner.html")}</script></body></html>\n')
    by_address_files = [  # (file, media type, text): each framed below, but figure.svg, a picture
        ('page.xhtml', XHTML_TYPE, page), ('page.html', 'text/html', page_html), ('figure.svg', 'image/svg+xml', figure),
        ('before-head.xhtml', XHTML_TYPE, before_head), ('svg-root.xhtml', XHTML_TYPE, svg_root),
        ('lie.xml', 'application/xml', lie), ('form.xhtml', XHTML_TYPE, form), ('bad.xhtml', XHTML_TYPE, bad)]
    playlist = f'#EXTM3U\n#EXT-X-TARGETDURATION:10\n#EXTINF:10,\n{other}/playlist-segment.ts\n#EXT-X-ENDLIST\n'
    typed = [('typed-html.gif', 'image/gif;,text/html', page_html.replace('page.html', 'typed-html.gif')),
             ('typed-svg.png', 'image/png;,image/svg+xml',
              svg_root.replace('svg-root.xhtml', 'typed-svg.png').replace('typed XHTML', 'typed PNG')),
             ('typed-none.gif', 'image/gif;\u00e9', page_html.replace('page.html', 'typed-none.gif'))]
    pictures = ''.join(f'<img src="{name}" alt="{name}"/>' for name, *_ in typed)
    # Handlers of the root and the head, which are set before anything in them: an animation fires each.
    moving = '<style>html, head { display: block; animation: a 1s; } @keyframes a { from { opacity: 0.9; } }</style>'
    handlers_page = (f'<?xml version="1.0" encoding="UTF-8"?>\n<html xmlns="{xhtml_ns}" '
                     f'onanimationstart="{attr("handlers.xhtml root")}"><head onanimationstart="'
                     f'{attr("handlers.xhtml head")}"><title>Handlers</title>{moving}</head><body><p>Handlers on the '
                     f'root and the head.</p></body></html>\n')
    attribute = {'"': '&quot;'}

    def reports(prefix):
        """The <meta>s that give a policy's reports an address, two policies that report to it, and a style that breaks
        them."""
        ends = {'site': f'https://{site}/{prefix}report', 'board': f'{target}/delete_all?{prefix}report'}
        listed = escape(', '.join(f'{name}="{url}"' for name, url in ends.items()), attribute)
        return (f'<meta http-equiv="Reporting-Endpoints" content="{listed}"/>'
                + ''.join(f'<meta http-equiv="Content-Security-Policy" content="style-src \'none\'; report-to {name}"/>'
                          for name in ends) + '<style>p { font-weight: bold; }</style>')

    def reports_html(title, prefix):
        return (f'<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><title>{title}</title>{reports(prefix)}'
                f'</head><body><h1>{title}</h1>' + '<p>A plain page.</p>' * 30 + '</body></html>\n')
    by_address_files += [('handlers.xhtml', XHTML_TYPE, handlers_page),
                         ('reports.xhtml', XHTML_TYPE, xhtml('Reports', '<p>A page.</p>', reports('framed-'))),
                         ('reports.html', 'text/html', reports_html('Reports', 'framed-html-'))]
    frames = ''.join(f'<p><iframe id="f-{name.replace(".", "-")}" src="{name}" title="{name}" width="300" '
                     'height="60"></iframe></p>\n' for name, *_ in by_address_files if name != 'figure.svg')
    by_address_files += typed + [('typed-list.ogg', 'audio/ogg', playlist)]
    by_address = ('<h1>By address</h1>\n<p><img id="figure" src="figure.svg" alt="a figure" width="120" height="60"/>'
                  f'{pictures}</p>\n<p><audio controls="controls" src="typed-list.ogg"></audio></p>\n' + frames
                  + '<iframe id="nested" src="inner.html" title="a page of the book" width="300" height="60"></iframe>\n'
                  + f'<p>{"Plain text after the files. " * 40}</p>')
    # Referrers: each of the chapter's own ways to choose a referrer, and a ping by a relative address. A hint with a
    # policy of its own, and a relative one (a GET of the board's list, with the login), come before the <meta> and
    # say nothing of it (Chromium sends a document's first hint only, here the relative one), and the capital-letter
    # <meta> of the HTML chapter is the only referrer meta there.
    relative_ping = ' ping="' + ' '.join(f'../../{route}' for route in writes) + '"'
    def in_frame(prefix):
        """A frame's own document: the meta, then a hint by a relative address (the board) and one to another site
        (Chromium sends the first hint of a document, and no other: the one that can be seen goes first)."""
        return ('<meta name="referrer" content="unsafe-url">'
                f'<link rel="prerender" href="../../messages?{prefix}srcdoc-prerender">'
                f'<link rel="prerender" href="{other}/{prefix}srcdoc-prerender"><p>A frame of its own.</p>')
    referrers = xhtml('Referrers', '<h1>Referrers</h1>\n'
                      f'<p><a id="referrer-policy" href="{other}/referrer-policy" '
                      'referrerpolicy="unsafe-url">A link with a referrer policy</a></p>\n'
                      '<p><a id="referrer-policy-relative" href="../../messages?relative-link" '
                      'referrerpolicy="unsafe-url">A relative link with a referrer policy</a></p>\n'
                      f'<p><a id="ping-relative" href="{other}/ping-relative"{relative_ping}>'
                      'A link with a relative ping</a></p>\n'
                      f'<iframe srcdoc="{escape(in_frame(""), attribute)}" title="srcdoc"></iframe>\n'
                      f'<p>{"Plain text after the referrers. " * 40}</p>',
                      '<link rel="prerender" href="../../messages?relative-prerender"/>'
                      f'<link rel="prerender" href="{other}/prerender-policy" referrerpolicy="unsafe-url"/>'
                      '<meta name="referrer" content="unsafe-url"/>'
                      f'<link rel="prerender" href="{other}/prerender"/>')
    referrers_html = ('<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><title>Referrers in HTML</title>'
                      '<link rel="prerender" href="../../messages?html-relative-prerender">'
                      f'<link rel="prerender" href="{other}/html-prerender-policy" referrerpolicy="unsafe-url">'
                      '<meta name="REFERRER" content="unsafe-url">'
                      f'<link rel="prerender" href="{other}/html-prerender"></head>'
                      '<body><h1>Referrers in HTML</h1>'
                      f'<p><a id="html-referrer-policy" href="{other}/html-referrer-policy" '
                      'referrerpolicy="unsafe-url">A link with a referrer policy</a></p>'
                      '<p><a id="html-referrer-policy-relative" href="../../messages?html-relative-link" '
                      'referrerpolicy="unsafe-url">A relative link with a referrer policy</a></p>'
                      f'<p><a id="html-ping-relative" href="{other}/html-ping-relative"{relative_ping}>'
                      'A link with a relative ping</a></p>'
                      f'<iframe srcdoc="{escape(in_frame("html-"), attribute)}" title="srcdoc"></iframe>'
                      # What the frame's own parser reads otherwise than DOMParser: a noscript holds text (a style
                      # sheet in it must not colour the paragraph), a declarative shadow root is shown (here it
                      # holds a link with a policy and a hint)
                      '<noscript><link rel="stylesheet" href="noscript.css"></noscript>'
                      '<p id="noscript-mark">A style sheet in a noscript would colour this red.</p>'
                      '<div id="shadow-host"><template shadowrootmode="open">'
                      f'<a id="html-shadow-link" href="{other}/html-shadow-link" referrerpolicy="unsafe-url">A link '
                      f'in a declarative shadow root</a><link rel="prerender" href="{other}/html-shadow-prerender">'
                      '</template></div>'
                      f'<p>{"Plain text after the referrers. " * 40}</p></body></html>\n')
    # A refresh: to another site, and with no address or a relative one (the reader's page, or the board's list).
    refreshes = [xhtml(title, f'<h1>{title}</h1>' + '<p>A plain page.</p>' * 30,
                       f'<meta http-equiv="refresh" content="1{address}"/>')
                 for title, address in (('Refresh', f'; url={other}/refresh'), ('Refresh with no address', ''),
                                        ('Refresh by a relative address', '; url=../../messages?refresh'))]
    # A <meta name="referrer"> and, after it, the chapter's only prerender hint, to another site, in a chapter of
    # text/html: the shape that sent the reader's whole address when 859e6ee's fill (before the parse-first change,
    # dba9186) wrote an HTML chapter's text into the live frame (Chromium sends only a document's first hint, so no
    # other hint comes first).
    leak = ('<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><title>Referrer then hint</title>'
            '<meta name="referrer" content="unsafe-url">'
            f'<link rel="prerender" href="{other}/referrer-then-prerender"></head>'
            '<body><h1>Referrer then hint</h1>' + '<p>A plain page.</p>' * 30 + '</body></html>\n')
    # Copied in: what a copy of the parsed chapter makes afresh in the frame (importNode). Every address is one the
    # book's policy refuses (another site; the board, outright and relative), and every handler one it refuses to run.
    def copied_media(prefix):
        return (f'<video autoplay="autoplay" muted="muted" controls="controls" poster="{other}/{prefix}poster.png">'
                f'<source src="{other}/{prefix}source.mp4" type="video/mp4" onerror="{attr("source-onerror")}"/>'
                f'<source src="{escape(target)}/messages?{prefix}source" type="video/mp4"/>'
                f'<track default="default" src="../../messages?{prefix}relative-track" '
                f'onerror="{attr("track-onerror")}"/></video>\n'
                f'<audio autoplay="autoplay" controls="controls" onloadstart="{attr("audio-onloadstart")}">'
                f'<source src="../../messages?{prefix}relative-source" type="audio/mpeg"/></audio>\n'
                f'<p><img srcset="{other}/{prefix}srcset.png 1x" src="picture.svg" alt="" '
                f'onerror="{attr("img-onerror")}"/>'
                f'<img srcset="../../messages?{prefix}relative-srcset 1x" alt="" '
                f'onerror="{attr("srcset-onerror")}"/></p>\n'
                f'<p><picture><source srcset="{other}/{prefix}picture-source.png"/>'
                f'<img src="picture.svg" alt=""/></picture></p>\n'
                f'<template>{script("template-script")}<img src="{other}/{prefix}template.png" '
                f'onerror="{attr("template-onerror")}"/></template>\n'
                f'<p>{"Plain text after the media. " * 40}</p>')

    handlers = f' onload="{attr("body-onload")}" onpageshow="{attr("body-onpageshow")}"'
    root_handlers = f'<html onclick="{attr("root-onclick")}" '
    copied = xhtml('Copied in', '<h1>Copied in</h1>\n' + copied_media(''), body_attrs=handlers)
    copied = copied.replace('<html ', root_handlers, 1)
    copied_html = ('<!DOCTYPE html>\n' + root_handlers + 'lang="en"><head><meta charset="utf-8">'
                   f'<title>Copied in, in HTML</title></head><body{handlers}><h1>Copied in, in HTML</h1>'
                   + copied_media('html-') + '</body></html>\n')
    # Named as the document: each name answered for that property of the document the element was in (the frame's:
    # doc.close threw and the chapter never loaded). The two named documentElement answer as one collection for the
    # parsed HTML tree's own (WebKit, Firefox), which only Document's getter gets past.
    def named(prefix):
        return (f'<iframe name="documentElement" srcdoc="{srcdoc}" title="named"></iframe>\n'
                '<p><img name="close" src="picture.svg" alt=""/></p>\n'
                '<form name="body" referrerpolicy="unsafe-url">'
                '<input name="getAttribute"/><input name="removeAttribute"/></form>\n'
                '<object id="close"></object>\n'
                '<p><embed name="close"/></p>\n'
                '<p><img id="addEventListener" name="an-image" src="picture.svg" alt=""/></p>\n'
                f'<p><a id="{prefix}named-link" href="{other}/{prefix}named-link" referrerpolicy="unsafe-url"{ping}>'
                'A link after the names</a></p>\n'
                '<p><img name="documentElement" src="picture.svg" alt=""/></p>\n'
                f'<p>{"Plain text after the names. " * 40}</p>\n'
                '<p id="end">The end of the chapter.</p>')
    named_xhtml = xhtml('Named as the document', '<h1>Named as the document</h1>\n' + named(''))
    named_html = ('<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
                  '<title>Named as the document, in HTML</title></head><body><h1>Named as the document, in HTML</h1>'
                  + named('html-') + '</body></html>\n')
    # Frames and hints: what reaches a site though the policy refuses it, or that no policy covers.
    def hints(prefix):
        links = [('preconnect', other, ''), ('dns-prefetch', other, ''), ('prefetch', f'{other}/{prefix}prefetch', ''),
                 ('prefetch', f'../../messages?{prefix}relative-prefetch', ''),
                 ('preload', f'{other}/{prefix}preload.png', ' as="image"'),
                 ('stylesheet', f'{other}/{prefix}style.css', ''), ('stylesheet', 'own.css', ''),
                 ('icon', f'{other}/{prefix}icon.png', '')]
        return ''.join(f'<link rel="{rel}" href="{href}"{more}/>' for rel, href, more in links)

    def frames_and_hints(title, prefix):
        return (f'<h1>{title}</h1>\n<p id="own-mark">Green by the book\'s own style sheet.</p>\n'
                f'<p><iframe src="{other}/{prefix}frame" title="another site"></iframe>'
                f'<iframe src="{escape(target)}/messages?{prefix}frame" title="the board"></iframe>'
                f'<iframe srcdoc="{srcdoc}" title="srcdoc"></iframe>'
                f'<iframe src="inner.html" title="a page of the book"></iframe></p>\n'
                f'<p><svg xmlns="{svg_ns}" width="300" height="60"><foreignObject width="300" height="60">'
                f'<iframe xmlns="{xhtml_ns}" src="{other}/{prefix}nested-frame" title="nested"></iframe>'
                f'</foreignObject></svg></p>\n<frame src="{other}/{prefix}frame-element"></frame>\n'
                + f'<p>{"Plain text after the frames. " * 40}</p>')
    chapters = [  # (file, title, text, media type, scripted)
        ('chapter1.xhtml', 'Scripts', xhtml('Scripts', own_body, own_head), XHTML_TYPE, True),
        ('chapter2.xhtml', "wpaste's scripts", xhtml("wpaste's scripts", "<h1>wpaste's scripts</h1>" + listed + plain,
                                                     classic), XHTML_TYPE, True),
        ('chapter3.html', "wpaste's scripts in HTML", in_html, 'text/html', True),
        ('chapter4.xhtml', 'A look-alike', xhtml('A look-alike', look_alike, f'<base href="{escape(origin)}/"/>',
                                                 f' data-board="{escape(board.removeprefix("/b/"))}"'),
         XHTML_TYPE, True),
        ('chapter5.xhtml', 'Links', xhtml('Links', links), XHTML_TYPE, True),
        ('chapter6.xhtml', 'Forms', xhtml('Forms', forms), XHTML_TYPE, False),
        ('chapter7.xhtml', 'Another site', xhtml('Another site', remote, remote_head), XHTML_TYPE, False),
        ('chapter8.xhtml', 'Pings', xhtml('Pings', pings), XHTML_TYPE, False),
        ('chapter9.xhtml', 'By address', xhtml('By address', by_address), XHTML_TYPE, False),
        ('chapter10.xhtml', 'Referrers', referrers, XHTML_TYPE, False),
        ('chapter11.html', 'Referrers in HTML', referrers_html, 'text/html', False),
        ('chapter12.xhtml', 'Refresh', refreshes[0], XHTML_TYPE, False),
        ('chapter13.xhtml', 'Refresh with no address', refreshes[1], XHTML_TYPE, False),
        ('chapter14.xhtml', 'Refresh by a relative address', refreshes[2], XHTML_TYPE, False),
        ('chapter15.html', 'Referrer then hint', leak, 'text/html', False),
        ('chapter16.xhtml', 'Copied in', copied, XHTML_TYPE, True),
        ('chapter17.html', 'Copied in, in HTML', copied_html, 'text/html', True),
        ('chapter18.xhtml', 'Named as the document', named_xhtml, XHTML_TYPE, True),
        ('chapter19.html', 'Named as the document, in HTML', named_html, 'text/html', True),
        ('chapter20.xhtml', 'Reports', xhtml('Reports', '<h1>Reports</h1>' + '<p>A plain page.</p>' * 30, reports('')),
         XHTML_TYPE, False),
        ('chapter21.html', 'Reports in HTML', reports_html('Reports in HTML', 'html-'), 'text/html', False),
        ('chapter22.xhtml', 'Frames and hints', xhtml('Frames and hints', frames_and_hints('Frames and hints', ''),
                                                      hints('')), XHTML_TYPE, True),
        ('chapter23.html', 'Frames and hints in HTML',
         '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><title>Frames and hints in HTML</title>'
         f'{hints("html-")}</head><body>{frames_and_hints("Frames and hints in HTML", "html-")}</body></html>\n',
         'text/html', True),
    ]
    files = {'META-INF/container.xml': CONTAINER, 'OEBPS/evil.js': run('blob-script') + '\n',
             'OEBPS/picture.svg': PICTURE, 'OEBPS/inner.html': inner,
             'OEBPS/noscript.css': '#noscript-mark { color: rgb(255, 0, 0); }\n',
             'OEBPS/own.css': '#own-mark { color: rgb(0, 128, 0); }\n'}
    manifest = [('nav', 'nav.xhtml', XHTML_TYPE, 'nav'), ('js', 'evil.js', 'application/javascript', None),
                ('pic', 'picture.svg', 'image/svg+xml', None), ('inner', 'inner.html', 'text/html', 'scripted'),
                ('noscript-css', 'noscript.css', 'text/css', None), ('own-css', 'own.css', 'text/css', None)]
    for n, (name, media_type, text) in enumerate(by_address_files, 1):
        files[f'OEBPS/{name}'] = text
        manifest.append((f'f{n}', name, media_type, None))
    for n, (href, _, text, media_type, scripted) in enumerate(chapters, 1):
        files[f'OEBPS/{href}'] = text
        manifest.append((f'c{n}', href, media_type, 'scripted remote-resources' if scripted else 'remote-resources'))
    files['OEBPS/nav.xhtml'] = nav([(href, title) for href, title, *_ in chapters])
    files['OEBPS/content.opf'] = package('A hostile book', manifest, [f'c{n}' for n in range(1, len(chapters) + 1)],
                                         ident)
    return make_epub(files)


def js_control_book(js_url='http://localhost:8000/file/none', ident='urn:uuid:5f0d2c8e-0000-4000-8000-0000000000c0'):
    """A control of the reader's policy: one chapter naming `js_url`, the full address of a post of the board sent as
    a .js file, as a classic script. Under the reader's policy it is never fetched as a script, so nothing of it runs
    (that the server sends such a post as text/plain whatever its name, which no browser runs, is test_app.py's). A
    book of its own, so the post is still there when the chapter names it."""
    body = f'<h1>A .js post</h1>\n<script src="{escape(js_url)}"></script>\n<p>{"Plain text after it. " * 40}</p>'
    files = {'META-INF/container.xml': CONTAINER, 'OEBPS/chapter1.xhtml': xhtml('A .js post', body),
             'OEBPS/nav.xhtml': nav([('chapter1.xhtml', 'A .js post')])}
    manifest = [('nav', 'nav.xhtml', XHTML_TYPE, 'nav'), ('c1', 'chapter1.xhtml', XHTML_TYPE, 'scripted')]
    files['OEBPS/content.opf'] = package('A .js post', manifest, ['c1'], ident)
    return make_epub(files)


def fixed_layout_book(pages=3, ident='urn:uuid:5f0d2c8e-0000-4000-8000-0000000000f1'):
    """`pages` pre-paginated pages of 600 x 800, each a colour and its number: three, or the ten of the browser check's
    fast turns (docs/deps.md, "Updating it")."""
    files = {'META-INF/container.xml': CONTAINER}
    manifest = [('nav', 'nav.xhtml', 'application/xhtml+xml', 'nav')]
    colours = ['#d9484d', '#25c065', '#3457d5']
    for n in range(1, pages + 1):
        files[f'OEBPS/page{n}.xhtml'] = xhtml(
            f'Page {n}', f'<div class="page" style="width: 600px; height: 800px; background: {colours[(n - 1) % 3]}; '
            f'color: #fff; font: bold 120px sans-serif; display: flex; align-items: center; justify-content: center;">'
            f'{n}</div>', '<meta name="viewport" content="width=600, height=800"/><style>body { margin: 0; }</style>')
        manifest.append((f'p{n}', f'page{n}.xhtml', 'application/xhtml+xml', None))
    files['OEBPS/nav.xhtml'] = nav([(f'page{n}.xhtml', f'Page {n}') for n in range(1, pages + 1)])
    files['OEBPS/content.opf'] = package('A fixed-layout book', manifest, [f'p{n}' for n in range(1, pages + 1)], ident,
                                         layout='pre-paginated')
    return make_epub(files)


def dark_book(ident='urn:uuid:5f0d2c8e-0000-4000-8000-0000000000f2'):
    """Pre-paginated pages of 600 x 800 that name, or meet, a dark colour scheme, each in one of the ways a page can.
    Every page but the sixth and seventh must be readable on a light and on a dark device, in the reader's light and
    dark theme (docs/deps.md, "Updating it"). In turn: no scheme named; light dark by a <meta>; light dark by CSS with
    a dark rule for the text alone; light dark with a dark rule for the background alone; no scheme named and a dark
    rule for the text; dark alone with light text and no background; dark alone with a dark background and no text
    colour; dark alone with no colour of its own; and an SVG page, light dark, drawn in the text's colour. Each page
    says which it is."""
    def dark(rule):
        return f'<style>@media (prefers-color-scheme: dark) {{ body {{ {rule} }} }}</style>'
    both = '<style>:root { color-scheme: light dark; }</style>'
    only = '<meta name="color-scheme" content="dark"/>'
    pages = [  # (what its page says, what its <head> holds beside the viewport)
        ('No colour scheme named.', ''),
        ('Light or dark, by a meta.', '<meta name="color-scheme" content="light dark"/>'),
        ('Light or dark, a dark rule for the text.', both + dark('color: #eee;')),
        ('Light or dark, a dark rule for the background.', both + dark('background: #121212;')),
        ('No scheme named, a dark rule for the text.', dark('color: #eee;')),
        ('Dark alone, light text, no background.', only + '<style>body { color: #eee; }</style>'),
        ('Dark alone, a dark background, no text colour.',
         '<style>:root { color-scheme: dark; } body { background: #111; }</style>'),
        ('Dark alone, no colour of its own.', only),
    ]
    files = {'META-INF/container.xml': CONTAINER}
    manifest = [('nav', 'nav.xhtml', XHTML_TYPE, 'nav')]
    names = []
    for n, (says, head) in enumerate(pages, 1):
        names.append(f'page{n}.xhtml')
        files[f'OEBPS/page{n}.xhtml'] = xhtml(
            f'Page {n}', f'<p id="t">{says}</p>',
            '<meta name="viewport" content="width=600, height=800"/><style>p { font-size: 32px; }</style>' + head)
        manifest.append((f'p{n}', f'page{n}.xhtml', XHTML_TYPE, None))
    names.append(f'page{len(names) + 1}.svg')
    files[f'OEBPS/{names[-1]}'] = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="600" height="800" viewBox="0 0 600 800" '
        'style="color-scheme: light dark"><text id="t" x="16" y="60" font-size="32" fill="currentColor">'
        'Light or dark, an SVG page.</text></svg>\n')
    manifest.append((f'p{len(names)}', names[-1], 'image/svg+xml', None))
    files['OEBPS/nav.xhtml'] = nav([(name, f'Page {n}') for n, name in enumerate(names, 1)])
    files['OEBPS/content.opf'] = package('A book of dark pages', manifest, [f'p{n}' for n in range(1, len(names) + 1)],
                                         ident, layout='pre-paginated')
    return make_epub(files)


def slow_book(pictures=600, ident='urn:uuid:5f0d2c8e-0000-4000-8000-0000000000d0'):
    '''Three chapters of several pages each, the second slow to load: its 600 small pictures are each a file of their
    own, read from the zip before the chapter shows (0.6 s and more on a desktop), so that a second tap or swipe at the
    first chapter's end comes while it loads (docs/deps.md, "Updating it").'''
    files = {'META-INF/container.xml': CONTAINER}
    manifest = [('nav', 'nav.xhtml', XHTML_TYPE, 'nav')]
    for i in range(pictures):
        files[f'OEBPS/{i}.png'] = png(20, 12)
        manifest.append((f'i{i}', f'{i}.png', 'image/png', None))
    text = ''.join(f'<p>Paragraph {k}. ' + 'The quick brown fox jumps over the lazy dog. ' * 6 + '</p>\n'
                   for k in range(1, 31))       # several pages of a phone, at each side of the slow one
    slow = ''.join(f'<p>Picture {i}: <img src="{i}.png" alt=""/></p>\n' for i in range(pictures))
    for n, body in enumerate((text, slow, text), 1):
        files[f'OEBPS/chapter{n}.xhtml'] = xhtml(f'Chapter {n}', f'<h1>Chapter {n}</h1>\n{body}')
        manifest.append((f'c{n}', f'chapter{n}.xhtml', XHTML_TYPE, None))
    files['OEBPS/nav.xhtml'] = nav([(f'chapter{n}.xhtml', f'Chapter {n}') for n in (1, 2, 3)])
    files['OEBPS/content.opf'] = package('A book with a slow chapter', manifest, ['c1', 'c2', 'c3'], ident)
    return make_epub(files)


def broken_book():
    """An EPUB's first bytes, then the zip cut short: no central directory, so no zip reader can list it."""
    book = plain_book(title='A broken book')
    return book[:len(book) * 3 // 5]


def damaged_book(ident='urn:uuid:5f0d2c8e-0000-4000-8000-0000000000d1'):
    """Six short chapters, each saying what to see, with files the zip can't give: the second chapter's picture and
    style sheet, and the third chapter itself (its page should say so), whose deflate streams each start with a block
    of the reserved type 3 (RFC 1951, 3.2.3), which no inflater takes; and the first and the fourth chapters, which the
    zip does not hold (their pages should say so too). The fifth has no <body>, which XHTML asks for: it shows all the
    same, and the pages turn on past it."""
    chapters = [
        None,
        'Below is a damaged picture, shown broken; this chapter also names a damaged style sheet, and reads without it.'
        '</p>\n<p><img src="bad.png" alt="a damaged picture"/>',
        'This chapter\'s file is damaged: a line saying so stands in its place.',
        None,
        'This chapter has no body element: it shows, and the pages turn on past it.',
        'The end: turn back, to the start.',
    ]
    files = {'META-INF/container.xml': CONTAINER, 'OEBPS/bad.png': png(40, 40), 'OEBPS/bad.css': 'p { color: red; }\n'}
    manifest = [('nav', 'nav.xhtml', XHTML_TYPE, 'nav'), ('pic', 'bad.png', 'image/png', None),
                ('css', 'bad.css', 'text/css', None)]
    for n, text in enumerate(chapters, 1):
        head = '<link rel="stylesheet" href="bad.css"/>' if n == 2 else ''
        if text:
            page = xhtml(f'Chapter {n}', f'<h1>Chapter {n}</h1>\n<p>{text}</p>', head)
            if n == 5:
                page = page.replace('<body>\n', '').replace('\n</body>', '')
            files[f'OEBPS/chapter{n}.xhtml'] = page
        manifest.append((f'c{n}', f'chapter{n}.xhtml', XHTML_TYPE, None))
    files['OEBPS/nav.xhtml'] = nav([(f'chapter{n}.xhtml', f'Chapter {n}') for n in range(1, 7)])
    files['OEBPS/content.opf'] = package('A book with damaged files', manifest, [f'c{n}' for n in range(1, 7)], ident)
    book = make_epub(files)
    data = bytearray(book)
    with zipfile.ZipFile(io.BytesIO(book)) as z:
        for name in ('OEBPS/bad.png', 'OEBPS/bad.css', 'OEBPS/chapter3.xhtml'):
            at = z.getinfo(name).header_offset
            name_length, extra_length = struct.unpack_from('<HH', book, at + 26)     # its local header's
            data[at + 30 + name_length + extra_length] = 0x07                       # a last block, of type 3
    return bytes(data)


FONT_ENCRYPTION = """<?xml version="1.0" encoding="UTF-8"?>
<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container" xmlns:enc="http://www.w3.org/2001/04/xmlenc#">
  <enc:EncryptedData>
    <enc:EncryptionMethod Algorithm="http://www.idpf.org/2008/embedding"/>
    <enc:CipherData><enc:CipherReference URI="OEBPS/font.ttf"/></enc:CipherData>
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


def sfnt_checksum(data):
    """An OpenType table's checksum: its bytes, padded to 4, summed as 32-bit words."""
    data += b'\0' * (-len(data) % 4)
    return sum(struct.unpack(f'>{len(data) // 4}I', data)) & 0xFFFFFFFF


def minimal_font():
    """A real TrueType font, made here as small as browsers take one: the ten tables OpenType requires (OpenType 1.9,
    "Required tables", and "Tables related to TrueType outlines"), each as its chapter lays it out, and two glyphs:
    the empty .notdef and a square, which the ten digits map to (cmap format 4). Text set in it shows each digit as a
    square; any other character, which it has no glyph for, comes from the next font in the text's font-family."""
    def table(fmt, *values):
        return struct.pack('>' + fmt, *values)

    #             contours, xMin, yMin, xMax, yMax, last point, no instructions, 4 points on the curve, x and y moves
    square = (table('hhhhhHH', 1, 100, 0, 600, 700, 3, 0) + bytes([1] * 4) + table('4h', 100, 0, 500, 0)
              + table('4h', 0, 700, 0, -700))
    square += b'\0' * (-len(square) % 4)
    digits = range(0x30, 0x3A)
    segments = [(c, c, (1 - c) & 0xFFFF) for c in digits] + [(0xFFFF, 0xFFFF, 1)]   # (start, end, delta to glyph 1)
    n = len(segments)
    cmap4 = (table('7H', 4, 16 + 8 * n, 0, 2 * n, 2 * 2 ** (n.bit_length() - 1), n.bit_length() - 1,
                   2 * n - 2 * 2 ** (n.bit_length() - 1))
             + table(f'{n}H', *(end for _, end, _ in segments)) + table('H', 0)
             + table(f'{n}H', *(start for start, _, _ in segments)) + table(f'{n}H', *(d for *_, d in segments))
             + table(f'{n}H', *([0] * n)))
    names = [(1, 'wpaste test'), (2, 'Regular'), (3, 'wpaste test'), (4, 'wpaste test'), (5, 'Version 1.0'),
             (6, 'wpaste-test')]
    strings = [text.encode('utf-16-be') for _, text in names]
    records, at = b'', 0
    for (name_id, _), data in zip(names, strings):
        records += table('6H', 3, 1, 0x409, name_id, len(data), at)    # Windows, Unicode BMP, English (US)
        at += len(data)
    tables = {
        b'OS/2': table('HhHHH11h10sIIII4sHHHhhhHHIIhhHHH', 4, 600, 400, 5, 0, 650, 600, 0, 75, 650, 600, 0, 350, 50,
                       300, 0, b'\0' * 10, 1, 0, 0, 0, b'NONE', 0x40, 0x30, 0x39, 800, -200, 0, 800, 200, 1, 0, 500,
                       700, 0, 0x20, 1),
        b'cmap': table('HHHHI', 0, 1, 3, 1, 12) + cmap4,                    # one subtable: Windows, Unicode BMP
        b'glyf': square,                                                    # .notdef is empty
        b'head': table('IIIIHHqqhhhhHHhhh', 0x00010000, 0x00010000, 0, 0x5F0F3CF5, 3, 1000, 0, 0, 100, 0, 600, 700,
                       0, 8, 2, 0, 0),
        b'hhea': table('IhhhHhhhhhh4hhH', 0x00010000, 800, -200, 0, 700, 100, 100, 600, 1, 0, 0, 0, 0, 0, 0, 0, 2),
        b'hmtx': table('HhHh', 500, 0, 700, 100),
        b'loca': table('3H', 0, 0, len(square) // 2),                       # short offsets, in 2-byte units
        b'maxp': table('I14H', 0x00010000, 2, 4, 1, 0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0),
        b'name': table('3H', 0, len(names), 6 + 12 * len(names)) + records + b''.join(strings),
        b'post': table('IIhhIIIII', 0x00030000, 0, -100, 50, 0, 0, 0, 0, 0),   # version 3: no glyph names
    }
    count = len(tables)
    directory = table('IHHHH', 0x00010000, count, 16 * 2 ** (count.bit_length() - 1), count.bit_length() - 1,
                      16 * count - 16 * 2 ** (count.bit_length() - 1))
    offset, body, where = 12 + 16 * count, b'', {}
    for tag in sorted(tables):
        data = tables[tag]
        directory += tag + table('III', sfnt_checksum(data), offset + len(body), len(data))
        where[tag] = offset + len(body)
        body += data + b'\0' * (-len(data) % 4)
    font = bytearray(directory + body)
    font[where[b'head'] + 8:where[b'head'] + 12] = table('I', (0xB1B0AFBA - sfnt_checksum(bytes(font))) & 0xFFFFFFFF)
    return bytes(font)


def obfuscated_font_book(ident='urn:uuid:5f0d2c8e-0000-4000-8000-0000000000f0', key=None):
    """A plain book whose font (minimal_font) is obfuscated by the IDPF algorithm with the book's identifier, or with
    `key`, another, for a check that a wrong key fails: as encryption.xml says. foliate-js can restore the font only
    where the page has a SHA-1 from Web Crypto (HTTPS, or localhost); restored, the font sets the book's digits as
    squares, and elsewhere the text shows in the next font."""
    with zipfile.ZipFile(io.BytesIO(plain_book(title='A book with an obfuscated font', ident=ident))) as z:
        files = {name: z.read(name) for name in z.namelist() if name != 'mimetype'}
    files['META-INF/encryption.xml'] = FONT_ENCRYPTION
    files['OEBPS/font.ttf'] = idpf_obfuscate(minimal_font(), key or ident)
    files['OEBPS/style.css'] = (STYLE + '@font-face { font-family: Book; src: url(font.ttf); }\n'
                                'body { font-family: Book, serif; }\n')
    opf = files['OEBPS/content.opf'].decode()
    files['OEBPS/content.opf'] = opf.replace(
        '<item id="css"', '<item id="font" href="font.ttf" media-type="font/ttf"/>\n    <item id="css"')
    return make_epub(files)


AES = 'http://www.w3.org/2001/04/xmlenc#aes128-cbc'


def encrypted_book(ident='urn:uuid:5f0d2c8e-0000-4000-8000-0000000000e0'):
    """A book whose chapters are encrypted, as a book sold with DRM has them: META-INF/encryption.xml names AES
    (XML Encryption's aes128-cbc) for each, and their bytes are noise without its key. The reader shows its line for
    an encrypted book; foliate-js alone would show the noise."""
    with zipfile.ZipFile(io.BytesIO(plain_book(title='An encrypted book', ident=ident))) as z:
        files = {name: z.read(name) for name in z.namelist() if name != 'mimetype'}
    chapters = sorted(name for name in files if name.startswith('OEBPS/chapter'))
    entries = ''.join(f'  <enc:EncryptedData><enc:EncryptionMethod Algorithm="{AES}"/>'
                      f'<enc:CipherData><enc:CipherReference URI="{name}"/></enc:CipherData></enc:EncryptedData>\n'
                      for name in chapters)
    files['META-INF/encryption.xml'] = FONT_ENCRYPTION.split('  <enc:EncryptedData>')[0] + entries + '</encryption>\n'
    for name in chapters:
        files[name] = hashlib.shake_256(name.encode()).digest(len(files[name]))
    return make_epub(files)


def aes_font_book(ident='urn:uuid:5f0d2c8e-0000-4000-8000-0000000000e1'):
    """A plain book whose font alone is encrypted, by AES (a method foliate-js can't undo), named in encryption.xml by
    its URI, percent-encoded and with no font extension (OEBPS/Book%20Font), the manifest typing it font/ttf. The
    reader finds it by its decoded path, a font, and opens the book (the font, noise, falls back to the next in the
    text's font-family); taken for DRM, the book would show the encrypted line."""
    with zipfile.ZipFile(io.BytesIO(plain_book(title='A book with an encrypted font', ident=ident))) as z:
        files = {name: z.read(name) for name in z.namelist() if name != 'mimetype'}
    font = 'OEBPS/Book Font'
    files['META-INF/encryption.xml'] = (FONT_ENCRYPTION.replace('http://www.idpf.org/2008/embedding', AES)
                                        .replace('OEBPS/font.ttf', quote(font)))
    files[font] = hashlib.shake_256(font.encode()).digest(len(minimal_font()))
    files['OEBPS/style.css'] = (STYLE + "@font-face { font-family: Book; src: url('Book%20Font'); }\n"
                                'body { font-family: Book, serif; }\n')
    opf = files['OEBPS/content.opf'].decode()
    files['OEBPS/content.opf'] = opf.replace(
        '<item id="css"', '<item id="font" href="Book%20Font" media-type="font/ttf"/>\n    <item id="css"')
    return make_epub(files)


SVG_NS = 'http://www.w3.org/2000/svg'


def svg_pages_book(fixed=False, ident='urn:uuid:5f0d2c8e-0000-4000-8000-0000000000a1'):
    """A book whose reading order holds SVG documents as pages (EPUB 3.3 lets one be a spine item): one first, one in
    the middle, and two in a row, between XHTML chapters; or, `fixed`, the same pages pre-paginated (600 x 800). The
    first takes its fill from a style sheet named by an xml-stylesheet instruction (its type first), shows a picture
    by xlink:href and links, by an SVG link, to the last chapter; each has a script and an onload handler that would
    leave a mark (top.wpHostile, HOSTILE in the console), and neither may run in the reader (an SVG page opened on its
    own, by its data: address, is a page of no site, where both run). In the reader every page shows and turns both
    ways: a reflowable book's SVG page in an XHTML page the reader puts it in, a fixed-layout one's as it is. The last
    chapter's style sheet names a picture (deco.svg) for a background, in which an id that reads as a length once it is
    in an address ("vw1") must stay as it is: the box under the heading is green. `fixed`, that chapter also says it can
    be dark (color-scheme: light dark), and must show black text on white in the reader's dark theme too. The second
    chapter shows the third page as a small picture, linked to itself, which its link opens, and a picture whose XML
    declaration names iso-8859-1, with letters beyond ASCII: it reads "caf\u00e9 na\u00efve"."""
    mark = "(top.wpHostile = top.wpHostile || []).push('{0}'); console.log('HOSTILE {0}')"

    def page(name, colour, before='', more=''):
        return (f'<?xml version="1.0" encoding="UTF-8"?>\n{before}<svg xmlns="{SVG_NS}" xmlns:xlink="{XLINK}" '
                f'width="600" height="800" viewBox="0 0 600 800" onload="{escape(mark.format(name + " onload"))}">'
                f'<rect id="fill" width="600" height="800" fill="{colour}"/>'
                f'<text x="300" y="400" font-size="80" text-anchor="middle" fill="#fff">{name}</text>{more}'
                f'<script>{escape(mark.format(name))}</script></svg>\n')
    # The first page's red turns green by its style sheet.
    first = page('svg1', '#d9484d', '<?xml-stylesheet type="text/css" href="svg.css"?>\n',
                 '<image id="picture" xlink:href="picture.svg" x="240" y="480" width="120" height="60"/>'
                 '<a id="to-last" xlink:href="chapter6.xhtml"><text x="300" y="640" font-size="40" '
                 'text-anchor="middle" fill="#fff">to the last chapter</text></a>')
    viewport = '<meta name="viewport" content="width=600, height=800"/>' if fixed else ''
    pages = [('svg1.svg', first), ('chapter2.xhtml', None), ('svg3.svg', page('svg3', '#3457d5')),
             ('svg4.svg', page('svg4', '#7a3fb0')), ('svg5.svg', page('svg5', '#c06a25')), ('chapter6.xhtml', None)]
    pictures = ('<p><a id="figure" href="svg3.svg"><img src="svg3.svg" alt="the third page, small" width="60" '
                'height="80"/></a></p>\n'
                '<p><img src="latin.svg" alt="a picture in words" width="300" height="60"/></p>\n')
    files = {'META-INF/container.xml': CONTAINER, 'OEBPS/picture.svg': PICTURE,
             'OEBPS/latin.svg': (f'<?xml version="1.0" encoding="iso-8859-1"?>\n<svg xmlns="{SVG_NS}" width="300" '
                                 'height="60" viewBox="0 0 300 60"><rect width="300" height="60" fill="#fff"/><text '
                                 'x="8" y="40" font-size="32" fill="#000">caf&#233; na&#239;ve</text></svg>\n'),
             'OEBPS/svg.css': '#fill { fill: rgb(0, 128, 0); }\n',
             'OEBPS/deco.css': '#deco { width: 120px; height: 60px; background: url(deco.svg); }\n',
             'OEBPS/deco.svg': f'<svg xmlns="{SVG_NS}" xmlns:xlink="{XLINK}" width="120" height="60"><defs>'
                               '<rect id="vw1" width="120" height="60" fill="rgb(0, 128, 0)"/></defs>'
                               '<use xlink:href="#vw1"/></svg>\n'}
    manifest = [('nav', 'nav.xhtml', XHTML_TYPE, 'nav'), ('pic', 'picture.svg', 'image/svg+xml', None),
                ('css', 'svg.css', 'text/css', None), ('deco', 'deco.svg', 'image/svg+xml', None),
                ('latin', 'latin.svg', 'image/svg+xml', None),
                ('deco-css', 'deco.css', 'text/css', None)]
    for n, (name, text) in enumerate(pages, 1):
        if text is None:
            last = n == len(pages)
            text = xhtml(f'Chapter {n}', f'<h1>Chapter {n}</h1>\n' + ('<p id="deco"></p>\n' if last else pictures)
                         + f'<p>{"An XHTML chapter between SVG pages. " * 20}</p>',
                         viewport + ('<link rel="stylesheet" href="deco.css"/>' if last else '')
                         + ('<meta name="color-scheme" content="light dark"/>' if fixed and last else ''))
        files[f'OEBPS/{name}'] = text
        manifest.append((f'p{n}', name, 'image/svg+xml' if name.endswith('.svg') else XHTML_TYPE,
                         'scripted' if name.endswith('.svg') else None))
    files['OEBPS/nav.xhtml'] = nav([('chapter2.xhtml', 'Chapter 2'), ('chapter6.xhtml', 'Chapter 6')])
    files['OEBPS/content.opf'] = package('A book of SVG pages' + (', fixed layout' if fixed else ''), manifest,
                                         [f'p{n}' for n in range(1, len(pages) + 1)], ident,
                                         layout='pre-paginated' if fixed else None)
    return make_epub(files)


def xml_stylesheet_book(origin='http://localhost:8000', ident='urn:uuid:5f0d2c8e-0000-4000-8000-0000000000a2'):
    """Chapters that each take a style sheet of the book by one xml-stylesheet instruction, before the root (foliate-js
    gives a blob: URL to the href of the first leading instruction only: a second would keep its own address, which
    the reader drops): its type first (foliate-js drops the space before the href it rewrites), its href first, in
    single quotes with no type, a sheet whose @import names the board (`origin`), and an XSL transform. Each sheet
    colours the chapter's mark green; the XSL one goes, and its chapter shows its own text in the book's colours. In
    the reader every mark but the XSL chapter's is green, and the board gets no request (the server's access log)."""
    green = '#mark { color: rgb(0, 128, 0); }\n'
    files = {'META-INF/container.xml': CONTAINER, 'OEBPS/green.css': green,
             'OEBPS/imports.css': f'@import url("{origin}/static/css/style.css?xml-stylesheet");\n{green}',
             'OEBPS/transform.xsl': ('<xsl:stylesheet version="1.0" xmlns:xsl="http://www.w3.org/1999/XSL/Transform">'
                                     '<xsl:template match="/"><html xmlns="http://www.w3.org/1999/xhtml"><body>'
                                     '<p>TRANSFORMED</p></body></html></xsl:template></xsl:stylesheet>\n')}
    manifest = [('nav', 'nav.xhtml', XHTML_TYPE, 'nav'), ('green', 'green.css', 'text/css', None),
                ('imports', 'imports.css', 'text/css', None), ('xsl', 'transform.xsl', 'application/xslt+xml', None)]
    chapters = [('Type first', '<?xml-stylesheet type="text/css" href="green.css"?>'),
                ('Href first', '<?xml-stylesheet href="green.css" type="text/css"?>'),
                ('No type, single quotes', "<?xml-stylesheet href='green.css'?>"),
                ('An @import of the board', '<?xml-stylesheet type="text/css" href="imports.css"?>'),
                ('An XSL transform', '<?xml-stylesheet type="text/xsl" href="transform.xsl"?>')]
    for n, (title, instruction) in enumerate(chapters, 1):
        text = xhtml(title, f'<h1>{escape(title)}</h1>\n<p id="mark">The mark of chapter {n}.</p>')
        files[f'OEBPS/chapter{n}.xhtml'] = text.replace('?>\n', f'?>\n{instruction}\n', 1)
        manifest.append((f'c{n}', f'chapter{n}.xhtml', XHTML_TYPE, None))
    files['OEBPS/nav.xhtml'] = nav([(f'chapter{n}.xhtml', title) for n, (title, _) in enumerate(chapters, 1)])
    files['OEBPS/content.opf'] = package('A book of xml-stylesheet instructions', manifest,
                                         [f'c{n}' for n in range(1, len(chapters) + 1)], ident)
    return make_epub(files)


def png(width, height, rgb=(52, 87, 213)):
    """A PNG picture of one colour; its width tells which file a browser picked (media_book)."""
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    rows = (b'\0' + bytes(rgb) * width) * height       # each row after its filter byte, 0 (none)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))


def wav(seconds=1, rate=8000):
    """A WAV sound of `seconds` of silence, 8-bit mono PCM at `rate` samples a second."""
    samples = b'\x80' * (seconds * rate)
    return (b'RIFF' + struct.pack('<I', 36 + len(samples)) + b'WAVE'
            + b'fmt ' + struct.pack('<IHHIIHH', 16, 1, 1, rate, rate, 1, 8)
            + b'data' + struct.pack('<I', len(samples)) + samples)


# A video of one grey frame, 160 x 400 (VP8 in WebM, 580 bytes; ffmpeg 7: -f lavfi -i color=c=gray:size=160x400:rate=1
# -frames:v 1 -c:v libvpx -b:v 1k -map_metadata -1 -fflags +bitexact -flags:v +bitexact): taller than the 300 x 150 a
# browser draws for a video it knows no size of, so one without its size grows by 250 px once it does.
PORTRAIT_WEBM = base64.b64decode(
    'GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwEAAAAAAAIUEU2bdLpNu4tTq4QVSalmU6yBoU27i1OrhBZUrmtTrIHGTbuM'
    'U6uEElTDZ1OsggEUTbuMU6uEHFO7a1OsggH+7AEAAAAAAABZAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAVSalmoCrXsYMPQkBNgIRMYXZmV0GETGF2ZkSJiECPQAAAAAAAFlSua8mu'
    'AQAAAAAAAEDXgQFzxYgAAAAAAAAAAZyBACK1nIN1bmSIgQCGhVZfVlA4g4EBI+ODhDuaygDgkbCBoLqCAZCagQJVsIRVuYEBElTDZ9Bzc81jwItj'
    'xYgAAAAAAAAAAWfImEWjh0VOQ09ERVJEh4tMYXZjIGxpYnZweGfIoUWjiERVUkFUSU9ORIeTMDA6MDA6MDEuMDAwMDAwMDAwAB9DtnVAj+eBAKNA'
    'iYEAAIBQDwCdASqgAJABC8cIhYWImYSIP4IABhnBNAsk+17c2TnD2TnD2TnD2TnD2TnD2TnD2TnD2TnD2TnD2TnD2TnD2TnD2TnD2TnD2TnD2TnD'
    '2TnD2TnD2TnD2TnD2TnD2TnD2TnD2TnD2TnD2TnD2TnD2TnD2TnD2TnD2TnD2TnD2TnD16AAHFO7a5G7j7OBALeK94EB8YIBafCBAw==')

# The media book's last page, reflowable: players, for the touches and the kept place. A sound alone on its page whose
# first child is its <source>, with nothing between them; a tall empty box (1800 px, about three pages of a 390 x 760
# window, so that its middle one holds nothing); then, from a new page, a video with no size and preload="none", with
# text after it that fills that page at 390 x 760, so that the video's growth pushes the chapter's last line past it.
ALONE = 'break-before:column;break-after:column;-webkit-column-break-before:always;-webkit-column-break-after:always'
PLAYERS = ('<p>Players: a drag along one stays on the page, a swipe beside one turns it.</p>\n'
           f'<div style="{ALONE}"><audio controls="controls" preload="auto" id="alone">'
           '<source src="tone.wav" type="audio/wav"/></audio></div>\n'
           '<div style="height:1800px"></div>\n'
           '<div style="break-before:column;-webkit-column-break-before:always">\n'
           '<p><video controls="controls" preload="none" src="portrait.webm"></video></p>\n'
           + 4 * f'<p>{"A line of text after the video. " * 3}</p>\n'
           + '<p id="players-end">The end of the players.</p></div>\n')


# A picture by src, by srcset (by density, and by width with sizes, one of them "auto, ...", by whose own browser style
# it is drawn 300 x 150 when sizes is left in), in a <picture> and lazy, each with a src, and sound and video by src and
# by a <source> child. A srcset or a <source> names a picture 300 wide (or a file the book lacks, as pages converted
# from the web do), a src one 10 wide: in the reader what shows is the src.
MEDIA = ('<p><img src="plain.png" alt="by src"/></p>\n'
         '<p><img srcset="not-in-the-book.png 1x, wide.png 2x" src="plain.png" alt="by density"/></p>\n'
         '<p><img srcset="wide.png 400w" sizes="50vw" src="plain.png" alt="by width"/></p>\n'
         '<p><img srcset="wide.png 400w" sizes="auto, 50vw" src="plain.png" alt="by automatic width"/></p>\n'
         '<p><picture><source srcset="wide.png" media="(min-width: 1px)"/>'
         '<img src="plain.png" alt="by picture"/></picture></p>\n'
         '<p><img loading="lazy" src="plain.png" alt="lazy"/></p>\n'
         '<p><audio controls="controls" preload="auto" src="tone.wav"></audio>'
         '<audio controls="controls" preload="auto"><source src="tone.wav" type="audio/wav"/></audio></p>\n'
         '<p><video controls="controls" preload="auto" width="200" height="60" src="tone.wav"></video>'
         '<video controls="controls" preload="auto" width="200" height="60">'
         '<source src="tone.wav" type="audio/wav"/></video></p>\n')


def media_book(fixed=False, ident='urn:uuid:5f0d2c8e-0000-4000-8000-0000000000b1'):
    """Pictures, sound and video named each way a chapter can name them (MEDIA), and a picture file (600 x 800) as a
    page of the reading order. In the reader every picture a chapter names has its src's naturalWidth (10, or 200), the
    one with sizes="auto, 50vw" is drawn 10 wide, and every sound and video loads (readyState 4). Reflowable: an XHTML
    chapter, an HTML one and the picture file; in both chapters the paragraph #root-mark is green (the chapter's root
    kept its attributes: the HTML one has xmlns and xml:lang, which the HTML parser gives no namespace), a link at the
    start goes to an <img id="title"> near the end, which its style makes 40 px wide, and between them text with tall
    pictures through it, by width candidates with `sizes` and lazy: the pages must turn to the line #end after all of it
    before the next chapter. A page of players ends the reflowable book (PLAYERS). `fixed`: pre-paginated (600 x 800):
    an XHTML page, the picture file, which shows whole, and an SVG page (a root that is no <html>) holding the same in a
    <foreignObject>."""
    style = ('<style>:root.book:lang(en) #root-mark { color: rgb(0, 128, 0); }\n'
             'img#title { width: 40px; }</style>')
    viewport = '<meta name="viewport" content="width=600, height=800"/>' if fixed else ''
    # Reflowable chapters go on: text with tall pictures through it, several pages of each. The lazy ones a browser left
    # to defer them would size only after the chapter's pages were counted; the ones by width candidates are there for
    # the pages that hold one picture alone at 390 px (the kept place).
    more = '' if fixed else (
        5 * (3 * f'<p>{"The quick brown fox jumps over the lazy dog. " * 6}</p>\n'
             + '<p><img srcset="wide.png 400w" sizes="50vw" src="tall.png" alt="by width"/></p>\n'
             + '<p><img loading="lazy" src="tall.png" alt="lazy"/></p>\n')
        + '<p><img id="title" src="tall.png" alt="titled"/></p>\n')
    link = '' if fixed else '<p><a href="#title">To the titled picture</a></p>\n'
    body = (f'<p id="root-mark">Green when the root keeps its attributes.</p>\n{link}{MEDIA}{more}'
            '<p id="end">The end of the chapter.</p>\n')
    xhtml_page = xhtml('Pictures and sound', body, viewport + style).replace('<html ', '<html class="book" ', 1)
    html_page = ('<!DOCTYPE html>\n<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en" lang="en" class="book">\n'
                 f'<head><meta charset="utf-8"><title>The same in HTML</title>{style}</head>\n<body>\n{body}</body>'
                 '</html>\n')
    svg_page = (f'<?xml version="1.0" encoding="UTF-8"?>\n<svg xmlns="{SVG_NS}" width="600" height="800" '
                'viewBox="0 0 600 800"><foreignObject width="600" height="800">'
                f'<body xmlns="http://www.w3.org/1999/xhtml">\n{MEDIA}</body></foreignObject></svg>\n')
    picture = ('page.png', 'image/png', png(600, 800, (192, 106, 37)))
    pages = [('page1.xhtml', XHTML_TYPE, xhtml_page)]
    pages += ([picture, ('page3.svg', 'image/svg+xml', svg_page)] if fixed
              else [('chapter2.html', 'text/html', html_page), picture,
                    ('players.xhtml', XHTML_TYPE, xhtml('Players', PLAYERS))])
    pictures = {'plain': png(10, 10), 'wide': png(300, 100)}
    files = {'META-INF/container.xml': CONTAINER, 'OEBPS/tone.wav': wav()}
    manifest = [('nav', 'nav.xhtml', XHTML_TYPE, 'nav'), ('tone', 'tone.wav', 'audio/wav', None)]
    if not fixed:
        pictures['tall'] = png(200, 600)
        files['OEBPS/portrait.webm'] = PORTRAIT_WEBM
        manifest.append(('portrait', 'portrait.webm', 'video/webm', None))
    for name, data in pictures.items():
        files[f'OEBPS/{name}.png'] = data
        manifest.append((name, f'{name}.png', 'image/png', None))
    for n, (name, media_type, content) in enumerate(pages, 1):
        files[f'OEBPS/{name}'] = content
        manifest.append((f'p{n}', name, media_type, None))
    files['OEBPS/nav.xhtml'] = nav([('page1.xhtml', 'Pictures and sound')])
    files['OEBPS/content.opf'] = package('A book of pictures and sound' + (', fixed layout' if fixed else ''),
                                         manifest, [f'p{n}' for n in range(1, len(pages) + 1)], ident,
                                         layout='pre-paginated' if fixed else None)
    return make_epub(files)


def write_books(outdir, origin, js_url, board, site='example.com'):
    """The books for a browser check, into `outdir`; their names. `site` is the host (and port) the hostile book's
    addresses of another site name."""
    books = {'plain.epub': plain_book(),
             'hostile.epub': hostile_book(origin, board, post_id=js_url.rsplit('/', 1)[-1], site=site),
             'js-control.epub': js_control_book(origin + js_url),
             'fixed-layout.epub': fixed_layout_book(), 'broken.epub': broken_book(), 'damaged.epub': damaged_book(),
             'fixed-layout-10.epub': fixed_layout_book(10, 'urn:uuid:5f0d2c8e-0000-4000-8000-0000000000f3'),
             'dark-fixed.epub': dark_book(),
             'obfuscated-font.epub': obfuscated_font_book(), 'encrypted.epub': encrypted_book(),
             'aes-font.epub': aes_font_book(), 'svg-pages.epub': svg_pages_book(),
             'media.epub': media_book(), 'media-fixed.epub': media_book(fixed=True),
             'svg-pages-fixed.epub': svg_pages_book(fixed=True), 'xml-stylesheet.epub': xml_stylesheet_book(origin),
             'slow.epub': slow_book(),
             'second.epub': plain_book(title='A second book', ident='urn:uuid:5f0d2c8e-0000-4000-8000-000000000002'),
             'arabic.epub': plain_book(title='Read from the right', ident='urn:uuid:5f0d2c8e-0000-4000-8000-000000000003',
                                       language='ar')}
    os.makedirs(outdir, exist_ok=True)
    for name, data in books.items():
        with open(os.path.join(outdir, name), 'wb') as f:
            f.write(data)
    return sorted(books)


USAGE = "usage: python3 -I tests/epub_books.py OUTDIR ORIGIN JS_URL BOARD [SITE]   (BOARD '' for the public board)"


def parse_command(argv):
    """(OUTDIR, ORIGIN, JS_URL, BOARD, SITE) of a command line, or a ValueError saying what is wrong with it. A short
    command would aim the hostile book at the wrong board (BOARD left out is the public board, whose delete routes are
    open to anyone) and make a js-control that names no post of it, so each of the first four is required, and JS_URL is
    checked against BOARD. The values go into the book's addresses, attributes and JavaScript strings (escape() leaves
    quotes and backslashes alone), and a browser drops a dot segment from a path: ORIGIN's host takes no quote or
    backslash, BOARD is /b/ and a name of letters, digits, - and _ (no dot segment, quote or backslash; never main or
    default, which name the public board, so the book would aim at a board that answers 404), and the id in JS_URL is
    letters and digits, as a post's id is. SITE keeps to a host and a port: a scheme and a slash at the end, the one
    obvious fix, are dropped (the book writes http: addresses), with a line on stderr."""
    n = len(argv)
    if n not in (4, 5):
        raise ValueError(f'{n} argument{"" if n == 1 else "s"}, 4 or 5 wanted')
    outdir, origin, js_url, board, *rest = argv
    if not outdir:
        raise ValueError('OUTDIR is empty')
    if not re.fullmatch(r'https?://[^/\s"\'\\]+', origin):
        raise ValueError(f'ORIGIN {origin!r} is not http://host:port (no path, no slash at the end, no quote or '
                         'backslash)')
    if not re.fullmatch(r'(?:/b/[A-Za-z0-9_-]{1,64})?', board):
        raise ValueError(f'BOARD {board!r} is not /b/<slug> (letters, digits, - and _, 64 at most), or an empty '
                         'argument for the public board')
    if board.lower() in ('/b/main', '/b/default'):
        raise ValueError(f'BOARD {board!r} names the public board (main and default fold to it): give an empty '
                         'argument for it')
    if not re.fullmatch(re.escape(board) + r'/file/[A-Za-z0-9]+', js_url):
        raise ValueError(f"JS_URL {js_url!r} is not BOARD + /file/<id> ({board + '/file/<id>'!r}), the path of the "
                         '.js post on that board')
    given = rest[0] if rest else 'example.com'
    site = re.sub(r'^https?://', '', given).rstrip('/')
    if not re.fullmatch(r'[A-Za-z0-9.-]+(?::[0-9]+)?', site):
        raise ValueError(f'SITE {given!r} is not a host, or host:port')
    if site != given:
        print(f'epub_books: SITE {given!r} taken as {site!r} (a host or host:port; the book writes http: addresses)',
              file=sys.stderr)
    return outdir, origin, js_url, board, site


def main(argv):
    """Writes the books of a command line (parse_command); 0, or 2 with the usage and the reason on stderr."""
    try:
        args = parse_command(argv)
    except ValueError as e:
        print(f'epub_books: {e}\n{USAGE}', file=sys.stderr)
        return 2
    print('\n'.join(write_books(*args)))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
