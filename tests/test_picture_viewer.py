'''The picture viewer: Open for an image post and for a file named .svg, shown on its own in a new tab. The tests load copies
of the shipped viewers into a plugin folder of their own (plugin_dir); one test loads the checkout's own folder.'''
import pytest

import app as wpaste
from conftest import messages, new_board, upload

OPEN = [{'plugin': 'preview', 'label': 'Open', 'kind': 'page', 'value': None}]
PNG = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00'
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="9" height="9"><script>alert(1)</script></svg>'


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
    the text viewer, which would show its source: the picture viewer is asked first."""
    slug, _ = new_board(client)
    for prefix in ('', f'/b/{slug}'):
        assert upload(client, field, data, name, prefix).status_code == 200
        [m] = messages(client, prefix)
        assert m['type'] == kind and m['buttons'] == OPEN
        r = client.get(f'{prefix}/p/preview/{m["id"]}')
        assert r.status_code == 200 and r.data == data and r.mimetype == mime
        assert r.headers['Content-Disposition'].startswith('inline')
        assert r.headers['Content-Security-Policy'] == 'sandbox'
        assert r.headers['X-Content-Type-Options'] == 'nosniff'
    assert wpaste.app.test_client().get(f'/b/{slug}/p/preview/{m["id"]}').status_code == 401


def test_an_svg_opened_as_its_source_before_shows_as_a_picture_now(shipped, client):
    """The same bytes at the same address go out under another type once another viewer shows them. The type is part of
    the ETag, so a browser that has them under the old one gets them anew (it had a 304, and showed the source again),
    though the file's own time, which it sends too, is the same; under the same type it still gets its 304, and ranges
    still work."""
    shipped.disable('picture')
    upload(client, 'file', SVG, 'drawing.svg')
    url = f'/p/preview/{messages(client)[0]["id"]}'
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


def test_what_is_no_picture_is_left_to_the_other_viewers(shipped, client):
    """A picture sent as a file shows as a file card, and a text or a video is no picture whatever its name."""
    upload(client, 'file', PNG, 'as-a-file.png')
    upload(client, 'text', SVG, 'as-text.svg')
    upload(client, 'video', b'\0', 'clip.svg')
    assert [m['buttons'] for m in messages(client)] == [[], [], []]
    upload(client, 'file', b'%PDF-1.4\n', 'really-a-pdf.svg')
    m = messages(client)[0]
    assert m['buttons'] == OPEN and client.get(f'/p/preview/{m["id"]}').mimetype == 'application/pdf'
    upload(client, 'file', b'notes\n', 'svg')
    m = messages(client)[0]
    assert m['buttons'] == OPEN and client.get(f'/p/preview/{m["id"]}').mimetype == 'text/plain'


def test_the_app_loads_it_from_its_own_folder(client):
    upload(client, 'image', PNG, 'shot.png')
    assert 'picture' in wpaste.plugins.take().plugins and messages(client)[0]['buttons'] == OPEN
