'''preview: one "Open" button on every post some viewer can show. Open opens this plugin's page for the post
(/p/preview/<id>, board-prefixed on a named board) in a new tab.

A viewer is a loaded plugin that has REQUIRES = ['preview'] and defines preview(post, ctx), returning None (not mine)
or one of:
  {'serve': '<media type>'}        the post's own bytes, sent inline as that type (the core's own sending, so never
                                   as JavaScript); the browser shows them itself.
  {'template': '<name>', 'csp': '<policy>' (optional), **vars}
                                   the viewer's template, drawn inside this plugin's frame page (the file's name and
                                   size, Download, a link back to the board) with `post` and the extra keys, under the
                                   viewer's policy when it gives one, else the core's strict default.
Viewers are asked in name order; the first well-formed answer wins. Their preview() runs for every post on every list
build, so it must be cheap: decide from the post's fields or a few bytes, never by reading a big file.'''
import markupsafe
from flask import abort, url_for

REQUIRES = []


def _viewer(post, ctx):
    '''(the viewer's ctx, its answer) of the first viewer, by name, that accepts the post; (None, None) when none.'''
    for other in ctx.plugins():
        if 'preview' not in other.requires or not other.defines('preview'):
            continue
        answer = other.call('preview')
        if _well_formed(answer):
            return other, answer
    return None, None


def _well_formed(answer):
    '''A dict holding exactly one of a str 'serve' or a str 'template', and a str 'csp' when it has one. Anything else
    is passed over as "not mine".'''
    if not isinstance(answer, dict) or (('serve' in answer) == ('template' in answer)):
        return False
    kind = 'serve' if 'serve' in answer else 'template'
    return isinstance(answer[kind], str) and isinstance(answer.get('csp', ''), str)


def human_size(size):
    '''1024-based, one decimal: 512 B, 12.3 KB, 4.0 MB.'''
    if size < 1024:
        return f'{size} B'
    for unit in ('KB', 'MB', 'GB', 'TB'):
        size /= 1024
        if size < 1024 or unit == 'TB':
            return f'{size:.1f} {unit}'


def buttons(post, ctx):
    other, _ = _viewer(post, ctx)
    return [{'label': 'Open', 'kind': 'page'}] if other else []


def page(post, ctx):
    other, answer = _viewer(post, ctx)
    if other is None:
        abort(404)
    if 'serve' in answer:
        # Inline, as from /file/<id>: a PDF goes out with no CSP (browsers refuse to show a sandboxed PDF), anything
        # else with the core's sandbox.
        return ctx.send_post(answer['serve'])
    extra = {key: value for key, value in answer.items() if key not in ('template', 'csp')}
    body = markupsafe.Markup(other.render(answer['template'], **{**extra, 'post': post}))
    html = ctx.render('frame.html', post=post, size=human_size(post.size), download=post.url,
                      back=f'/b/{post.board}' if post.board else '/',
                      theme_js=url_for('static', filename='js/theme.js'),
                      board_css=url_for('static', filename='css/style.css'),
                      css=ctx.static_url('frame.css'), body=body)
    # With no policy of its own, the core adds its strict default to this HTML answer.
    return html, 200, ({'Content-Security-Policy': answer['csp']} if 'csp' in answer else {})
