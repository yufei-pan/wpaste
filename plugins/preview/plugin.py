'''preview: one "Open" button on every post some viewer can show. Open opens this plugin's page for the post
(/p/preview/<id>, board-prefixed on a named board) in a new tab, which answers with that viewer's answer.

A viewer is a loaded plugin that has REQUIRES = ['preview'] and defines both of:
  can_preview(post, ctx)   True when it shows this post (anything else, a truthy bytes or string too, is no). Asked
                           for every post on every list build, so it must be cheap: decide from the post's fields or
                           a few bytes, never by reading a big file.
  preview(post, ctx)       its answer to Open: anything a page may return (ctx.send_post(type) to have the browser show
                           the post's own bytes, a page of its own), made as the core makes a page's (ctx.answer).
Viewers are asked in name order; the first that says yes opens the post. One that says yes and then fails answers
Open with a 500, logged under its own name: fix it or turn it off.'''
from flask import abort

SWITCH = 'Open for PDFs, books, HTML pages, pictures and text'     # what a board's Settings calls it


def _viewer(ctx):
    '''The ctx of the first viewer, by name, that shows this post; None when none does.'''
    for other in ctx.plugins():
        if ('preview' in other.requires and other.defines('can_preview') and other.defines('preview') and
                other.call('can_preview') is True):
            return other
    return None


def buttons(post, ctx):
    return [{'label': 'Open', 'kind': 'page'}] if _viewer(ctx) else []


def page(post, ctx):
    other = _viewer(ctx)
    if other is None:
        abort(404)
    return other.answer('preview')
