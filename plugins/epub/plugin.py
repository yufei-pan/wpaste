'''epub: Open shows an EPUB in a reader page of its own, in a new tab: paging by tap, swipe and keys, the place kept in
that browser, the board's theme followed. A viewer for the preview plugin.

The book is read in the browser by foliate-js (static/foliate/, vendored unchanged; docs/deps.md), which fetches it
from the post's own file URL (same origin: the session cookie carries the login) and shows each chapter in a frame of
the page's own origin (a blob: URL). foliate-js can't stop a book's scripts by itself (its frames have
`allow-same-origin allow-scripts`): the page's policy, epub_csp, does, and the frames take it from the page. No script
runs in a book's frame.

What a book can still do is have the browser open a connection to a site it names (a resource hint such as
preconnect or prerender, a frame the policy then refuses): that site learns the reader's address and when, but
nothing of the board, and no cookie.'''
import secrets

import flask

REQUIRES = ['preview']


def epub_csp(nonce):
    '''What the reader page may load and do (each line's reason beside it), for one answer: its own two scripts carry
    `nonce`, made fresh for that answer. A chapter's frame is a blob: document made by the page, so it runs under this
    same policy, and no script runs in it: a book can't know the nonce, so neither its own scripts nor any script wpaste
    serves (a book could name those by their URLs) run there. Top-level navigation is the frames' sandbox's to refuse
    (foliate-js gives them `allow-same-origin allow-scripts` and no `allow-top-navigation`; a test pins it): no CSP
    directive restricts it.'''
    return '; '.join([
        "default-src 'self'",          # anything not named below (the book's fetch): wpaste only
        f"script-src 'nonce-{nonce}'", # the page's theme.js and reader.js, and the modules reader.js imports (static
                                       # and dynamic imports carry the nonce of the script they start from), nothing
                                       # else: no inline script, no blob: (a book's own script, which foliate-js makes
                                       # a blob: URL), no eval, no file of wpaste's that the page didn't name itself,
                                       # and no worker (worker-src falls back to script-src; zip.js runs without one)
        "style-src 'self' blob: data: 'unsafe-inline'",  # the book's style sheets (blob:), its <style> and style="",
                                       # and foliate-js's own <style> (in its shadow DOM, and the reader's colours in
                                       # each chapter); CSS runs no script, and fetches only what the lines below allow
        "img-src 'self' blob: data:",  # the book's pictures (blob: once foliate-js has read them from the zip)
        "font-src 'self' blob: data:", # the book's fonts, the same way
        "media-src 'self' blob: data:",  # a book's audio or video, the same way
        "frame-src blob:",             # the chapters' frames; a book can't frame a board page or another site
        "object-src 'none'",           # no <object> or <embed> in a book
        "form-action 'none'",          # a form in a book can't post (a disguised button posting to delete_all with
                                       # the reader's login)
        "base-uri 'none'",             # no <base> to point a book's relative URLs at the board
        "frame-ancestors 'self'",      # no other site frames the reader
    ])


# A nonce of 128 bits, as CSP Level 3 asks of one ("at least 128 bits long (before encoding)", section 7.1, Nonce
# Reuse), from the system's secure random source; 22 characters of base64url, which a nonce-source takes as they are.
NONCE_BYTES = 16

# The OCF rule (EPUB 3.3, Open Container Format): an EPUB is a zip whose first entry is `mimetype`, stored (not
# compressed) and with no extra field, holding `application/epub+zip`. That entry's local file header has the signature
# PK\3\4 at 0, the method at 8 (0: stored), the name's length at 26 (8) and the extra field's at 28 (0), the name at 30
# and the content right after it, at 38: the first 58 bytes of the file decide, never its name.
EPUB_HEAD = 58


def is_epub(head):
    '''Whether `head`, a file's first EPUB_HEAD bytes, starts an EPUB by the OCF rule.'''
    return (len(head) >= EPUB_HEAD and head[0:4] == b'PK\x03\x04' and head[8:10] == b'\x00\x00' and
            head[26:28] == b'\x08\x00' and head[28:30] == b'\x00\x00' and head[30:38] == b'mimetype' and
            head[38:58] == b'application/epub+zip')


def can_preview(post, ctx):
    # Asked for every post on every list build: a file post's first 58 bytes decide, never the whole file.
    if post.type != 'file':
        return False
    with post.open() as f:
        return is_epub(f.read(EPUB_HEAD))


def preview(post, ctx):
    '''The reader page. Its script (static/reader.js) reads the book's URL and the key of its place (in the browser's
    own storage: wpaste-epub:<board's slug, empty for the public board>:<post id>) from the body's data- attributes.'''
    nonce = secrets.token_urlsafe(NONCE_BYTES)
    page = ctx.render('reader.html', name=post.filename, book=post.url, board=f'/b/{post.board}' if post.board else '/',
                      key=f'wpaste-epub:{post.board or ""}:{post.id}', script=ctx.static_url('reader.js'),
                      css=ctx.static_url('reader.css'), nonce=nonce)
    return flask.Response(page, headers={'Content-Security-Policy': epub_csp(nonce)})
