'''picture: Open shows a picture on its own in a new tab, where the browser lets it be seen at its full size. A viewer for
the preview plugin.

An image post (the server stores only what it knows as a picture as one), or a file named .svg, which the server doesn't
know and the page shows as a picture by the same rule. The post goes out as /image/<id> or /file/<id> sends it: inline,
under its own type, sandboxed, so a script in an SVG doesn't run. Asked before the text viewer (viewers go by name), which
would show an SVG's source.'''
REQUIRES = ['preview']


def can_preview(post, ctx):
    return post.type == 'image' or (post.type == 'file' and post.filename.lower().endswith('.svg'))


def preview(post, ctx):
    return ctx.send_post('image/svg+xml' if post.type == 'file' else None)      # None: what its bytes are
