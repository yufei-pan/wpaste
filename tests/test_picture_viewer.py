'''The picture viewer: Open for an image post, for a picture kept as a file (one over PICTURE_MAX, or sent as a file) and,
where not anyone may post, for a file named .svg, shown on its own in a new tab. The tests load copies of the shipped viewers into a plugin folder of their own (plugin_dir); one test loads the
checkout's own folder.'''
import pytest

import app as wpaste
from conftest import messages, new_board, upload

OPEN = [{'plugin': 'preview', 'label': 'Open', 'kind': 'page', 'value': None}]
PNG = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00'
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="9" height="9"><script>alert(1)</script></svg>'
# An SVG whose letters are GBK, as its declaration says: no UTF-8.
GBK_SVG = ('<?xml version="1.0" encoding="GBK"?><svg xmlns="http://www.w3.org/2000/svg" width="90" height="20">'
           '<text y="15">中文</text><script>alert(1)</script></svg>').encode('gbk')


@pytest.fixture
def shipped(plugin_dir):
    for name in ('preview', 'pdf', 'epub', 'picture', 'text'):
        plugin_dir.copy_shipped(name)
    assert set(wpaste.plugins.take().plugins) == {'epub', 'pdf', 'picture', 'preview', 'text'}
    return plugin_dir


@pytest.mark.parametrize('field, data, name, kind, mime', [
    ('image', PNG, 'shot.png', 'image', 'image/png'),
    ('image', PNG, 'misnamed.gif', 'image', 'image/png'),
    ('image', SVG, 'drawing.svg', 'file', 'image/svg+xml'),       # as the page sends one: the server keeps it as a file
    ('file', SVG, 'DRAWING.SVG', 'file', 'image/svg+xml'),
])
def test_open_shows_a_picture_as_itself_and_runs_nothing(shipped, client, field, data, name, kind, mime):
    """Its own bytes, inline, under its own type and the sandbox of every upload, on a named board too. An SVG is text to
    the text viewer, which would show its source: the picture viewer is asked first. Not on the public board, where
    anyone may post: there it takes no SVG (below)."""
    slug, _ = new_board(client)
    for prefix in ('', f'/b/{slug}'):
        assert upload(client, field, data, name, prefix).status_code == 200
        [m] = messages(client, prefix)
        assert m['type'] == kind and m['buttons'] == OPEN
        r = client.get(f'{prefix}/p/preview/{m["id"]}')
        shown = 'text/plain' if kind == 'file' and not prefix else mime
        assert r.status_code == 200 and r.data == data and r.mimetype == shown
        assert r.headers['Content-Disposition'].startswith('inline')
        assert r.headers['Content-Security-Policy'] == wpaste.POST_CSP
        assert r.headers['X-Content-Type-Options'] == 'nosniff'
    assert wpaste.app.test_client().get(f'/b/{slug}/p/preview/{m["id"]}').status_code == 401


@pytest.mark.parametrize('perm, drawn', [('private', True), ('read', True), ('append', False), ('public', False),
                                          (None, False)])
def test_no_viewer_draws_an_svg_where_anyone_may_post(shipped, client, perm, drawn):
    """A browser opens an SVG as a page, and how long drawing it takes is up to its maker. So where anyone may post (an
    append or a public board, and the public board, None here) the picture viewer takes no SVG, and Open shows its
    source; a binary file gets no Open there. An SVG in another encoding is a text too: its source goes out with no
    charset, for the browser to read. A private or a read board draws it, until it is opened to strangers. A picture the
    server knows shows as a picture on every board."""
    prefix = f'/b/{new_board(client, perm)[0]}' if perm else ''
    upload(client, 'file', b'\x1f\x8b\x08\x00packed', 'packed.svg', prefix)
    upload(client, 'file', GBK_SVG, 'gbk.svg', prefix)
    upload(client, 'file', SVG, 'drawing.svg', prefix)
    upload(client, 'image', PNG, 'shot.png', prefix)
    shot, drawing, gbk, packed = messages(client, prefix)
    assert shot['buttons'] == drawing['buttons'] == gbk['buttons'] == OPEN
    assert packed['buttons'] == ([OPEN[0]] if drawn else [])
    r = client.get(f'{prefix}/p/preview/{gbk["id"]}')
    assert r.data == GBK_SVG and r.headers['Content-Security-Policy'] == wpaste.POST_CSP
    assert (r.mimetype == 'image/svg+xml') if drawn else (r.headers['Content-Type'] == 'text/plain')
    assert client.get(f'{prefix}/p/preview/{shot["id"]}').mimetype == 'image/png'
    r = client.get(f'{prefix}/p/preview/{drawing["id"]}')
    assert r.data == SVG and r.mimetype == ('image/svg+xml' if drawn else 'text/plain')
    if drawn:
        assert client.post(f'{prefix}/settings', data={'perm': 'append'}).status_code == 200
        assert client.get(f'{prefix}/p/preview/{drawing["id"]}').mimetype == 'text/plain'
        assert messages(client, prefix)[3]['buttons'] == []                       # packed.svg


def test_an_svg_opened_as_its_source_before_shows_as_a_picture_now(shipped, client):
    """The same bytes at the same address go out under another type once another viewer shows them. The type is part of
    the ETag, so a browser that has them under the old one gets them anew (it had a 304, and showed the source again),
    though the file's own time, which it sends too, is the same; under the same type it still gets its 304, and ranges
    still work."""
    shipped.disable('picture')
    prefix = f'/b/{new_board(client)[0]}'          # a private board: where anyone may post, it stays its source
    upload(client, 'file', SVG, 'drawing.svg', prefix)
    url = f'{prefix}/p/preview/{messages(client, prefix)[0]["id"]}'
    source = client.get(url)
    had = {'If-None-Match': source.headers['ETag'], 'If-Modified-Since': source.headers['Last-Modified']}
    assert source.mimetype == 'text/plain' and client.get(url, headers=had).status_code == 304
    shipped.enable('picture')
    picture = client.get(url, headers=had)
    assert picture.status_code == 200 and picture.mimetype == 'image/svg+xml' and picture.data == SVG
    assert picture.headers['Last-Modified'] == source.headers['Last-Modified']
    had['If-None-Match'] = picture.headers['ETag']
    assert client.get(url, headers=had).status_code == 304
    part = client.get(url, headers={'Range': 'bytes=0-3', 'If-Range': picture.headers['ETag']})
    assert part.status_code == 206 and part.data == SVG[:4]


@pytest.mark.parametrize('perm', ['private', None])
def test_a_picture_over_the_bound_is_a_file_that_open_shows(shipped, client, monkeypatch, perm):
    """Every visitor's browser fetches a picture by itself, so one with a byte more than PICTURE_MAX is stored as a file,
    whole and under its name, on every board (None: the public one), and the answer says so. Open shows it as a picture,
    under its own type; so does Open of a small one that was sent as a file. The bound is on what is a picture: an image that
    is none is a file as ever, and gets no Open."""
    monkeypatch.setattr(wpaste, 'PICTURE_MAX', len(PNG) + 10)
    prefix = f'/b/{new_board(client, perm)[0]}' if perm else ''
    for field, extra, name, kind, buttons in (('image', 10, 'at-it.png', 'image', OPEN), ('image', 11, 'over.png', 'file', OPEN),
                                              ('file', 10, 'small.png', 'file', OPEN), ('image', None, 'no.png', 'file', [])):
        data = b'\0' * 99 if extra is None else PNG + bytes(extra)
        [made] = upload(client, field, data, name, prefix).get_json()['posts']
        m = messages(client, prefix)[0]
        assert (m['id'], m['type'], m['filename']) == (made['id'], kind, name) and made['type'] == kind
        assert m['buttons'] == buttons and m['content'] == f'{prefix}/{kind}/{m["id"]}' and client.get(m['content']).data == data
        r = client.get(f'{prefix}/p/preview/{m["id"]}')
        assert r.status_code == (200 if buttons else 404)
        if buttons:
            assert r.data == data and r.mimetype == 'image/png' and r.headers['Content-Disposition'].startswith('inline')
            assert r.headers['Content-Security-Policy'] == wpaste.POST_CSP


@pytest.mark.parametrize('start', ['BMC', 'GIFT', 'AC1000', '8BPS'])
def test_a_text_that_starts_as_a_pictures_name_does_is_shown_as_text(shipped, client, start):
    """filetype knows a BMP, a GIF, a DWG or a PSD by two to four letters that a text can start with; a picture's first
    512 bytes hold a NUL, and a text's hold none."""
    prefix = f'/b/{new_board(client)[0]}'
    data = f'{start} event log\n2026-12-26 ok\n'.encode()
    upload(client, 'file', data, 'bmc.log', prefix)
    m = messages(client, prefix)[0]
    r = client.get(f'{prefix}/p/preview/{m["id"]}')
    assert m['buttons'] == OPEN and r.mimetype == 'text/plain' and r.data == data


def test_a_large_webp_holds_no_nul_at_its_start_and_is_shown(shipped, client):
    """A lossy WebP of 16 MB or more: all four bytes of its length can be other than 0, and its picture follows at once."""
    prefix = f'/b/{new_board(client)[0]}'
    data = b'RIFF\xea\rG\x01WEBPVP8 \xde\rG\x01\x10\xde\x41\x9d\x01*' + b'\xab' * 600
    upload(client, 'file', data, 'large.webp', prefix)
    m = messages(client, prefix)[0]
    assert m['buttons'] == OPEN and client.get(f'{prefix}/p/preview/{m["id"]}').mimetype == 'image/webp'


def test_what_is_no_picture_is_left_to_the_other_viewers(shipped, client):
    """A text or a video is no picture whatever its name. On a private board, where the picture viewer takes a file named
    .svg at all."""
    prefix = f'/b/{new_board(client)[0]}'
    upload(client, 'text', SVG, 'as-text.svg', prefix)
    upload(client, 'video', b'\0\0\0\x18ftypisom' + bytes(12), 'clip.svg', prefix)       # an MP4's first box
    assert [(m['type'], m['buttons']) for m in messages(client, prefix)] == [('video', []), ('text', [])]
    upload(client, 'file', b'%PDF-1.4\n', 'really-a-pdf.svg', prefix)
    m = messages(client, prefix)[0]
    assert m['buttons'] == OPEN and client.get(f'{prefix}/p/preview/{m["id"]}').mimetype == 'application/pdf'
    upload(client, 'file', b'notes\n', 'svg', prefix)
    m = messages(client, prefix)[0]
    assert m['buttons'] == OPEN and client.get(f'{prefix}/p/preview/{m["id"]}').mimetype == 'text/plain'


def test_the_app_loads_it_from_its_own_folder(client):
    upload(client, 'image', PNG, 'shot.png')
    assert 'picture' in wpaste.plugins.take().plugins and messages(client)[0]['buttons'] == OPEN
