'''text: Open shows a text file post as plain text, as it is. A viewer for the preview plugin.

A file post gets Open when its first TEXT_HEAD bytes are text with no NUL character (text_charset): UTF-8, or UTF-16
after a byte-order mark (what Windows PowerShell 5.1 writes when output is redirected to a file). That covers a log,
CSV or JSON dropped on the page, or a text over 64 KiB that wpaste stored as a file. Only the head is read, since
can_preview is asked for every post on every list build, so a file that is text in its first 8 KiB and binary after
gets Open too, and shows its bytes as text. Text posts show whole in their card and get no Open. An HTML or JavaScript
file shows its source (an SVG too, where the picture viewer, which is asked first, doesn't take it: on a board anyone may
post to, or when it is off): the post's bytes go out as text/plain, in the charset its head was read in, with nosniff and the sandbox policy (send_post_file), so nothing in it
runs. Any other encoding (Latin-1, Windows-1252, UTF-16 without a mark) keeps only its file link: a known limitation
(docs/limitations.md).'''
import codecs

REQUIRES = ['preview']

# 8 KiB: up to that the cost of a list build is opening the file, not reading it (5.6 µs per file post, measured
# 2026-12-09, against the pdf viewer's 4.4 for 5 bytes; 64 KiB took 17), and about what git reads to call a file
# binary (FIRST_FEW_BYTES, 8000, xdiff-interface.c) and filetype to match a signature (8192).
TEXT_HEAD = 8192
# The two UTF-16 byte-order marks. With one, the head is read as UTF-16 (Python's utf-16 codec takes the mark and its
# byte order) and the answer says charset=utf-16, the label for UTF-16 with a mark (RFC 2781 3.3: a text labelled
# UTF-16LE or UTF-16BE carries none); a browser goes by the mark whatever the label (WHATWG Encoding, "decode": the BOM
# sniff comes first).
UTF16_MARKS = (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)


def text_charset(f):
    '''The charset the binary file `f` is text in, by its head: 'utf-16' when it starts with a UTF-16 byte-order mark
    and reads as UTF-16, else 'utf-8' when it reads as UTF-8; None when it doesn't read, or holds a NUL character. A
    head cut inside a character passes; a file that ended inside the head must end on a whole character.'''
    head = f.read(TEXT_HEAD)
    charset = 'utf-16' if head[:2] in UTF16_MARKS else 'utf-8'
    try:
        text = codecs.getincrementaldecoder(charset)().decode(head, final=len(head) < TEXT_HEAD)
    except UnicodeDecodeError:
        return None
    return None if '\0' in text else charset


def can_preview(post, ctx):
    if post.type != 'file':
        return False
    with post.open() as f:
        return text_charset(f) is not None


def preview(post, ctx):
    with post.open() as f:
        charset = text_charset(f)
    return ctx.send_post(f'text/plain; charset={charset}')
