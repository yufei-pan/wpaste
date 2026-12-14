'''options: a text post's options blocks become buttons, and a tap posts the chosen option as a reply, so one user (an
agent, say) can post a question with its choices and another who may post on the board can answer by a tap.

The rule (README, "Options reply", states the same rule): a text post, a paste or a text file of up to 64 KiB, may hold
options blocks. An options block is a fence as Markdown draws it, and its buttons are exactly the lines a reader sees
inside it. It starts at a line that is three backticks and the word `options` (```options), the word in any ASCII case,
with spaces or tabs allowed before and after it and nothing else on the line, nothing before the backticks: this start
line is our own syntax, and everything else follows the page's Markdown (CommonMark fences). It ends where Markdown
closes a fence: a line of up to three spaces, then three or more backticks, then only spaces or tabs; or at the post's
end when none comes, as Markdown draws a code block left open. Each other line in it is an option, the blanks at both
its ends dropped (str.strip); a blank line is none; an option given twice is one button, at its first place (the same
text: Yes and yes are two); a post gets buttons for its first OPTIONS_MAX options, and the rest show only in its text.
An option of more than OPTION_CHARS_MAX characters is no option: it gets no button and does not count toward the
OPTIONS_MAX, and still shows in the post's text. Lines are split at LF alone (post.text() has LF line ends, as the
page's Markdown has them: markdown-it also turns CR and CRLF into LF, and read_text leaves none); str.splitlines() would
also split at U+2028, a form feed and more, making two buttons of a line the page draws as one. A file post gets none
(its text() is None), and so does a text stored as a file for being over 64 KiB.

Another fence hides what is inside it. A line that opens a fence as Markdown draws it and is not an options start (up to
three spaces, then three or more backticks with no backtick after them on the line, or three or more tildes, with any
info string: ```python, ````options, ```options foo, ~~~, an indented ```options) opens another fence: nothing inside it
is an option or a start, until the line that closes it (the same character, at least as many times as the opening, up to
three spaces before it and only spaces and tabs after it), or until the post's end when there is none. So a post that
shows the syntax inside a fenced example makes no buttons.

Where the rule and the page can differ. The rule reads Markdown's fences in every text post, whatever the page draws: in
a post the page shows as plain text (a .txt file, or a paste with no Markdown sign) the lines show as text and get the
same buttons, and a line there that looks like a fence still opens or closes one for the rule. A code fence inside a
list item is read by its own indentation, as at the top level (a fence line counts when it is indented up to three
spaces), where the page reads it from the item's own indent: a list's code block matches the page when its fence lines
are indented up to three spaces and the item does not end with the block open. A fence line indented four or more spaces
but no more than three past its item's indent (four or five spaces in a top-level `- ` item, say) is a fence to the page
and none to the rule (further in, it is indented code to the page too); and where an item ends with its block open (left
open, or closed by a line outside the item), the page ends the block at the item's end while the rule goes on to its own
close, so a line outside the item that closes it for the rule opens a new fence for the page. Either way the lines after
it can get buttons the page draws as code, or none for a block the page draws. Quotes: the start needs column 0, so a
block inside a quote is none. HTML blocks are not parsed: their lines are read like any others, so a block inside one
(an HTML comment, say) gets buttons the page never shows where it draws raw HTML as HTML (a private or read board; on a
board anyone may post to it shows an HTML post's source and a Markdown post's raw HTML as text, so those lines show),
and a fence line inside one still opens or closes a fence for the rule (a hostile shape, bounded by the length limit and
the cap).

No block: a start of `~~~` or of four backticks, an indented one, one in a list or a quote, or one with another word
after `options` (the page's Markdown may still draw any of them as code).

A tap POSTs the option in the form field `value`. The action posts `re <id>: <value>` as a paste on the post's board
and answers 204, or 400 to a blank or missing value, as /message answers a POST that stores nothing. Any other value is
posted as sent, on any post, with no check that it is one of the post's options: whoever may tap may post any text on
the board anyway (the core gives action buttons, and runs an action, only for a visitor who may post).'''
import re

import flask

# 32 buttons a post: a coding agent's multiple-choice question in a terminal offers at most 16 options (1 to 4
# questions of 2 to 4), and a post may list more choices than that; at 390 px, 32 options of a 35-character label make
# a 1,486 px row (measured 2026-12-13), under two phone screens. The rest show only in the post's text. A cap because
# anyone may post on an open board: one button a line made 32,760 buttons of a 64 KiB post, 2,096,888 bytes of list
# where the post alone is 98,529, an 88 ms list build against 1.2, and a card that took WebKit 0.4 to 0.5 s to build
# (0.07 to 0.26 s without its buttons) on every visitor's page.
OPTIONS_MAX = 32

# An option of more than 200 characters is no option: no button, not counted toward OPTIONS_MAX, still in the post's
# text. A real option is a phrase, and what a longer one costs is the page's layout of its button, which grows faster
# than its length and with the shape of the text: one label of 43,500 characters, Latin and Arabic letters alternating,
# took WebKit 15.5 s and ran 381,941 px past its card (a review's measurement, 2026-12-13). 32 labels of N characters
# with no space to wrap at, at 390 px, in Playwright's Chromium 160 and WebKit 27.2 (the layout of the buttons' row,
# fresh random text each time, the median of 5 runs on 2026-12-13): N 100: Chromium 5 to 9 ms, WebKit 10 to 14 ms in
# Latin and Arabic letters alternating or digits and Arabic, 42 ms in Arabic alone; N 200: Chromium 9 to 19, WebKit 26
# to 48, 161 in Arabic alone; N 400: Chromium 28 to 36, WebKit 92 to 133, 596 in Arabic alone. 200 keeps the worst card
# under a fifth of a second in WebKit (the slowest engine) and fits a sentence of about 30 words; each such post on
# the board costs every visitor that much.
OPTION_CHARS_MAX = 200

# A start line, whole (fullmatch): three backticks, then `options` in any case with any run of spaces and tabs around
# it. re.ASCII keeps the case rule to ASCII letters: without it IGNORECASE also takes `ſ` (U+017F) for an `s`, and `İ`
# and `ı` (U+0130, U+0131) for an `i` (Python 3.13), words the page shows as others. The blanks are ours, ASCII only:
# the page draws a fence for the word with a no-break space or an ideographic space beside it too, and that makes no
# buttons (the docstring: the start line is our own syntax).
START = re.compile(r'```[ \t]*options[ \t]*', re.ASCII | re.IGNORECASE)

# A line that can open or close a fence, as markdown-it reads one (CommonMark): up to three spaces (a tab, or a fourth
# space, makes indented code), then a run of three or more backticks or of three or more tildes, then the rest of the
# line (group 2: an opening's info string; a closing's must be only spaces and tabs). The run takes every marker
# character it can, so the info string never starts with the same character.
FENCE = re.compile(r' {0,3}(`{3,}|~{3,})(.*)')
FENCE_LEAD = (' ', '`', '~')      # what such a line starts with: the cheap test before the regex


def read_options(text):
    '''The options of a text's options blocks, in order, each once, at most OPTIONS_MAX (the rule: the docstring).
    Asked for every text post on every list build: a text with no start line in it costs one search (any start line
    holds a match of START; 0.006 ms for 18.7 KB of prose), and the lines of one with a start are read once, a line
    that cannot be a fence skipping the regex (the slowest 64 KiB shapes measured, medians of 9 on 2026-12-13 at a host
    load average of 16: 9,360 indented closes 5.4 ms, 32,000 one-letter options 4.3 ms, 65,000 blank lines before or
    after a start 2.9 and 4.6 ms, 6,500 lines of three backticks and a word 4.1 ms).'''
    if not START.search(text):
        return []
    found = {}                  # a dict as an ordered set: one button per option, at its first place
    fence = None                # the fence the page has open at this line: (character, run length, an options block?)
    for line in text.split('\n'):          # at LF only, as markdown-it splits; post.text() has LF line ends
        m = FENCE.match(line) if line.startswith(FENCE_LEAD) else None
        if fence is None:
            if m is not None:
                if START.fullmatch(line) is not None:
                    fence = ('`', 3, True)
                elif m[1][0] == '~' or '`' not in m[2]:     # a backtick fence's info string holds no backtick
                    fence = (m[1][0], len(m[1]), False)
        elif m is not None and m[1][0] == fence[0] and len(m[1]) >= fence[1] and not m[2].strip(' \t'):
            fence = None
        elif fence[2]:
            option = line.strip()
            if option and len(option) <= OPTION_CHARS_MAX:
                found[option] = None
                if len(found) == OPTIONS_MAX:
                    break
    return list(found)


def buttons(post, ctx):
    text = post.text()
    if text is None:            # a file post
        return []
    return [{'label': option, 'kind': 'action', 'value': option} for option in read_options(text)]


def action(post, ctx):
    value = flask.request.form.get('value', '')
    if not value.strip():
        return {'success': False, 'error': 'nothing to post'}, 400
    ctx.post_text(f're {post.id}: {value}')
    return None                 # 204: done (the page reads no body); the core moves the board's clock
