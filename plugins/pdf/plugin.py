'''pdf: Open shows a PDF in the browser's own viewer. A viewer for the preview plugin.'''
REQUIRES = ['preview']


def can_preview(post, ctx):
    # Asked for every post on every list build: a file post's first 5 bytes decide, never the whole file.
    if post.type != 'file':
        return False
    with post.open() as f:
        return f.read(5) == b'%PDF-'


def preview(post, ctx):
    # Inline, as /file/<id> sends it: with no CSP, since browsers have refused to show a PDF under a restrictive one.
    return ctx.send_post('application/pdf')
