'''epub: Open shows an EPUB in a reader page of its own, in a new tab: paging by tap, swipe and keys, the place kept in
that browser, the board's theme followed. A viewer for the preview plugin.

What a reader sees, which posts get Open, and what a book can and can't do in the reader: README, Plugins (the EPUB
reader's four paragraphs). The page's policy is epub_csp's below; the policy each file of a book carries, and the rest
of what the page's script does, are static/reader.js's; foliate-js, which draws the book: docs/deps.md.'''
import secrets

import flask

REQUIRES = ['preview']


def epub_csp(nonce):
    '''What the reader page may load and do (each line's reason beside it), for one answer: its own two scripts carry
    `nonce`, made fresh for that answer. A chapter's frame keeps its own blank document, which the reader fills from
    the chapter's file (reader.js, fillFrame: no chapter's frame goes to a blob: address, which Firefox for iPhone
    makes a download), so it runs under this same policy too, as a frame's blank document takes its parent's (besides
    the book's own, which the parser meets there first), and no script runs in it: a book can't know the nonce, so
    neither its own scripts nor any script wpaste serves (a book could name those by their URLs) run there. Opened on
    its own by its blob: address, a book's file has only the policy it carries in Chromium; WebKit, as the HTML
    standard has it, gives it this one too (unchecked in Safari itself: Playwright's WebKit opens no blob: address in
    a tab). A frame's own navigation to the top is the frames' sandbox's to refuse (foliate-js gives them
    `allow-same-origin allow-scripts` and no `allow-top-navigation`; a test pins it): no CSP directive restricts it.
    What no policy or sandbox refuses is what the browser does at the reader's own act: a link opened in a new tab (a
    middle click, the menu's Open in New Tab) goes to the link's own address, a relative one resolved against the
    reader's: a link relative to the book (most are) opens a Not Found page, and a root-relative one opens that path of
    the site (such as /messages): each a GET of the board's own site with the reader's login, which changes no post or
    setting beyond what any visit to the board does. `//host` to another host opens that host, which gets none
    of wpaste's cookies.'''
    return '; '.join([
        "default-src 'self'",          # anything not named below: wpaste only
        "connect-src 'self' blob:",    # the book's fetch (wpaste), and each chapter's file read back from its blob:
                                       # URL to fill its frame (reader.js, fillFrame). A ping from a book's link to the
                                       # board would pass this: the book's own policy (default-src 'none', reader.js),
                                       # which a chapter's frame has too, stops it only where a browser applies it to
                                       # pings: Playwright's WebKit sent one from a chapter's frame (seen once,
                                       # 2026-12-08; a framed page's, left-clicked, sent none on 2026-12-09;
                                       # Safari unchecked). So fillFrame takes every ping out of a chapter (not a
                                       # <template>'s content, which is inert; a page a chapter frames keeps its ping)
        f"script-src 'nonce-{nonce}'", # the page's theme.js and reader.js, and the modules reader.js imports (static
                                       # and dynamic imports carry the nonce of the script they start from), nothing
                                       # else: no inline script, no blob: (a book's own script, which foliate-js makes
                                       # a blob: URL), no eval, no file of wpaste's that the page didn't name itself,
                                       # and no worker (worker-src falls back to script-src; zip.js runs without one)
        "style-src 'self' blob: data: 'unsafe-inline'",  # the book's style sheets (blob:), its <style> and style="",
                                       # and foliate-js's own <style> (in its shadow DOM, and the reader's colours in
                                       # each chapter); CSS runs no script, and fetches only what the lines below allow
        "img-src blob: data:",         # the book's pictures (blob: once foliate-js has read them from the zip), and
                                       # nothing of wpaste's: foliate-js copies a chapter's background into this page
                                       # (paginator.js getBackground), so with 'self' a book's `background: url(...)`
                                       # made the page fetch any board address with the reader's login
        "font-src blob: data:",        # the book's fonts, the same way (the page's own CSS loads no font or picture)
        "media-src blob: data:",       # a book's audio or video, the same way
        "frame-src blob:",             # a file of the book framed in a chapter (the reader's frame for each chapter
                                       # loads no address: it is filled); a book can't frame a board page or another
                                       # site
        "object-src 'none'",           # no <object> or <embed> in a book
        "form-action 'none'",          # a form in a book can't post (a disguised button posting to delete_all with
                                       # the reader's login); in Chromium the frames' sandbox (no allow-forms)
                                       # refuses it first
        "base-uri 'none'",             # no <base> to point a book's relative URLs at the board
        "frame-ancestors 'self'",      # no other site frames the reader
    ])


# A nonce of 128 bits, as CSP Level 3 asks of one ("at least 128 bits long (before encoding)", section 7.1, Nonce
# Reuse), from the system's secure random source; 22 characters of base64url, which a nonce-source takes as they are.
NONCE_BYTES = 16

# Which file posts get Open. The EPUB standard (EPUB 3.3, Open Container Format) makes an EPUB a zip whose first entry
# is `mimetype`, stored (not compressed) and with no extra field, holding `application/epub+zip`; foliate-js reads books
# made otherwise all the same (it finds a book's files by the zip's directory, in any order), and some are: Info-ZIP's
# `zip` without -X puts extra fields on that entry, and some books put `mimetype` last or compress it. So a file post
# gets Open when it is a zip (it starts with a local file header, PK\3\4) and either its first entry is `mimetype`,
# stored, holding that type, read by the header's own name and extra-field lengths (Info-ZIP's books too, whatever
# their name), or its name ends in .epub, in any case (a book with `mimetype` later or compressed gets Open only so).
# A zip named .epub that holds no book opens to the reader's error line, and Download.
ZIP_HEADER = 30                      # a local file header's fixed part: the method at 8, the lengths at 26 and 28
MIMETYPE, EPUB_TYPE = b'mimetype', b'application/epub+zip'


def is_epub(f, name):
    '''Whether the file `f` (binary, at its start), a post named `name`, gets the reader. It reads the local header's
    fixed part, and only when that names an entry of 8 bytes, stored, the name, the extra field (its length is 16
    bits: 64 KiB at most) and 20 bytes of content.'''
    head = f.read(ZIP_HEADER)
    if head[:4] != b'PK\x03\x04':
        return False
    if name.lower().endswith('.epub'):
        return True
    if head[8:10] != b'\x00\x00' or head[26:28] != len(MIMETYPE).to_bytes(2, 'little'):
        return False
    extra = int.from_bytes(head[28:30], 'little')
    rest = f.read(len(MIMETYPE) + extra + len(EPUB_TYPE))
    return rest[:len(MIMETYPE)] == MIMETYPE and rest[len(MIMETYPE) + extra:] == EPUB_TYPE


def can_preview(post, ctx):
    # Asked for every post on every list build: a few bytes of a file post decide (is_epub), never the whole file.
    if post.type != 'file':
        return False
    with post.open() as f:
        return is_epub(f, post.filename)


def preview(post, ctx):
    '''The reader page. Its script (static/reader.js) reads the book's URL and the key of its place (in the browser's
    own storage: wpaste-epub:<board's slug, empty for the public board>:<post id>) from the body's data- attributes.'''
    nonce = secrets.token_urlsafe(NONCE_BYTES)
    page = ctx.render('reader.html', name=post.filename, book=post.url, board=f'/b/{post.board}' if post.board else '/',
                      key=f'wpaste-epub:{post.board or ""}:{post.id}', script=ctx.static_url('reader.js'),
                      css=ctx.static_url('reader.css'), nonce=nonce)
    return flask.Response(page, headers={'Content-Security-Policy': epub_csp(nonce)})
