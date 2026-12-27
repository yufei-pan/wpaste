'''picture: Open shows a picture on its own in a new tab, where the browser lets it be seen at its full size. A viewer for
the preview plugin.

An image post (the server stores only what it knows as a picture as one), or, on a private or read board only, a file
named .svg, which the server doesn't know and the page shows as a picture by the same rule. The post goes out inline, under
its own type, sandboxed, so a script in an SVG doesn't run. Asked before the text viewer (viewers go by name), which would
show an SVG's source; on a board anyone may post to it is the text viewer that shows it: a browser opens an SVG as a page,
and there no page of a stranger's opens as one (and how long it takes to draw is up to its maker).'''
REQUIRES = ['preview']


def can_preview(post, ctx):
    if post.type == 'file' and post.filename.lower().endswith('.svg'):
        return not ctx.anyone_may_post()
    return post.type == 'image'


def preview(post, ctx):
    return ctx.send_post('image/svg+xml' if post.type == 'file' else None)      # None: what its bytes are
