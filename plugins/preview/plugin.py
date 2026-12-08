'''preview: one "Open" button on every post some viewer can show. Open opens this plugin's page for the post
(/p/preview/<id>, board-prefixed on a named board) in a new tab.

A viewer is a loaded plugin that has REQUIRES = ['preview'] and defines preview(post, ctx), returning None (not mine)
or one of:
  {'serve': '<media type>'}        the post's own bytes, sent inline as that type (type/subtype, parameters allowed;
                                   the core's own sending, so never as JavaScript); the browser shows them itself.
  {'template': '<name>', 'csp': '<policy>' (optional), **vars}
                                   the viewer's template (one it has), drawn inside this plugin's frame page (the
                                   file's name and size, Download, a link back to the board) with `post` and the extra
                                   keys, under the viewer's policy when it gives one (whitespace is folded; an empty
                                   one is none), else the core's strict default.
Viewers are asked in name order; the first well-formed answer wins. Any other answer is malformed: it is passed over as
"not mine" and printed once per viewer until the plugins reload; a 'csp' on a serve answer is malformed too (the
post's bytes go out under the core's own headers, so it would mean nothing). Their preview() runs for every post on
every list build, so it must be cheap: decide from the post's fields or a few bytes, never by reading a big file.'''
import re

import markupsafe
from flask import abort, url_for

# A media type as a Content-Type header carries it: type/subtype of RFC 9110 token characters, then any parameters in
# printable ASCII (a header holds nothing else).
TOKEN = r"[!#$%&'*+.^_`|~0-9A-Za-z-]+"
MEDIA_TYPE = re.compile(rf'{TOKEN}/{TOKEN}([ \t]*;[ -~]*)?')

# Viewers whose malformed answer was printed in this load: once each, not once per post on every list build. A set
# per load, since a reload imports this module afresh; two threads may both print one before either adds it.
_printed = set()


def _viewer(ctx):
    '''(the viewer's ctx, its answer) of the first viewer, by name, that accepts the post; (None, None) when none.'''
    for other in ctx.plugins():
        if 'preview' not in other.requires or not other.defines('preview'):
            continue
        answer = other.call('preview')
        if answer is None:
            continue
        why = _malformed(answer, other)
        if why is None:
            return other, answer
        if other.name not in _printed:
            _printed.add(other.name)
            print(f'preview: viewer {other.name} answered {why}; passed over (printed once until the plugins reload)',
                  flush=True)
    return None, None


def _malformed(answer, viewer):
    '''None for a well-formed answer: a dict (a plain one: a subclass would run the viewer's code here, in preview's
    own calls) holding exactly one of 'serve', a media type (MEDIA_TYPE) with no 'csp', or 'template', the name of a
    template the viewer has, with a str 'csp' when it has one. Else what is wrong, for the log.'''
    if type(answer) is not dict:
        return 'neither None nor a dict'
    if ('serve' in answer) == ('template' in answer):
        return "a dict without exactly one of 'serve' and 'template'"
    if 'serve' in answer:
        if type(answer['serve']) is not str or not MEDIA_TYPE.fullmatch(answer['serve']):
            return "a 'serve' that is no media type"
        if 'csp' in answer:
            return "a 'csp' beside 'serve'"
        return None
    if type(answer['template']) is not str or not viewer.has_template(answer['template']):
        return "a 'template' it doesn't have"
    if type(answer.get('csp', '')) is not str:
        return "a 'csp' that is no str"
    return None


def human_size(size):
    '''1024-based, one decimal: 512 B, 12.3 KB, 4.0 MB. A size that rounds to 1024.0 of a unit is shown in the next.'''
    if size < 1024:
        return f'{size} B'
    for unit in ('KB', 'MB', 'GB', 'TB'):
        size /= 1024
        if round(size, 1) < 1024 or unit == 'TB':
            return f'{size:.1f} {unit}'


def buttons(post, ctx):
    other, _ = _viewer(ctx)
    return [{'label': 'Open', 'kind': 'page'}] if other else []


def page(post, ctx):
    other, answer = _viewer(ctx)
    if other is None:
        abort(404)
    if 'serve' in answer:
        # Inline, as from /file/<id>: a PDF goes out with no CSP (browsers have refused to show a sandboxed PDF),
        # anything else with the core's sandbox.
        return ctx.send_post(answer['serve'])
    extra = {key: value for key, value in answer.items() if key not in ('template', 'csp')}
    body = markupsafe.Markup(other.render(answer['template'], **{**extra, 'post': post}))
    html = ctx.render('frame.html', post=post, size=human_size(post.size), download=post.url,
                      back=f'/b/{post.board}' if post.board else '/',
                      theme_js=url_for('static', filename='js/theme.js'),
                      board_css=url_for('static', filename='css/style.css'),
                      css=ctx.static_url('frame.css'), body=body)
    # A policy holds no line break (a header can't); whitespace folds to single spaces, so one that is only whitespace
    # is none, and the core adds its strict default to this HTML answer.
    csp = ' '.join(answer.get('csp', '').split())
    return html, 200, ({'Content-Security-Policy': csp} if csp else {})
