'''The page's text detection (scripts.js: isHTML, MARKDOWN_STRONG, MARKDOWN_WEAK, looksLikeCode, looksLikeMarkdown,
detectTextMode) runs on every paste's text, on every page load and every poll that brings it, in every visitor's tab,
and anyone may post to a public board. A pattern that backtracks on a long run of blank lines or spaces held the tab
for seconds (a 3 KB paste of blank lines: 4 s, measured in Chromium and WebKit; 64,000 spaces: 1.5 s). No test here
runs the page: the patterns are taken out of scripts.js and timed in Python's `re`, which backtracks as the browsers'
engines do, and the answers of the rewritten patterns are compared with the ones they replaced.'''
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
CODE = literals('function looksLikeCode', 'function looksLikeMarkdown')
NAMES = literals('function detectTextMode', 'async function fetchMessages')       # the file name's two tests
EVERY = literals('function isHTML', 'async function fetchMessages')


def test_every_pattern_of_the_detection_is_found():
    '''The timing below is only as good as the list of patterns: four strong signs, six weak, the three code hints and
    the two name tests, and the whole of the detection's code holds no other literal.'''
    assert (len(STRONG), len(WEAK), len(CODE), len(NAMES)) == (4, 6, 3, 2)
    assert len(EVERY) == 15, [body for _, _, body in EVERY]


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
          'x\n===', ';', '{', '}', 'a:', ' a:', '.md', '.markdown', '.htm', '.html', 'x']
# The kinds of run are derived from the patterns' own text (a hand list of them missed one in every round: a run of
# digits, then of letters), by three rules. 1: every character the patterns write, an escape read as what it stands for
# (`\n` is a line feed, `\[` a bracket) and a class (`\s`, `\d`) written by none. 2: one of each kind a class can match
# that no pattern writes: a letter, a digit, an underscore (a word character), and every blank character (`\s` also
# holds a form feed and a vertical tab). 3: each pair of the blank characters a pattern tells apart (a space, a tab, a
# line feed, a carriage return), both ways round: a pattern with two optional runs side by side splits a run of one kind
# every way, and a pair is two kinds in one run, so a run can end where a class ends and another starts. A form feed
# and a vertical tab are in the same classes as a carriage return (only `\s` holds any of them), so a pair with one
# adds an input and no case.
ESCAPES = {'n': '\n', 't': '\t', 'r': '\r'}
CLASSES = 'sSdDwWbB'


def written(bodies):
    '''Every character the patterns' text writes (rule 1).'''
    return {ESCAPES.get(escaped, escaped) if escaped else plain
            for body in bodies for escaped, plain in re.findall(r'\\(.)|(.)', body, re.S)
            if not escaped or escaped not in CLASSES}


BLANKS = ' \t\n\r'
KINDS = sorted(written(body for _, _, body in EVERY) | set('a1_') | set(BLANKS + '\f\v'))
PAIRS = [a + b for a in BLANKS for b in BLANKS if a != b]
RUNS = {repr(run): run for run in KINDS + PAIRS}
GENERATED = {}
for token in TOKENS:
    for name, run in RUNS.items():
        GENERATED[f'{token!r}, then {name} to the bound, then x'] = (
            token + run * ((TEXT_MAX - len(token) - 1) // len(run)) + 'x')
    GENERATED[f'{token!r} repeated to the bound'] = token * (TEXT_MAX // len(token))
# The slowest any pattern took on any input above, those listed and those in GENERATED (3,204 inputs, 13 s of the
# suite; Python 3.13, in Docker on the host this was written on, best of three, 2026-12-12; three runs): 1.9 to 2.1 ms.
# The patterns they replaced took, on 20,000 blank lines, 0.33 s (`^\s*>\s+\S`) to more than STOP (two others), and on the
# first 14 inputs above some old pattern reached STOP on 9 (the unclosed `[a`, 32,000 times: one took 1.8 s). 100 ms is
# 50 times the slowest, for a machine that runs many tests at once, and under a third of the shortest old time.
BOUND = 0.1
# A pattern that is not done by then is stopped (an old one would run for minutes or more) and fails the test.
STOP = 2.0


class Slow(Exception):
    pass


def stop(*_):
    raise Slow


def timed(regex, every, text):
    '''Seconds one pattern takes on `text`, as the page runs it (all matches for the one it counts, else the first);
    STOP when it is not done by then.'''
    signal.signal(signal.SIGALRM, stop)
    signal.setitimer(signal.ITIMER_REAL, STOP)
    started = time.perf_counter()
    try:
        regex.findall(text) if every else regex.search(text)
    except Slow:
        return STOP
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
    return time.perf_counter() - started


def test_every_character_the_patterns_write_is_in_a_token():
    '''TOKENS is a hand list: a character that a pattern writes and no token holds is a part of a pattern that no
    generated input starts (the `)` that ends a link, the `+` of a list marker were such). Left out: the characters
    that are syntax and never text (the anchors, a lazy or optional mark, a lookahead's `!`, and the counts and comma of
    `{3,}` and `{1,6}`) and the blank characters, which the run kinds hold (a tab is written only in `[ \\t]`).'''
    syntax = set('^$?!,36') | set(BLANKS)
    assert written(body for _, _, body in EVERY) - syntax - set(''.join(TOKENS)) == set()


def test_the_run_kinds_are_made_from_the_patterns_and_from_every_class_they_hold():
    '''The three rules above: each character the patterns write is a kind, so are a letter, a digit, an underscore and
    each blank character, and so is each pair of the four blanks a pattern tells apart, both ways round.'''
    assert written(body for _, _, body in EVERY) <= set(KINDS)
    assert set(KINDS) >= set('a1_ \t\n\r\f\v')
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


def now(text):
    return is_markdown(text, [r for r, _, _ in STRONG], [r for r, _, _ in WEAK], [r for r, _, _ in CODE])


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
    joined them; a separator is one line), where a line is indented with something but spaces and tabs (a no-break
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
