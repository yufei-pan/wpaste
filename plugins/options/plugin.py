'''options: a text post's options blocks become buttons, and a tap posts the chosen option as a reply, so one user (an
agent, say) can post a question with its choices and another who may post on the board can answer by a tap.

The rule (README, "Options reply", says it in the same words): a text post, a paste or a text file of up to 64 KiB, may
hold options blocks. A block starts at a line that is three backticks and the word `options` (```options), the word in
any case, with spaces or tabs allowed before and after it and nothing else on the line, nothing before the backticks.
It ends at the next line that is three backticks alone (spaces or tabs may follow), or at the post's end when none
comes, as Markdown draws a code block left open. Each other line in it is an option, the blanks at both its ends
dropped (str.strip); a blank line is none; an option given twice is one button, at its first place; a post gets buttons
for its first OPTIONS_MAX options, and the rest show only in its text. Lines are split at LF alone, as the page's
Markdown splits them (post.text() has LF line ends; str.splitlines() would also split at U+2028, a form feed and
more, making two buttons of a line the page draws as one). A file post gets none (its text() is None), and so does a
text stored as a file for being over 64 KiB.

No block: a fence of `~~~` or of four backticks, an indented one, one in a list or a quote, or one with another word
after `options` (the page's Markdown may still draw any of them as code). A block written inside another code block
still is one, since the rule follows no other fence: write an example of the syntax indented.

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

# A start line, whole (fullmatch): three backticks, then `options` in any case with any run of spaces and tabs around
# it. re.ASCII keeps the case rule to ASCII letters: without it IGNORECASE also takes `ſ` (U+017F) for an `s`, and `İ`
# and `ı` (U+0130, U+0131) for an `i` (Python 3.13), words the page shows as others.
START = re.compile(r'```[ \t]*options[ \t]*', re.ASCII | re.IGNORECASE)


def read_options(text):
    '''The options of a text's options blocks, in order, each once, at most OPTIONS_MAX (the rule: the docstring).
    Asked for every text post on every list build: a text with no start line in it costs one search (any start line
    holds a match of START; 0.006 ms for 18.7 KB of prose), and the worst 64 KiB post measured, a block of blank
    lines, 3.3 ms (2026-12-13; the startswith before fullmatch keeps 64 KiB of blank lines and then a start at 2.0 ms,
    7.8 without it).'''
    if not START.search(text):
        return []
    found = {}                  # a dict as an ordered set: one button per option, at its first place
    inside = False
    for line in text.split('\n'):           # at LF only, as markdown-it splits; post.text() has LF line ends
        if not inside:
            inside = line.startswith('```') and START.fullmatch(line) is not None
        elif line.rstrip(' \t') == '```':
            inside = False
        else:
            option = line.strip()
            if option:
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
