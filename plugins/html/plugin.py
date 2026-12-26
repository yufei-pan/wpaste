'''html: Open shows an HTML post as the page it is, with its own styles, in a new tab. A viewer for the preview plugin.

A file or a text post named .html or .htm, on a private or read board only: where anyone may post nothing changes, and the
text viewer, asked after this one (viewers go by name), shows an HTML file's source. A paste has no such name (the page
guesses what it is, the server doesn't know), so it gets no Open. The post goes out as its file does at its own address,
under the same policy (POST_CSP) but for its links: what it holds shows, and it runs no script, sends no form and loads
nothing; a link that asks for a new tab gets one, which it wouldn't there.'''
REQUIRES = ['preview']


def can_preview(post, ctx):
    return (post.type in ('file', 'text') and post.filename.lower().endswith(('.html', '.htm')) and
            not ctx.anyone_may_post())


def preview(post, ctx):
    # A file goes out as what its bytes are (None), so a PDF named .html is one still; a text post would be plain text.
    response = ctx.send_post('text/html' if post.type == 'text' else None)
    if response.mimetype == 'text/html':
        # What such a link opens is a page like any other, out of this one's sandbox. It opens on a tap only: no script.
        response.headers['Content-Security-Policy'] = response.headers['Content-Security-Policy'].replace(
            'sandbox', 'sandbox allow-popups allow-popups-to-escape-sandbox', 1)
        # It says charset=utf-8, which wins over the page's own <meta>: right for UTF-8, which no browser guesses in a
        # page that doesn't name it. Bytes that aren't UTF-8 go out with no charset, for the <meta> or a byte-order mark
        # to say. By lines, so that a large file isn't held in memory: no byte of a longer character is a line end.
        try:
            with post.open() as f:
                for line in f:
                    line.decode()
        except UnicodeDecodeError:
            response.content_type = 'text/html'
    return response
