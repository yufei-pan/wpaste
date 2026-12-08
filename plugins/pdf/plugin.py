'''pdf: Open shows a PDF in the browser's own viewer. A viewer for the preview plugin.'''
REQUIRES = ['preview']


def preview(post, ctx):
    # Asked for every post on every list build: a file post's first 5 bytes decide, never the whole file.
    if post.type != 'file':
        return None
    with post.open() as f:
        if f.read(5) != b'%PDF-':
            return None
    return {'serve': 'application/pdf'}
