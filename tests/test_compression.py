'''Compression of text answers (compress_answer): the page, the curl view, the list, the pages a plugin makes in
memory and both static folders are gzipped for a request that accepts it, from COMPRESS_MIN bytes, only as a 200;
every answer that may be carries Vary: Accept-Encoding, and its ETag, when it has a strong one, made weak; the board's
auth answers, a post's bytes and a plugin's streams never are.'''
import gzip
import io
import os
import random

import pyotp
import pytest

import app as wpaste
from conftest import messages, new_board, upload

GZ = {'Accept-Encoding': 'gzip'}
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 5000
MP4 = b'\x00\x00\x00\x18ftypmp42' + b'\x00' * 5000


def gzipped(r):
    return r.headers.get('Content-Encoding') == 'gzip'


def vary(r):
    return {v.strip().lower() for v in r.headers.get('Vary', '').split(',') if v.strip()}


def file_bytes(*path):
    with open(os.path.join(ROOT, *path), 'rb') as f:
        return f.read()


def fill(client, prefix='', n=6):
    for i in range(n):
        assert client.post(f'{prefix}/message', data={'message': f'post {i}: ' + 'some text ' * 10}).status_code == 200


def test_the_list_the_page_and_the_curl_view_are_compressed(client):
    # The first request that asks for the plugins loads them, which moves the clock: not between two answers here.
    wpaste.plugins.take()
    slug, _ = new_board(client)
    fill(client)
    fill(client, f'/b/{slug}')
    for url, headers in (('/messages', {}), (f'/b/{slug}/messages', {}), ('/', {}), (f'/b/{slug}', {}),
                         ('/', {'User-Agent': 'curl/8.5.0'})):
        plain = client.get(url, headers=headers)
        r = client.get(url, headers={**headers, **GZ})
        assert plain.status_code == r.status_code == 200, url
        assert not gzipped(plain) and gzipped(r), url
        assert 'accept-encoding' in vary(r) and 'accept-encoding' in vary(plain), url
        assert len(plain.data) >= wpaste.COMPRESS_MIN and gzip.decompress(r.data) == plain.data, url
        assert int(r.headers['Content-Length']) == len(r.data), url


def test_static_and_plugin_static_files_are_compressed(client):
    for url, path in (('/static/js/scripts.js', ('static', 'js', 'scripts.js')),
                      ('/static/css/style.css', ('static', 'css', 'style.css')),
                      ('/static/logo.svg', ('static', 'logo.svg')),
                      ('/p/epub/static/reader.js', ('plugins', 'epub', 'static', 'reader.js'))):
        r = client.get(url, headers=GZ)
        assert r.status_code == 200 and gzipped(r), url
        assert gzip.decompress(r.data) == file_bytes(*path), url
        assert int(r.headers['Content-Length']) == len(r.data), url
        assert 'Accept-Ranges' not in r.headers, url
        assert r.headers['ETag'].startswith('W/"'), url
        assert 'accept-encoding' in vary(r), url
    for url in ('/favicon.ico', '/static/logo.png'):
        r = client.get(url, headers=GZ)
        assert r.status_code == 200 and not gzipped(r), url


STREAMS = '''
import os
import flask
def page(post, ctx):
    which = flask.request.args['which']
    if which == 'html':
        return 'p' * 5000
    if which == 'generated':
        return flask.Response((part for part in ('g' * 3000, 'h' * 3000)), mimetype='text/plain')
    if which == 'file':
        return flask.send_file(os.path.join(os.path.dirname(__file__), 'data.txt'))
'''


def test_a_plugin_page_is_compressed_and_a_stream_is_not(plugin_dir, client):
    plugin_dir.write('s', STREAMS, **{'data.txt': 'd' * 5000})
    plugin_dir.copy_shipped('preview')
    plugin_dir.copy_shipped('text')
    upload(client, 'file', b'a log line\n' * 455, 'big.log')            # 5005 bytes of text: the text viewer's Open
    mid = messages(client)[0]['id']
    r = client.get(f'/p/s/{mid}?which=html', headers=GZ)
    assert r.status_code == 200 and gzipped(r) and gzip.decompress(r.data) == b'p' * 5000
    r = client.get(f'/p/s/{mid}?which=generated', headers=GZ)
    assert r.status_code == 200 and gzipped(r) and gzip.decompress(r.data) == b'g' * 3000 + b'h' * 3000
    r = client.get(f'/p/s/{mid}?which=file', headers=GZ)
    assert r.status_code == 200 and not gzipped(r) and r.data == b'd' * 5000
    assert 'accept-encoding' not in vary(r)
    r = client.get(f'/p/preview/{mid}', headers=GZ)
    assert r.status_code == 200 and r.mimetype == 'text/plain'
    assert not gzipped(r) and r.data == b'a log line\n' * 455 and 'accept-encoding' not in vary(r)


def test_auth_answers_and_post_bytes_are_never_compressed(client):
    r = client.get(f"/b/{'d' * 64}/access?display={'d' * 64}", headers=GZ)
    assert r.status_code == 200 and len(r.data) >= wpaste.COMPRESS_MIN and not gzipped(r)
    # Setup and login answer with the display name, JSON-escaped to 6 bytes a character when it is CJK: over the floor
    # (a 64-character ASCII one gives replies under it), so only the route list keeps them plain.
    slug = 'b-gzsetup01'
    secret = pyotp.random_base32()
    r = client.post(f'/b/{slug}/setup', data={'secret': secret, 'code': pyotp.TOTP(secret).now(),
                                              'display': slug + '\u4e2d' * 53}, headers=GZ)
    assert r.status_code == 200 and len(r.data) >= wpaste.COMPRESS_MIN and not gzipped(r)
    r = client.post(f'/b/{slug}/login', data={'code': pyotp.TOTP(secret).now()}, headers=GZ)
    assert r.status_code == 200 and len(r.data) >= wpaste.COMPRESS_MIN and not gzipped(r)
    # /last-update answers a few bytes, under the floor whatever is done: pinned by its name.
    assert not gzipped(client.get('/last-update', headers=GZ))
    assert 'get_last_update' in wpaste.app.view_functions
    assert not {'get_last_update', 'board_access', 'board_setup', 'board_login'} & (
        wpaste.COMPRESSED_ROUTES | wpaste.COMPRESSED_STATIC)
    client.post('/message', data={'text': (io.BytesIO(b'text post ' * 500), 'notes.txt')})
    upload(client, 'file', b'a downloaded text ' * 300, 'notes.log')
    upload(client, 'image', PNG, 'p.png')
    upload(client, 'video', MP4, 'v.mp4')
    listed = messages(client)
    assert sorted(m['type'] for m in listed) == ['file', 'image', 'text', 'video']
    for m in listed:
        url = f"/{m['type']}/{m['id']}"
        r = client.get(url, headers=GZ)
        assert r.status_code == 200 and len(r.data) > 4096 and not gzipped(r), url
        assert 'accept-encoding' not in vary(r), url


BIG_404 = '''
import flask
def page(post, ctx):
    return flask.Response('x' * 400, status=404, mimetype='text/plain')
'''


def test_only_a_200_is_compressed(plugin_dir, client):
    """A 206 of 1000 bytes and a 404 of 400 are over COMPRESS_MIN (256), so only the status check keeps them plain;
    a 304 has no body either, and the status check keeps it plain as well (its headers are those a 200 would have)."""
    plugin_dir.write('n', BIG_404)
    client.post('/message', data={'message': 'hello'})
    mid = messages(client)[0]['id']
    r = client.get(f'/p/n/{mid}', headers=GZ)
    assert r.status_code == 404 and len(r.data) == 400 and not gzipped(r) and 'accept-encoding' in vary(r)
    first = client.get('/static/css/style.css', headers=GZ)
    r = client.get('/static/css/style.css', headers={**GZ, 'If-None-Match': first.headers['ETag']})
    assert r.status_code == 304 and not gzipped(r)
    r = client.get('/static/css/style.css', headers={**GZ, 'Range': 'bytes=0-999'})
    assert r.status_code == 206 and not gzipped(r) and r.data == file_bytes('static', 'css', 'style.css')[:1000]
    assert 'Content-Range' in r.headers


FLOOR = '''
import flask
def page(post, ctx):
    return flask.Response('x' * int(flask.request.args['n']), mimetype='text/plain')
'''


def test_the_floor(plugin_dir, client):
    plugin_dir.write('f', FLOOR)
    client.post('/message', data={'message': 'hello'})
    mid = messages(client)[0]['id']
    r = client.get(f'/p/f/{mid}?n=255', headers=GZ)
    assert r.status_code == 200 and not gzipped(r) and r.data == b'x' * 255
    r = client.get(f'/p/f/{mid}?n=256', headers=GZ)
    assert r.status_code == 200 and gzipped(r) and gzip.decompress(r.data) == b'x' * 256


@pytest.mark.parametrize('header, compressed', [
    ('gzip', True), ('GZIP', True), ('*', True), ('*;q=0.5', True), ('deflate, gzip;q=0.001', True),
    ('gzip, deflate, br, zstd', True),
    ('gzip;q=0', False), ('*, gzip;q=0', False), ('gzip;q=0, *', False), ('identity', False), ('', False),
    ('br, zstd', False), ('x-gzip', False), ('*;q=0', False), ('gzip;q=abc', False), ('gzip;q=1.5', False),
    (None, False),
])
def test_accept_encoding_forms(client, header, compressed):
    '''What Werkzeug reads as the quality of gzip (RFC 9110 12.5.3), pinned: a change in its reading fails here.'''
    headers = {} if header is None else {'Accept-Encoding': header}
    r = client.get('/static/css/style.css', headers=headers)
    assert r.status_code == 200 and gzipped(r) is compressed
    assert (gzip.decompress(r.data) if compressed else r.data) == file_bytes('static', 'css', 'style.css')


def test_head_has_the_get_headers(client):
    fill(client)
    for url in ('/static/css/style.css', '/messages'):
        get, head = client.get(url, headers=GZ), client.head(url, headers=GZ)
        assert get.status_code == head.status_code == 200, url
        for name in ('Content-Encoding', 'Content-Length', 'Vary', 'ETag'):
            assert get.headers.get(name) == head.headers.get(name), (url, name)
        assert gzipped(head) and head.data == b'', url


def test_revalidation_and_ranges(client):
    css = file_bytes('static', 'css', 'style.css')
    url = '/static/css/style.css'
    r = client.get(url, headers=GZ)
    tag = r.headers['ETag']
    assert gzipped(r) and tag.startswith('W/"')
    r = client.get(url, headers={**GZ, 'If-None-Match': tag})
    assert r.status_code == 304 and 'accept-encoding' in vary(r) and r.data == b''
    r = client.get(url, headers={**GZ, 'Range': 'bytes=0-99'})
    assert r.status_code == 206 and not gzipped(r) and r.data == css[:100]
    # Werkzeug drops a tag's weakness in If-Range (parse_if_range_header), so the weak tag matches and the range is
    # sent, as plain bytes like any range; a client may not send a weak tag there (RFC 9110 13.1.5).
    r = client.get(url, headers={**GZ, 'Range': 'bytes=0-99', 'If-Range': tag})
    assert r.status_code == 206 and not gzipped(r) and r.data == css[:100]
    r = client.get(url, headers={**GZ, 'Range': 'bytes=0-99', 'If-Range': '"another"'})
    assert r.status_code == 200 and gzipped(r) and gzip.decompress(r.data) == css
    r = client.get(url)
    assert r.status_code == 200 and not gzipped(r) and r.data == css
    assert r.headers['ETag'] == tag and 'accept-encoding' in vary(r)


NOISE = random.Random(7).randbytes(1000)       # gzip leaves it about 1,000 bytes: over COMPRESS_MIN once encoded
ENCODED = '''
import gzip
import random
import flask
NOISE = random.Random(7).randbytes(1000)
def page(post, ctx):
    if flask.request.args.get('vary'):
        return flask.Response('v' * 1000, mimetype='text/plain', headers={'Vary': 'Cookie'})
    if flask.request.args.get('tag'):
        return flask.Response('e' * 400, mimetype='text/plain', headers={'ETag': '"strong-tag"'})
    return flask.Response(gzip.compress(NOISE), mimetype='text/plain', headers={'Content-Encoding': 'gzip'})
'''


def test_an_answer_already_encoded_is_left_alone(plugin_dir, client):
    '''Its body is over COMPRESS_MIN as sent, so only the Content-Encoding check keeps it from being gzipped again.'''
    plugin_dir.write('e', ENCODED)
    client.post('/message', data={'message': 'hello'})
    mid = messages(client)[0]['id']
    r = client.get(f'/p/e/{mid}', headers=GZ)
    assert r.status_code == 200 and len(r.data) >= wpaste.COMPRESS_MIN
    assert r.headers['Content-Encoding'] == 'gzip' and gzip.decompress(r.data) == NOISE


def test_a_strong_etag_of_a_plugin_answer_is_made_weak(plugin_dir, client):
    '''A weak tag may name representations that differ only in encoding (RFC 9110 8.8.1); the page's own static files
    have strong ones from send_file, and an answer a plugin makes may carry its own.'''
    plugin_dir.write('e', ENCODED)
    client.post('/message', data={'message': 'hello'})
    mid = messages(client)[0]['id']
    for headers in (GZ, {}):
        r = client.get(f'/p/e/{mid}?tag=1', headers=headers)
        assert r.status_code == 200 and r.headers['ETag'] == 'W/"strong-tag"' and 'accept-encoding' in vary(r)
        assert gzipped(r) is bool(headers)


def test_vary_keeps_what_the_answer_had(plugin_dir, client):
    plugin_dir.write('e', ENCODED)
    client.post('/message', data={'message': 'hello'})
    mid = messages(client)[0]['id']
    r = client.get(f'/p/e/{mid}?vary=1', headers=GZ)
    assert r.status_code == 200 and gzipped(r) and vary(r) >= {'cookie', 'accept-encoding'}


def test_compression_names_only_real_routes():
    assert wpaste.COMPRESSED_ROUTES | wpaste.COMPRESSED_STATIC <= set(wpaste.app.view_functions)
