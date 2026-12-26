'''The page's text detection (scripts.js: isHTML, MARKDOWN_STRONG, MARKDOWN_WEAK, looksLikeCode, looksLikeMarkdown,
detectTextMode) runs on every paste's text, on every page load and every poll that brings it, in every visitor's tab,
and anyone may post to a public board. A pattern that backtracks on a long run of blank lines or spaces held the tab
for seconds (a 3 KB paste of blank lines: 4 s, measured in Chromium and WebKit; 64,000 spaces: 1.5 s). No test here
runs the page: the patterns are taken out of scripts.js and timed in Python's `re`, a backtracking engine as the
browsers' are, though not the same one (it differs from JavaScript's on line ends and character classes: a carriage
return never reaches the page's detection, as read_text in app.py reads a post's text with universal newlines, but a
U+2028 does), and the answers of the rewritten patterns are compared with the ones they replaced.'''
import json
import random
import re
import signal
import time

import pytest

from conftest import ROOT, code_lines

with open(f'{ROOT}/static/js/scripts.js', encoding='utf-8') as f:
    SCRIPT = code_lines(f.read())

# A JavaScript regular expression literal: after something that can't end an operand, `/`, a body (an escape, a
# class or any other character but `/`), `/`, its flags.
LITERAL = re.compile(r"(?<![\w)\]'\"])/(?![/*])((?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+)/([dgimsuvy]*)")


def literals(first, last):
    '''The regex literals of the script's lines from the one that starts with `first` to the one that starts with
    `last` (not included), as Python patterns: JavaScript's flags m and i are Python's; g is only how the page uses
    it (all matches), so it is returned beside the pattern.'''
    start = next(i for i, line in enumerate(SCRIPT) if line.startswith(first))
    end = next(i for i, line in enumerate(SCRIPT) if i > start and line.startswith(last))
    found = LITERAL.findall('\n'.join(SCRIPT[start:end]))
    return [(re.compile(body.replace('\\/', '/'), (re.M if 'm' in flags else 0) | (re.I if 'i' in flags else 0)),
             'g' in flags, body) for body, flags in found]


STRONG = literals('const MARKDOWN_STRONG', 'const MARKDOWN_WEAK')
WEAK = literals('const MARKDOWN_WEAK', 'function looksLikeCode')
CODE = literals('function looksLikeCode', 'const NO_MARKDOWN')
STARTS = literals('const NO_MARKDOWN', 'function isJSON')                          # what no Markdown starts with
NAMES = literals('const MARKDOWN_NAME', 'async function fetchMessages')           # the file name's two tests
EVERY = literals('function isHTML', 'async function fetchMessages')


def test_every_pattern_of_the_detection_is_found():
    '''The timing below is only as good as the list of patterns: four strong signs, six weak, the three code hints, the
    start that is no Markdown, the two name tests and holdsMarkdown's three, and the whole of the detection's code holds no
    other literal.'''
    assert (len(STRONG), len(WEAK), len(CODE), len(STARTS), len(NAMES)) == (4, 6, 3, 1, 2)
    assert len(EVERY) == 19, [body for _, _, body in EVERY]


# The longest a post can be as text is TEXT_POST_MAX, 64 KiB, so no input here is longer than 65,536 characters.
# What a run of one kind costs the patterns is what these find: blank lines (the line anchors started again at each),
# spaces and tabs (a pattern with two optional runs side by side split one every way), a `[` that was never closed,
# lines of a space and a line break, and a table separator that never ends.
HOSTILE = {
    'blank lines, 20,000': '\n' * 20_000,
    'blank lines, 64,000': '\n' * 64_000,
    'a line, 3,000 blank lines, a line': 'x\n' + '\n' * 3_000 + 'x',
    'spaces, 64,000': ' ' * 64_000,
    'tabs, 64,000': '\t' * 64_000,
    'spaces, then text': ' ' * 63_999 + 'x',
    'a space and a line break, 32,000 times': ' \n' * 32_000,
    'unclosed `[`, 64,000': '[' * 64_000,
    'unclosed `[a`, 32,000': '[a' * 32_000,
    'a marker, then 64,000 blank lines': '-' + '\n' * 64_000,
    'a table separator row, then 64,000 spaces and text': '|---|---|' + ' ' * 63_990 + 'x',
    'dashes, 64,000': '-' * 64_000,
    'bars and dashes, 16,000 times': '|---' * 16_000,
    'bold marks, 16,000 times': '**a ' * 16_000,
    'a separator row without its last bar, then 63,991 spaces and text': '|---|---' + ' ' * 63_991 + 'x',
    'a rule, then 63,997 spaces and text': '---' + ' ' * 63_997 + 'x',
    'a semicolon, then 63,999 spaces and text': ';' + ' ' * 63_999 + 'x',
    'a line, an underline, then 63,990 spaces and text': 'x\n---' + ' ' * 63_990 + 'x',
}
# The same shapes, made from the patterns themselves rather than listed one by one: each token, then a run of one kind
# of character to the bound, then `x`; and each token repeated to the bound. A pattern that backtracks on a run, or
# restarts at each repeat of its own opening, fails one of them.
# TOKENS is made by hand, by one rule: for each pattern, its start (what it needs to begin), then its start up to each
# repeated part of each alternative (a link's text, its address and the address's prefixes; a table separator's bars and
# dashes; a marker's blank space), so a run of any kind runs into each repeated part. `test_every_character_the_patterns_
# write_is_in_a_token` checks that no character a pattern writes is in no token (a `)` and a `+` once were not).
TEXT_MAX = 65_536    # TEXT_POST_MAX in app.py: no text the page renders is longer, in characters, than its UTF-8 bytes
TOKENS = ['```', '[a](/', '[a](/[]', '[a](/]', '[a](/[', '[a](/a](', '[a](http://', '[a](https://', '[a](#', '[a](./',
          '[a](../', '[a]', '[a', '[', ']', '(', ')', '|', '|---', '|---|---', '|---|---|', ':---:', '---', '===', '**',
          '**a', '*', '-', '+', '#', '# ', '#!', '- ', '* ', '+ ', '1.', '1. ', '>', '> ', '`', '`a', 'x\n', 'x\n---',
          'x\n===', ';', '{', '}', 'a:', ' a:', '.md', '.markdown', '.htm', '.html', 'x',
          '<!doctype', '<html', 'diff -', 'commit 0123456789abcdef', 'commit 0123456 (', 'commit 0123456 (a)\nauthor: ',
          'commit 0123456\nmerge: ', 'from 0123456789',
          '--- a', '--- a\n+++ ', '*** a', '*** a\n--- ', '1,2c3,', '1c2\n< ']
# The kinds of run are derived from the patterns' own text (a hand list of them missed one in every round: a run of
# digits, then of letters), by three rules. 1: every character the patterns write that is not a letter, an escape read
# as what it stands for (`\n` is a line feed, `\[` a bracket); a class (`\s`, `\d`) adds nothing here. 2: one of each
# kind a class can match that no pattern writes: a digit, an underscore (a word character), and each ASCII blank
# character (`\s` also holds a form feed and a vertical tab). 3: each pair of the four blanks a pattern tells apart (a
# space, a tab, a line feed, a carriage return), both ways round: a pattern with two optional runs side by side splits
# a run of one kind every way, and a pair is two kinds in one run, so a run can end where a class ends and another
# starts. In Python's `re`, a form feed, a vertical tab and a carriage return are in the same classes (only `\s` and
# `.` hold any of them), so a pair with a form feed or a vertical tab adds an input and no case: that is this model's,
# not a browser's, where a carriage return ends a line for `^`, `$` and `.` and the other two don't (no carriage return
# reaches the page's detection: read_text reads a post's text with universal newlines). The letters are a fixed list
# (LETTERS), never the ones the patterns happen to hold: a pattern rewritten with other words would otherwise change
# which runs are tried; a letter a pattern writes that is
# not in the list fails `test_the_run_kinds_are_made_from_the_patterns_and_from_every_class_they_hold`.
ESCAPES = {'n': '\n', 't': '\t', 'r': '\r'}
CLASSES = 'sSdDwWbB'
LETTERS = 'acdefghiklmnoprstuwy'  # the letters of the words the patterns write (http, markdown, html, diff, author)


def written(bodies):
    '''Every character the patterns' text writes (rule 1).'''
    return {ESCAPES.get(escaped, escaped) if escaped else plain
            for body in bodies for escaped, plain in re.findall(r'\\(.)|(.)', body, re.S)
            if not escaped or escaped not in CLASSES}


BLANKS = ' \t\n\r'
KINDS = sorted({c for c in written(body for _, _, body in EVERY) if not c.isalpha()} | set(LETTERS) | set('1_')
               | set(BLANKS + '\f\v'))
PAIRS = [a + b for a in BLANKS for b in BLANKS if a != b]
RUNS = {repr(run): run for run in KINDS + PAIRS}
GENERATED = {}
for token in TOKENS:
    for name, run in RUNS.items():
        GENERATED[f'{token!r}, then {name} to the bound, then x'] = (
            token + run * ((TEXT_MAX - len(token) - 1) // len(run)) + 'x')
    GENERATED[f'{token!r} repeated to the bound'] = token * (TEXT_MAX // len(token))
# The slowest any pattern took on any input above, those listed and those in GENERATED (then 3,204 inputs; Python 3.13, in
# Docker, best of three): 3.7 ms of CPU time (2026-12-21, at load averages of 290 to 530), and 2.0 ms by the clock at a
# load of 8 (2026-12-13). The patterns they replaced took, by the clock, on 20,000 blank lines, 0.31 s (`^\s*>\s+\S`)
# and, for four others, until STOP stopped them, and on the first 14 inputs above some old pattern reached STOP on 10 (a
# count that moves with STOP; at a STOP of 2 s it was 9, and the unclosed `[a`, 32,000 times, took one old pattern
# 1.8 s). 100 ms is 27 times the slowest, room for a core that is slow or shared, and under a third of the shortest old
# time.
BOUND = 0.1
# A pattern that is not done by then is stopped (an old one would run for minutes or more) and fails the test. 0.5 s is
# 5 times BOUND and over 130 times the slowest pattern on any of these inputs, and a pattern that ends there has already
# failed the test, which BOUND decides: STOP only keeps a quadratic or cubic pattern from taking the whole file with it,
# as every input runs every pattern. With a list indent of `^\s*` (one pattern of the page made quadratic again) 340 of
# the inputs fail and the file ends in 183 s with its summary (2026-12-13, STOP then by the clock); at a STOP of 2 s the
# same file was at 86% when a 600 s limit on the run ended it, with no summary.
STOP = 0.5


class Slow(Exception):
    pass


def stop(*_):
    raise Slow


def timed(regex, every, text):
    '''Seconds of CPU time one pattern takes on `text`, as the page runs it (all matches for the one it counts, else the
    first); STOP when it is not done by then. CPU time, not the clock's: on a busy host a pattern waits for a core, and
    by the clock that wait failed patterns that take milliseconds.'''
    signal.signal(signal.SIGPROF, stop)
    signal.setitimer(signal.ITIMER_PROF, STOP)
    started = time.process_time()
    try:
        regex.findall(text) if every else regex.search(text)
    except Slow:
        return STOP
    finally:
        signal.setitimer(signal.ITIMER_PROF, 0)
    return time.process_time() - started


def test_every_character_the_patterns_write_is_in_a_token():
    '''TOKENS is a hand list: a character that a pattern writes and no token holds is a part of a pattern that no
    generated input starts (the `)` that ends a link, the `+` of a list marker were such). Left out: the characters
    that are syntax and never text (the anchors, a lazy or optional mark, a lookahead's `!`, and the counts and comma of
    `{3,}` and `{1,6}`) and the blank characters, which the run kinds hold (a tab is written only in `[ \\t]`).'''
    syntax = set('^$?!,36') | set(BLANKS)
    assert written(body for _, _, body in EVERY) - syntax - set(''.join(TOKENS)) == set()


def test_the_run_kinds_are_made_from_the_patterns_and_from_every_class_they_hold():
    '''The three rules above: each character the patterns write is a kind (a letter among the fixed LETTERS, so a
    pattern that writes another letter fails here), so are a digit, an underscore and each blank character, and so is
    each pair of the four blanks a pattern tells apart, both ways round.'''
    assert written(body for _, _, body in EVERY) <= set(KINDS)
    assert set(KINDS) >= set(LETTERS) | set('1_ \t\n\r\f\v')
    assert sorted(PAIRS) == sorted(a + b for a in ' \t\n\r' for b in ' \t\n\r' if a != b) and len(PAIRS) == 12
    assert len(RUNS) == len(KINDS) + len(PAIRS)


@pytest.mark.parametrize('what', {**HOSTILE, **GENERATED})
def test_no_pattern_of_the_detection_backtracks_on_a_long_run(what):
    text = HOSTILE.get(what) or GENERATED[what]
    assert len(text) <= TEXT_MAX
    slow = []
    for regex, every, body in EVERY:
        seconds = timed(regex, every, text)
        if seconds >= BOUND:
            slow.append(f'{seconds:.2f} s: {body}')
    assert not slow, f'{what}: {slow}'


# The patterns as they were before (7c48229), for what they answer.
OLD_STRONG = [r'```[\s\S]*?```',
              r'\[[^\]\n]+\]\((https?:\/\/|\/|#|\.\.?\/)[^)\s]*\)',
              r'^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$',
              r'(^|[\s(])\*\*\S(?:[^*\n]*\S)?\*\*']
OLD_WEAK = [r'^#{1,6}\s+\S', r'^\s*[-*+]\s+\S', r'^\s*\d+\.\s+\S', r'^\s*>\s+\S', r'`[^`\n]+`',
            r'^\S.*\n(={3,}|-{3,})\s*$']
OLD_CODE = [r'^#!', r'[;{}]\s*$', r'^\s*[\w.-]+:(\s|$)']


def old(patterns, multiline):
    return [re.compile(p.replace('\\/', '/'), re.M if multiline[i] else 0) for i, p in enumerate(patterns)]


OLD = (old(OLD_STRONG, [0, 0, 1, 1]), old(OLD_WEAK, [1, 1, 1, 1, 0, 1]), old(OLD_CODE, [0, 1, 1]))


def is_markdown(text, strong, weak, code):
    '''looksLikeMarkdown: a strong sign, or two weak ones and none of the code hints.'''
    if not text.strip():
        return False
    if any(r.search(text) for r in strong):
        return True
    shebang, ends, keys = code
    looks_like_code = bool(shebang.search(text) or ends.search(text) or len(keys.findall(text)) >= 2)
    return sum(bool(r.search(text)) for r in weak) >= 2 and not looks_like_code


ASCII_CLASSES = {'d': '0-9', 'w': 'A-Za-z0-9_'}


def js_ascii(body):
    '''A pattern's text with `\\d` and `\\w` written as the ASCII classes JavaScript reads them as (a pattern with no `u`
    flag, as none of the page's has): Python's reads both as Unicode, so an Arabic-Indic digit starts a numbered item
    and "café:" is a YAML-style key to it, and neither is to the page. Left as they are: `\\s`, which both engines
    read as Unicode (they differ on a few characters, U+FEFF and U+001C to U+001F among them: not a case here), and
    the classes that would need a rewrite of their own, which no pattern holds (the assert).'''
    out, in_class, i = [], False, 0
    while i < len(body):
        char = body[i]
        if char == '\\' and i + 1 < len(body):
            kind = body[i + 1]
            assert kind not in 'DWbB', body
            if kind in ASCII_CLASSES:
                out.append(ASCII_CLASSES[kind] if in_class else f'[{ASCII_CLASSES[kind]}]')
            else:
                out.append(char + kind)
            i += 2
            continue
        if char == '[' and not in_class:
            in_class = True
        elif char == ']' and in_class:
            in_class = False
        out.append(char)
        i += 1
    return ''.join(out)


def as_javascript_reads(patterns):
    '''The page's patterns for the mirror of its decisions (`now`, open_board_mode): the same flags, `\\d` and `\\w` as
    JavaScript reads them. The timing tests above run the patterns as `literals` made them, unchanged.'''
    return [re.compile(js_ascii(body.replace('\\/', '/')), regex.flags) for regex, _, body in patterns]


MIRROR = (as_javascript_reads(STRONG), as_javascript_reads(WEAK), as_javascript_reads(CODE))
NO_MARKDOWN = as_javascript_reads(STARTS)[0]


def is_json(text):
    '''isJSON: JSON.parse takes the whole text, and it is an array or an object.'''
    def refuse(word):
        raise ValueError(f'{word} is no JSON')     # Python's reader takes NaN and Infinity, JSON.parse does not

    try:
        return isinstance(json.loads(text, parse_constant=refuse), (list, dict))
    except ValueError:
        return False


def now(text):
    return not NO_MARKDOWN.search(text) and is_markdown(text, *MIRROR) and not is_json(text)


def before(text):
    return is_markdown(text, *OLD)


# Texts of one kind each, and the mode the page gives them (Markdown or plain), the same before and after. Python's `$`
# is not JavaScript's (it stops at a line feed, not at a carriage return too), so these end their lines with `\n`.
SAMPLES = {
    'prose': ('A paragraph of plain prose.\nThe second line has a comma, and a semicolon; here.\n', False),
    'a table': ('| a | b |\n|---|---|\n| 1 | 2 |\n', True),
    'a table with no outer bars': ('a | b\n--- | ---\n1 | 2\n', True),
    'a table, aligned and indented': ('  | a | b |\n  | :--- | ---: |\n  | 1 | 2 |\n', True),
    'a table, tab-indented': ('\t|---|---|\n', True),
    'a table, separator spaced out': ('|  ---  |  :---:  |  ---  |   \n', True),
    'a list': ('- one\n- two\n- three\n', False),
    'a list under a heading': ('# Title\n\n- one\n- two\n', True),
    'a list, indented, with a numbered one': ('  - a\n  1. b\n', True),
    'a numbered list and a quote': ('1. one\n2. two\n> quoted\n', True),
    'a quote': ('> quoted\n> and more\n', False),
    'a quote and a list': ('> quoted\n\n* one\n+ two\n', True),
    'a heading': ('# Title\n\nSome text.\n', False),
    'an underlined heading and a list': ('Title\n=====\n\n- a\n', True),
    'bold': ('this is **bold** text\n', True),
    'a link': ('see [the docs](https://example.com/x) for more\n', True),
    'a relative link': ('see [the docs](./docs/x.md)\n', True),
    'a link whose address holds []': ('see [the list](/a?ids[]=1)\n', True),
    'a link to an anchor': ('see [the top](#top) for more\n', True),
    'a link to a page on http': ('see [the site](http://example.com/x) for more\n', True),
    'a link to a parent folder': ('see [the parent](../x.md)\n', True),
    'a link to the root': ('see [home](/) here\n', True),
    'a space inside the address, not a link': ('see [x](/a b) here\n', False),
    'a space between the text and the address, not a link': ('see [x] (/a) here\n', False),
    'brackets, not a link': ('a [note] and (parens) and arr[0](x)\n', False),
    'a line break inside the link text, not a link': ('see [a\nb](/x) here\n', False),
    'a tab inside the address, not a link': ('see [x](/a\tb) here\n', False),
    'no link text, not a link': ('see [](/x) here\n', False),
    'a fence': ('```\ncode\n```\n', True),
    'a heading and inline code': ('# Title\n\nrun `make` now\n', True),
    'a shell script': ('#!/bin/sh\n# comment\n- x\n1. y\n', False),
    'python': ('import os\n# comment\n- not a list\nx = 1;\n', False),
    'c': ('#include <stdio.h>\nint main() {\n  return 0;\n}\n', False),
    'javascript': ('function f() {\n  return 1;\n}\n# not\n> x\n', False),
    'yaml with a list': ('# Title\n- a\nname: x\nversion: 1\n', False),
    'yaml': ('name: x\nversion: 1\nitems:\n  - a\n  - b\n', False),
    'a list among blank lines': ('x\n\n\n\n- a\n\n\n# b\n', True),
    'blank lines only': ('\n\n\n\n', False),
    'a marker alone': ('-\nfoo\n#\nbar\n', True),
    'a log': ('2026-12-09 10:00:01 INFO started\n2026-12-09 10:00:02 WARN slow: 4 s\n', False),
}


# What git and diff print, and JSON: plain, though each holds signs enough for Markdown (it was drawn so before: a removed
# line's `-` became a bullet, its indented text a code block, a `# comment` line of the context a heading). And the
# reports that quote such a text, or start nearly like one, which are Markdown as they were.
HUNK = '@@ -1,4 +1,4 @@ def f():\n     x = 1\n-        return **kwargs\n+        return **options    # `kwargs` before\n # a comment\n'
HEADS = 'index a012c18..76bc78b 100644\n--- a/app.py\n+++ b/app.py\n'
COMMIT = 'commit ed9480a1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7'
MACHINE_TEXTS = {
    'git diff': 'diff --git a/app.py b/app.py\n' + HEADS + HUNK,
    'git diff, copied with a blank line above': '\n diff --git a/app.py b/app.py\n' + HEADS + HUNK,
    'a merge': 'diff --cc app.py\n' + HEADS + HUNK,
    'diff -r': 'diff -ru old/app.py new/app.py\n--- old/app.py\n+++ new/app.py\n' + HUNK,
    'git show': COMMIT + '\nAuthor: A <a@b.co>\nDate:   Tue\n\n    **Fix** it\n\ndiff --git a/a b/a\n' + HEADS + HUNK,
    'git log, with branches': COMMIT + ' (HEAD -> main, origin/main)\nAuthor: A <a@b.co>\n\n    **Fix** it\n',
    'git show of a merge, a short hash': 'commit ed9480a\nMerge: 1a2b3c4 5d6e7f8\n\n    **Fix** it\n' + HUNK,
    'git format-patch': 'From ed9480a1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7 Mon Sep 17 00:00:00 2001\n' + HEADS + HUNK,
    'a unified diff': '--- a/app.py\t2026-12-01\n+++ b/app.py\t2026-12-02\n' + HUNK,
    'a context diff': '*** a/app.py\n--- b/app.py\n***************\n*** 1,2 ****\n! **a**\n--- 1,2 ----\n! **b**\n',
    'a plain diff': '12,13c12\n< # a **b**\n< - c\n---\n> - d\n',
    'a plain diff of one line': '7a8\n> - see **b**\n',
    'a JSON answer': '{\n  "role": "assistant",\n  "content": "1. **Read** it\\n2. see [x](/y)"\n}\n',
    'a JSON list': '["see **a**", "c"]'}
REPORTS = {
    'a report that quotes a diff': '# Fix\n\n```diff\ndiff --git a/a b/a\n' + HEADS + HUNK + '```\n\n- done\n',
    'a report about a commit': 'commit ed9480a broke it:\n\n- **the list**\n',
    'a report headed by its commit': 'Commit ed9480a\nBranch: main\n\n- **the list**\n',
    'a report about a diff': 'diff of the **two** files\n',
    'front matter': '---\ntitle: x\n---\n**bold**\n',
    'a note between dashes': '--- note ---\n**bold**\n',
    'a mail': 'From the **board**: ok\n',
    'a list of numbers': '1. a\n> **b**\n',
    'a sentence in quotes, which JSON.parse takes too': '"this is **very** good"\n',
    'JSON with a word after it': '{"a": "see **b**"}\nis what came back\n',
    'what JSON.parse refuses': '{"a": NaN, "b": "see **b**"}\n'}


@pytest.mark.parametrize('name', MACHINE_TEXTS)
def test_a_diff_and_json_are_no_markdown(name):
    assert before(MACHINE_TEXTS[name]) and not now(MACHINE_TEXTS[name])


@pytest.mark.parametrize('name', REPORTS)
def test_a_report_that_quotes_a_diff_or_starts_nearly_like_one_is_markdown_as_before(name):
    assert before(REPORTS[name]) and now(REPORTS[name])


# A named text file is shown by its name (detectTextMode), in any case, whatever its content.
FILE_NAMES = {
    'notes.md': 'markdown-file', 'NOTES.MD': 'markdown-file', 'v1.2.md': 'markdown-file',
    'notes.markdown': 'markdown-file', 'Notes.Markdown': 'markdown-file', 'page.html': 'html', 'PAGE.HTML': 'html', 'page.htm': 'html', 'a.b.htm': 'html',
    'notes.txt': 'plain', 'notes.mdx': 'plain', 'notes.md.txt': 'plain', 'notes.markdownx': 'plain',
    'page.xhtml': 'plain', 'page.htmlx': 'plain', 'page.html.bak': 'plain', 'markdown': 'plain', 'md': 'plain',
    'script.py': 'plain', 'README': 'plain'}


def mode_of_name(name):
    '''detectTextMode's answer for a named text file: the two name patterns in order.'''
    if NAMES[0][0].search(name):
        return 'markdown-file'
    if NAMES[1][0].search(name):
        return 'html'
    return 'plain'


def test_a_named_text_file_is_shown_by_its_name():
    '''`.md` and `.markdown` are Markdown files (a mode of their own, for the line ends: render.js), `.html` and `.htm`
    HTML, any other name plain text: the answers of the two name patterns, pinned here (they are timed above, and a
    rewrite that dropped `.markdown` or `.htm` would otherwise pass), with the statements that use them as the page
    writes them.'''
    assert [body for _, _, body in NAMES] == [r'\.(md|markdown)$', r'\.html?$']
    assert r'const MARKDOWN_NAME = /\.(md|markdown)$/i;' in SCRIPT
    start = SCRIPT.index('function detectTextMode(content, message, open) {')
    assert SCRIPT[start:start + 11] == [
        'function detectTextMode(content, message, open) {', 'if (message && !isPaste(message)) {',
        "if (MARKDOWN_NAME.test(message.filename)) return 'markdown-file';",
        "if (/\\.html?$/i.test(message.filename)) return 'html';", "return 'plain';", '}',
        "if (!open && content.trimEnd().endsWith('>') && isHTML(content)) return holdsMarkdown(content) ? 'markdown' : 'html';",
        "if (looksLikeMarkdown(content)) return 'markdown';",
        "if (open ? content.trim().startsWith('<') : isHTML(content)) return 'html';", "return 'plain';", '}']
    for name, mode in FILE_NAMES.items():
        assert mode_of_name(name) == mode, name


def test_looks_like_markdown_is_a_strong_sign_or_two_weak_ones_and_no_code_hint_in_no_diff_and_no_json():
    '''What a paste that starts with `<` on a board anyone may post to is depends on looksLikeMarkdown alone
    (open_board_mode below mirrors the page's decision by the patterns and this function, so the function is pinned
    by its statements, found by their text): a strong sign, or two weak ones and no code hint (`>= 2`, a lower count
    would make a comment and one heading Markdown, and every one-sign paste with it), in a text that does not start as
    git's or diff's output and is no JSON; and its one caller, detectTextMode, asks it first on an open board, and on the
    others once isHTML has had a paste that starts with `<` and ends with `>`, whose answer holdsMarkdown (below) gives.
    looksLikeCode is pinned the same way: the mirror's `is_markdown` restates it, so a changed hint (two YAML-style keys made one, a shebang or a line end dropped) would otherwise pass.'''
    start = SCRIPT.index('function isJSON(str) {')
    assert SCRIPT[start:start + 17] == [
        'function isJSON(str) {', 'try {', "return typeof JSON.parse(str) === 'object';", '} catch (e) {', 'return false;',
        '}', '}', 'function holdsMarkdown(str) {',
        r"const text = str.replace(/^[ \t]*```[\s\S]*?^[ \t]*```|`[^`\n]*`/gm, '');",
        r'return /\n[ \t]*\n(?:```|#{1,6} |[-*+] |1\. |\||\*\*)/.test(str)'
        r' && !/<(?:!doctype|html|\/(?:pre|style|script))[\s>]/i.test(text);', '}',
        'function looksLikeMarkdown(str) {', 'if (NO_MARKDOWN.test(str)) return false;',
        'const signs = MARKDOWN_STRONG.some((re) => re.test(str))',
        '|| (MARKDOWN_WEAK.filter((re) => re.test(str)).length >= 2 && !looksLikeCode(str));',
        'return signs && !isJSON(str);', '}']
    assert [line for line in SCRIPT if 'looksLikeMarkdown(' in line] == [
        'function looksLikeMarkdown(str) {', "if (looksLikeMarkdown(content)) return 'markdown';"]
    start = SCRIPT.index('function looksLikeCode(str) {')
    assert SCRIPT[start:start + 5] == [
        'function looksLikeCode(str) {', 'return /^#!/.test(str)', '|| /[;{}]\\s*$/m.test(str)',
        '|| (str.match(/^[ \\t]*[\\w.-]+:(\\s|$)/gm) || []).length >= 2;', '}']


def open_board_mode(text):
    '''detectTextMode's answer for a paste on a board anyone may post to, from the statements pinned above: HTML when the
    text starts with `<` (no parse) and does not look like Markdown, else Markdown when it does, else plain.'''
    if now(text):
        return 'markdown'
    return 'html' if text.strip().startswith('<') else 'plain'


# Pastes that start with `<`, and what a board anyone may post to makes of them. looksLikeMarkdown decides, a strong
# sign or two weak ones and no code hint: the hostile HTML has none, so its source shows and nothing parses it until a
# click; a note led by an HTML comment, an autolink or an unknown tag is Markdown, drawn with its raw HTML as text, only
# with such signs (a Markdown note can start with a comment), so a comment and one heading shows its source, with Show
# Rendered; a whole page (a doctype or `<html>` first) is HTML whatever its scripts and examples hold (9 of 1,045 real ones have
# Markdown's signs, 2026-12-25), and a piece of HTML with a strong Markdown sign shows as Markdown. The last two rows ('an Extended Arabic-Indic digit,
# then a quote' and 'accented keys, a list and a heading') are where Python's `\d` and `\w` are Unicode and JavaScript's
# ASCII (MIRROR reads them as JavaScript does): the page's answers, from its own functions run in Node on 2026-12-13.
OPEN_BOARD_MODES = {
    'a comment, then bold': ('<!-- x -->\n**b**\n', 'markdown'),
    'a comment, then a heading and a list': ('<!-- Thanks for the report -->\n## Steps\n\n- one\n- two\n', 'markdown'),
    'a comment, then one heading': ('<!-- note -->\n## Steps\n', 'html'),
    'an autolink, then a link': ('<https://example.com>\n\nsee [the docs](https://example.com/x)\n', 'markdown'),
    'an unknown tag, then a fence': ('<int>\n```\ncode\n```\n', 'markdown'),
    'a README that starts with a tag': ('<h1 align="center">x</h1>\n\n## Install\n\n- one\n- two\n', 'markdown'),
    'a page with a fence in it': ('<!DOCTYPE html>\n<title>t</title><pre>```\nx\n```</pre>\n', 'html'),
    'a page with no doctype and a bold word in a script': ('\n<html lang="en"><script>// **b**\n</script></html>\n', 'html'),
    'a paragraph with a Markdown link': ('<p>see [the docs](https://example.com/x)</p>\n', 'markdown'),
    'the finding: 4,000 formatting tags left open': ('<p>' + ''.join(f'<b class={i}>' for i in range(4000)) + '<p>a', 'html'),
    'a paragraph': ('<p><b>hello</b> world</p>\n', 'html'),
    'a comment alone': ('<!-- x -->\n', 'html'),
    'a page': ('<!doctype html><title>t</title><p>hi</p>', 'html'),
    'a leading blank line': ('\n  <p>hi</p>\n', 'html'),
    'xml': ('<note>\n  <to>T</to>\n</note>\n', 'html'),
    'php': ('<?php\necho "hi";\n?>\n', 'html'),
    'a type parameter': ('<int> is the type parameter here, as in vector<int>.\n', 'html'),
    'bold, then the finding': ('**x**\n\n<p>' + ''.join(f'<b class={i}>' for i in range(4000)) + '<p>a', 'markdown'),
    'plain text': ('hello world\nsecond line\n', 'plain'),
    'a table': ('| a | b |\n|---|---|\n| 1 | 2 |\n', 'markdown'),
    # An Extended Arabic-Indic digit is no `\d` to the page: one weak sign (the quote), so HTML; a Unicode `\d` made
    # two.
    'an Extended Arabic-Indic digit, then a quote': (
        '<!-- x -->\n\N{EXTENDED ARABIC-INDIC DIGIT ONE}. one\n> quoted\n', 'html'),
    # Accented letters are no `\w` to the page, so these are no `[\w.-]+:` keys: no code hint, and a list and a heading
    # make it Markdown; a Unicode `\w` read two keys, a code hint, and HTML.
    'accented keys, a list and a heading': (
        '<!-- x -->\ncaf\N{LATIN SMALL LETTER E WITH ACUTE}: 1\nna\N{LATIN SMALL LETTER I WITH DIAERESIS}ve: 2\n'
        '- a\n# b\n', 'markdown'),
}


@pytest.mark.parametrize('name', OPEN_BOARD_MODES)
def test_a_paste_that_starts_with_a_tag_on_a_board_anyone_may_post_to(name):
    '''On a board anyone may post to a paste that starts with `<` is HTML, shown as its source, unless it looks like
    Markdown (on the other boards one that also ends with `>` and that isHTML takes, every tag of it known, is HTML, or
    Markdown by holdsMarkdown, before this is asked; the same looksLikeMarkdown as for every other paste, run here by the
    patterns the page has, read as JavaScript reads them); any other paste is Markdown when it looks like it, else plain, as on every board. The
    hostile HTML has no Markdown sign, so it is HTML and nothing parses it.'''
    text, mode = OPEN_BOARD_MODES[name]
    assert len(text) <= TEXT_MAX
    assert open_board_mode(text) == mode, name


F = '```'
# Pastes that start and end with a tag, every tag HTML's, and whether Markdown stands in them.
HTML_AROUND = {
    'a report in one element': (f'<details>\n<summary>Report</summary>\n\n- **one**\n- two\n\n{F}sh\nls\n{F}\n\n</details>', True),
    'a README with a picture at its end': ('<h1 align="center">x</h1>\n\n## Install\n\n- one\n\n<p align="center"><img src="a.png"></p>', True),
    'a wrapped list, its blank line holding spaces': ('<div>\n  \n# Plan\n- **a**\n</div>', True),
    'a log in a pre, with a comment line after a blank one': (
        '<h2>Build</h2>\n<div>\n<PRE>\n$ make\n\n# building target\n- compiled a.c\n\n    **2** files\n</PRE>\n</div>', False),
    'a log in a pre, with a list after a blank line': ('<div>\n<pre>\n$ ls\n\n- a.c\n\n**2** files\n</pre>\n</div>', False),
    'a report that only names a pre': ('<details>\n<summary>The <code><pre></code> bug</summary>\n\n## Cause\n\n- `a`\n\n</details>', True),
    'a wrapped list': ('<details>\n<summary>Done</summary>\n\n- one\n- two\n\n</details>', True),
    'a wrapped list with stars': ('<div>\n\n* a\n* b\n\n</div>', True),
    'a wrapped list with plus signs': ('<div>\n\n+ a\n+ b\n\n</div>', True),
    'a wrapped numbered list': ('<div>\n\n1. run it\n2. done\n\n</div>', True),
    'a wrapped heading': ('<h1 align="center">x</h1>\n\n## Install\n\nRun it.\n\n<p align="center">MIT</p>', True),
    'a whole page with a dash after a blank line': ('<!doctype html>\n<p>Menu\n\n- soup\n</p>', False),
    'a whole page after a comment': ('<!-- saved -->\n<!DOCTYPE html>\n<p>Menu\n\n- soup\n</p>', False),
    'a page with no doctype': ('<html><p>Menu\n\n- soup\n</p>', False),
    'a report with a page in its fence': (f'<details>\n<summary>Fix</summary>\n\n{F}html\n<!doctype html>\n<script>\ngo();\n</script>\n{F}\n\n</details>', True),
    'a report that names them in code': ('<details>\n<summary>Fix</summary>\n\n- escape `</script>`\n- start with `<!doctype html>`\n\n</details>', True),
    'a card with a style sheet': ('<style>\nbody { margin: 0; }\n\n* { box-sizing: border-box; }\n</style>\n<div>x</div>', False),
    'a script with a list in it': ('<div>x</div>\n<script>\nlet s = `\n\n- one`;\n</script>', False),
    'a wrapped table': ('<details>\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n</details>', True),
    'wrapped bold': ('<div>\n\n**Status:** ok\n\n</div>', True),
    'an indented page with a bold word': ('<div>\n  <h2>Plan</h2>\n\n    <p>the word **bold** stays</p>\n\n    <ul><li>x</li></ul>\n</div>', False),
    'a page led by a comment': ('<!-- a generator -->\n<!doctype html>\n<html><body>\n<h2>P</h2>\n<p>a **bold** word</p>\n</body></html>', False),
    'lines with no blank one before them': (f'<div>\n# x\n{F}\ny\n{F}\n</div>', False),
    'a colour and a number': ('<div>\n\n#fff\n\n#12\n</div>', False),
}


@pytest.mark.parametrize('name', HTML_AROUND)
def test_html_that_wraps_markdown_is_markdown_and_a_log_in_a_pre_is_html(name):
    '''Where raw HTML is kept, a paste that starts and ends with a tag, all of them HTML's, is HTML whatever signs it holds,
    so a report wrapped in `<details>` showed its fences and headings as source, and its list on one line. One with a
    fence, a heading, a list, a table or bold text after a blank line, and no closed `<pre>`, `<style>` or `<script>`, and
    no whole page, is Markdown (holdsMarkdown, pinned above and run here by its three patterns). None of 1,004 real pieces of
    HTML is by it, and of 51 Markdown files that start and end with a tag the 10 it can tell (2026-12-25).'''
    line, html, code = (next(regex for regex, _, body in EVERY if part in body) for part in ('```|#', '(?:pre|', '```|`['))
    text, markdown = HTML_AROUND[name]
    assert (bool(line.search(text)) and not html.search(code.sub('', text))) is markdown


def test_the_mirror_reads_digits_and_word_characters_as_javascript_does():
    '''`\\d` and `\\w` are ASCII to the page and Unicode to Python's `re`: the mirror's patterns hold the ASCII classes
    (the numbered item and the YAML-style key are the two patterns that write them), the timed ones are as the page
    writes them.'''
    numbered, keys = MIRROR[1][2], MIRROR[2][2]
    assert numbered.search('1. one') and not numbered.search('\N{EXTENDED ARABIC-INDIC DIGIT ONE}. one')
    assert keys.search('cafe: 1') and not keys.search('caf\N{LATIN SMALL LETTER E WITH ACUTE}: 1')
    assert keys.search('my_key: 1')       # `_` is a word character: ASCII_CLASSES without it fails here
    assert WEAK[2][0].search('\N{EXTENDED ARABIC-INDIC DIGIT ONE}. one')
    assert CODE[2][0].search('caf\N{LATIN SMALL LETTER E WITH ACUTE}: 1')
    assert WEAK[2][2] == r'^[ \t]*\d+\.\s+\S'
    assert CODE[2][2] == r'^[ \t]*[\w.-]+:(\s|$)'


def test_the_hostile_html_has_no_markdown_sign_and_the_markdown_around_it_has_one():
    '''The shape that holds Chromium's tab (`<p>`, 4,000 `<b class=N>` left open, `<p>a`) is no Markdown to the
    detection, so on an open board it is HTML and shows as source; the same text after a bold word is Markdown, drawn
    by markdown-it with its raw HTML as text.'''
    hostile = '<p>' + ''.join(f'<b class={i}>' for i in range(4000)) + '<p>a'
    assert not now(hostile)
    assert now('**x**\n\n' + hostile)


@pytest.mark.parametrize('name', SAMPLES)
def test_the_patterns_answer_for_a_text_as_they_did_before(name):
    text, markdown = SAMPLES[name]
    assert before(text) is markdown, name
    assert now(text) is markdown, name


def test_the_patterns_answer_for_the_repos_own_markdown_as_they_did_before():
    '''Real texts: the README, CLAUDE.md and the docs, each answered by every pattern alone and all together.'''
    patterns = list(zip(OLD[0] + OLD[1] + OLD[2], STRONG + WEAK + CODE))
    for name in ('README.md', 'CLAUDE.md', 'docs/limitations.md', 'docs/lessons.md', 'docs/deps.md'):
        with open(f'{ROOT}/{name}', encoding='utf-8') as f:
            text = f.read()
        for was, (is_now, every, body) in patterns:
            if every:
                assert len(was.findall(text)) == len(is_now.findall(text)), (name, body)
            else:
                assert bool(was.search(text)) == bool(is_now.search(text)), (name, body)
        assert before(text) is now(text), name


def test_the_patterns_answer_for_any_short_text_as_they_did_before():
    '''A seeded sample of short texts made of what the patterns look at, each answered by every pattern alone: the
    rewritten ones differ from the old only where a link's text ends in a `[` with another `[` before it on its line
    (not made here: no token holds a `[`), where a table's separator row is split across two lines (the old `\\s`
    joined them; a separator is one line: the separator pattern is not compared on a text where an old match spans a
    line break, so the test holds for any seed), where a line is indented with something but spaces and tabs (a no-break
    space, U+3000 or another Unicode space: not made here either; markdown-it reads such a line as a paragraph, not as
    a list), or where a link's address holds `](` (the next link's start; not made here). With no `[` made, the link
    pattern (STRONG[1]) never matches here: SAMPLES and ADDRESSES_WITH_BRACKETS above pin it.'''
    tokens = [' ', ' ', '\t', '\n', '\n', '|', ':', '-', '---', '*', '**', '#', '>', '`', '```', ']', '(', ')', '1', '.',
              ';', '{', '}', '=', '===', '+', '_', 'a', 'x', 'http://', '/', '|---|', ':---:', '# ', '- ', '1. ', '> ']
    patterns = list(zip(OLD[0] + OLD[1] + OLD[2], STRONG + WEAK + CODE))
    rng = random.Random(20261209)
    for _ in range(3_000):
        text = ''.join(rng.choices(tokens, k=rng.randint(1, 40)))
        for was, (is_now, every, body) in patterns:
            if is_now is STRONG[2][0] and any('\n' in m.group(0) for m in was.finditer(text)):
                continue
            if every:
                assert len(was.findall(text)) == len(is_now.findall(text)), (text, body)
            else:
                assert bool(was.search(text)) == bool(is_now.search(text)), (text, body)


# Addresses with brackets that real links hold: a query's array or object (`filter[name]=x`, `x[]=1&y[z]=2`, `?q=a[b]`),
# an IPv6 host and an index in a path. Each, as the address of a link, is a sign.
ADDRESSES_WITH_BRACKETS = ['https://example.com/a?filter[name]=x', 'https://example.com/search?q=a[b]',
                           'https://example.com/a?x[]=1&y[z]=2', 'http://[::1]:8080/', '/a[0]', '/a?ids[]=1']


@pytest.mark.parametrize('address', ADDRESSES_WITH_BRACKETS)
def test_a_link_to_an_address_with_brackets_is_a_sign(address):
    assert STRONG[1][0].search(f'see [x]({address}) here')


def test_a_links_address_stops_at_the_next_links_start_and_no_address_scan_overlaps_another():
    '''The address takes any character but a space or `)` until the next `](`, the start of the next link's address,
    so the address scans of two links never overlap (`[^)\\s]*` alone read on to the end of the post from each link of
    `[a](/` repeated 13,107 times, 65,535 characters: 1.1 s in Python's re, 164 ms in Chromium, 158 in Firefox and 153
    in WebKit, least of five runs, 2026-12-12). A `[` inside one link's address starts a scan of link text, which runs
    to the next `[`, `]` or line end, so no two text scans overlap either and each character is read at most once by
    each kind of scan, which is still linear. An address that holds `](` ends there, so `[x](/a](/b)` is no sign. A run
    of letters after `[a](/` is the other hostile input: an address pattern with a run inside a run splits it every way
    (the generated inputs above also make it).'''
    link = STRONG[1][0]
    assert not link.search('see [x](/a](/b) here')
    assert link.search('see [x](/a) and [y](/b) here')
    for text in ('[a](/' * 13_107, '[a](/' + 'a' * 60_000, '[a](/' + '[a](/a](' * 8_000):
        assert len(text) <= TEXT_MAX
        assert timed(link, False, text) < BOUND, text[:20]
