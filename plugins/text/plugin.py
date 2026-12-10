'''text: Open shows a text file post as plain text, as it is. A viewer for the preview plugin.

A file post gets Open when its first TEXT_HEAD bytes are UTF-8 with no NUL byte (is_text): a log, CSV or JSON dropped
on the page, or a text over 64 KiB that wpaste stored as a file. Only the head is read, since can_preview is asked for
every post on every list build, so a file that is text in its first 8 KiB and binary after gets Open too, and shows its
bytes as text. Text posts show whole in their card and get no Open. An HTML, SVG or JavaScript file shows its source:
the post's bytes go out as text/plain with nosniff and the sandbox policy (send_post_file), so nothing in it runs.'''
import codecs

REQUIRES = ['preview']

# 8 KiB: up to that the cost of a list build is opening the file, not reading it (5.6 µs per file post, measured
# 2026-12-09, against the pdf viewer's 4.4 for 5 bytes; 64 KiB took 17), and about what git reads to call a file
# binary (FIRST_FEW_BYTES, 8000, xdiff-interface.c) and filetype to match a signature (8192).
TEXT_HEAD = 8192


def is_text(f):
    '''Whether the binary file `f`, at its start, is text by its head: no NUL byte, and UTF-8. A head cut inside a
    character passes; a file that ended inside the head must end on a whole character.'''
    head = f.read(TEXT_HEAD)
    if b'\0' in head:
        return False
    try:
        codecs.getincrementaldecoder('utf-8')().decode(head, final=len(head) < TEXT_HEAD)
    except UnicodeDecodeError:
        return False
    return True


def can_preview(post, ctx):
    if post.type != 'file':
        return False
    with post.open() as f:
        return is_text(f)


def preview(post, ctx):
    return ctx.send_post('text/plain')      # Werkzeug adds the charset
