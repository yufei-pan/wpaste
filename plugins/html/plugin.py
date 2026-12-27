'''html: Open shows an HTML post as the page it is, with its own styles, in a new tab. A viewer for the preview plugin.

A file or a text post named .html or .htm, on a private or read board only: where a stranger may post, an HTML file is a
download at its own address, and the text viewer, asked after this one (viewers go by name), shows its source. A paste has no such name (the page
guesses what it is, the server doesn't know), so this viewer never takes one. The post goes out under the policy that an
HTML file has at its own address (POST_CSP): what it holds shows, and it runs no script, sends no form and loads nothing.
One thing more is allowed: a link in it may open a new tab.'''
import codecs

REQUIRES = ['preview']

# How much of a page is looked at for its encoding. A page's first letter past ASCII can stand behind its style sheets and
# data: pictures (all of Bootstrap is 233 KB), and reading 1 MiB takes about a millisecond. Not the whole file: it may
# have 16 GB, on one line, and whoever makes a board of their own may open one.
HTML_HEAD = 1024 * 1024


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
        # to say. (The decoder lets a character pass that the head's end cuts.)
        with post.open() as f:
            head = f.read(HTML_HEAD)
        try:
            codecs.getincrementaldecoder('utf-8')().decode(head)
        except UnicodeDecodeError:
            response.content_type = 'text/html'
    return response
