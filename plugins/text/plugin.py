'''text: Open shows a text file post as plain text, as it is. A viewer for the preview plugin.

A file post gets Open when its first TEXT_HEAD bytes are text (text_type): a log, CSV or JSON dropped on the page, or a
text over 64 KiB that wpaste stored as a file. UTF-8, and UTF-16 after a byte-order mark (what Windows PowerShell 5.1
writes when output is redirected to a file), go out under their own charset. A text in another encoding (Windows-1252,
GBK, Shift JIS) doesn't say which, so it goes out with no charset and the browser picks one: Chromium and Firefox guess
it from the text, WebKit (Safari) takes the device's own default, which goes by its language or region, Windows-1252 for
English (docs/limitations.md). No Open: a head with a NUL character (a binary file, UTF-16 without a mark), one in
another encoding with a control byte that only a binary file holds, and one that doesn't read as UTF-16 after its mark.
Only the head is read, since can_preview is asked for every post on every list build, so a file that is text in its
first 8 KiB and binary after gets Open too, and shows its bytes as text. Text posts show whole in their card and get no
Open here (one named .html may, from the HTML viewer). A JavaScript file shows its source, and so do an HTML file and an
SVG where the HTML and the picture viewer, which are asked first, don't take them: on a board anyone may post to, or when
they are off. The post's bytes go out as text/plain, with nosniff and the sandbox policy (send_post_file), so nothing in
it runs, whatever encoding the browser picks.'''
import codecs
import re

REQUIRES = ['preview']

# 8 KiB: up to that the cost of a list build is opening the file, not reading it (5.6 µs per file post, measured
# 2026-12-09, against the pdf viewer's 4.4 for 5 bytes; 64 KiB took 17), and about what git reads to call a file
# binary (FIRST_FEW_BYTES, 8000, xdiff-interface.c) and filetype to match a signature (8192). A text in another encoding
# costs more, being read twice: 1,000 GBK logs added 75 ms to a list build of 60 (2026-12-24, a loaded host).
TEXT_HEAD = 8192
# The two UTF-16 byte-order marks. With one, the head is read as UTF-16 (Python's utf-16 codec takes the mark and its
# byte order) and the answer says charset=utf-16, the label for UTF-16 with a mark (RFC 2781 3.3: a text labelled
# UTF-16LE or UTF-16BE carries none); a browser goes by the mark whatever the label (WHATWG Encoding, "decode": the BOM
# sniff comes first).
UTF16_MARKS = (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)
# What tells a binary file from a text in another encoding: a "binary data byte" of the WHATWG MIME Sniffing standard
# (section 3), by which browsers tell them apart too. Of the encodings a browser reads, only UTF-16 writes letters with
# one.
BINARY_BYTE = re.compile(rb'[\x00-\x08\x0B\x0E-\x1A\x1C-\x1F]')


def text_type(f):
    '''The media type to show the binary file `f` as, by its head; None when it is no text. text/plain with
    charset=utf-16 when it starts with a UTF-16 byte-order mark and reads as UTF-16, with charset=utf-8 when it reads as
    UTF-8 (either with no NUL character; a head cut inside a character passes) or does but for a few broken bytes (a log
    cut inside a character, a stray byte), and with no charset when it is a text in another encoding.'''
    head = f.read(TEXT_HEAD)
    charset = 'utf-16' if head[:2] in UTF16_MARKS else 'utf-8'
    try:
        text = codecs.getincrementaldecoder(charset)().decode(head, final=len(head) < TEXT_HEAD)
        if '\0' in text:
            return None
    except UnicodeDecodeError:
        # No Open when what follows a UTF-16 mark doesn't read as UTF-16: a browser goes by the mark whatever is sent,
        # so there is no other encoding to leave it to. Nor with a NUL byte: a binary file, or UTF-16 without a mark.
        if charset == 'utf-16' or b'\0' in head:
            return None
        # Broken UTF-8 holds many more whole characters past ASCII than broken ones. Another encoding's bytes, read as
        # UTF-8, hold hardly any whole one, but a few by chance: GBK's `设备状态` reads as three whole and one broken. So
        # UTF-8 takes more than four whole to each broken one. Tried on real sentences in eight encodings (GBK, Big5,
        # Shift JIS, EUC-JP, EUC-KR, code page 866, KOI8-U, Windows-874): 1 of 48,000 texts with some 20 bytes past
        # ASCII passed for UTF-8, none of 144,000 with 160 or more; and 10 of 199,949 runs of 3 to 10 Chinese, Japanese
        # or Korean letters, where a bare majority of whole ones passed 2,801 (2026-12-25). The price is a UTF-8 text,
        # however long, with a broken byte and few characters past ASCII in its head (an English log with a dash or a
        # tick here and there): it goes out with no charset, and those few show in wrong letters, as no browser guesses
        # UTF-8.
        text = head.decode('utf-8', 'replace')
        past_ascii = len(text) - len(text.encode('ascii', 'ignore'))
        if past_ascii <= 5 * text.count('\ufffd'):
            # The other control bytes count only here: a terminal capture in whole UTF-8, or in broken UTF-8 with enough
            # whole characters past ASCII, holds BEL and backspace and opens.
            return None if BINARY_BYTE.search(head) else 'text/plain'
    return f'text/plain; charset={charset}'


def can_preview(post, ctx):
    if post.type != 'file':
        return False
    with post.open() as f:
        return text_type(f) is not None


def preview(post, ctx):
    with post.open() as f:
        content_type = text_type(f)
    response = ctx.send_post(content_type)
    response.content_type = content_type      # send_post adds charset=utf-8 to a bare text/plain
    return response
