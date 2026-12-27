'''picture: Open shows a picture on its own in a new tab, where the browser lets it be seen at its full size. A viewer for
the preview plugin.

An image post (the server stores only what it knows as a picture as one), a file post whose bytes are a picture's (a
picture over PICTURE_MAX, 50 MB, is stored as a file, and so is one that was sent as a file), or, on a private or read board
only, a file named .svg, which the server doesn't know and the page shows as a picture by the same rule. The post goes out
inline, under its own type, sandboxed, so a script in an SVG doesn't run. Asked before the text viewer (viewers go by name),
which would show an SVG's source; on a board anyone may post to it is the text viewer that shows it: a browser opens an SVG as a page,
and there no page of a stranger's opens as one (and how long it takes to draw is up to its maker).'''
import filetype

REQUIRES = ['preview']


def is_svg(post):
    return post.type == 'file' and post.filename.lower().endswith('.svg')


def can_preview(post, ctx):
    if is_svg(post):
        return not ctx.anyone_may_post()
    if post.type != 'file':
        return post.type == 'image'
    # Asked for every file post on every list build. The core's own question of an upload (validate_image), of as many bytes,
    # put to filetype's pictures alone: 2.5 µs for a file that is none, where all its kinds take 12. With the opening of the
    # file, a list of 5,000 files took 15 to 45 ms more to build, of about 200 (2026-12-26, a busy host).
    # filetype knows some kinds by two to four letters that a text can start with (BM, GIF, AC10, 8BPS), so the head must
    # hold a NUL too, as a picture's does: all but 5 of 60,000 pictures on one host (2026-12-26). Those 5 were lossy WebPs of
    # 16 MB or more, whose length can have no 0 byte; no text starts as a WebP does, `RIFF....WEBP`.
    with post.open() as f:
        head = f.read(512)
    kind = filetype.image_match(head)
    return kind is not None and kind.mime.startswith('image/') and (b'\0' in head or kind.mime == 'image/webp')


def preview(post, ctx):
    return ctx.send_post('image/svg+xml' if is_svg(post) else None)      # None: what its bytes are
