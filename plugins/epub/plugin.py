'''epub: Open shows an EPUB in a reader page of its own, in a new tab: paging by tap, swipe and keys, the place kept in
that browser, the board's theme followed. A viewer for the preview plugin.

The book is read in the browser by foliate-js (static/foliate/, vendored unchanged; docs/deps.md), which fetches it
from the post's own file URL (same origin: the session cookie carries the login) and shows each chapter in a frame of
the page's own origin (a blob: URL). foliate-js can't stop a book's scripts by itself (its frames need
`allow-same-origin allow-scripts`): the page's policy, EPUB_CSP, does, and the frames take it from the page.'''
import flask

REQUIRES = ['preview']

# What the reader page may load and do (each line's reason beside it). A chapter's frame is a blob: document made by
# the page, so it runs under this same policy: whatever applies to the book applies to the reader's own code too.
EPUB_CSP = '; '.join([
    "default-src 'self'",          # anything not named below (the book's fetch, a worker): wpaste only
    "script-src 'self'",           # wpaste's own files only: no inline script, no blob: (a book's own script, which
                                   # foliate-js makes a blob: URL), no eval; no post is ever sent as JavaScript, so
                                   # 'self' runs no upload ("Uploads are never JavaScript")
    "style-src 'self' blob: data: 'unsafe-inline'",  # the book's style sheets (blob:), its <style> and style="",
                                   # and foliate-js's own <style> (in its shadow DOM, and the reader's colours in each
                                   # chapter); CSS runs no script, and fetches only what the lines below allow
    "img-src 'self' blob: data:",  # the book's pictures (blob: once foliate-js has read them from the zip); nothing
    "font-src 'self' blob: data:", # remote, so a book can't tell another site that it was opened
    "media-src 'self' blob: data:",  # a book's audio or video, the same way
    "frame-src blob:",             # the chapters' frames; a book can't frame a board page or another site
    "object-src 'none'",           # no <object> or <embed> in a book
    "form-action 'none'",          # a form in a book can't post (a disguised button posting to delete_all with the
                                   # reader's login)
    "base-uri 'none'",             # no <base> to point a book's relative URLs at the board
    "frame-ancestors 'self'",      # no other site frames the reader
])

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
    page = ctx.render('reader.html', name=post.filename, book=post.url, board=f'/b/{post.board}' if post.board else '/',
                      key=f'wpaste-epub:{post.board or ""}:{post.id}', script=ctx.static_url('reader.js'),
                      css=ctx.static_url('reader.css'))
    return flask.Response(page, headers={'Content-Security-Policy': EPUB_CSP})
