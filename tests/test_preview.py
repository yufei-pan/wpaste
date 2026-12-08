'''The preview plugin (one Open button for any post a viewer can show) and the viewers shipped with it. Viewer tests load
the shipped preview into a plugin folder of their own beside test viewers (plugin_dir); the PDF tests use the app's own
host, which loads the shipped folder.'''
import io

import pytest

import app as wpaste
from conftest import messages, new_board, upload
from test_app import assert_theme_script_comes_first

OPEN = [{'plugin': 'preview', 'label': 'Open', 'kind': 'page', 'value': None}]

SERVE_VIEWER = '''
REQUIRES = ['preview']
def preview(post, ctx):
    if post.filename.endswith({suffix!r}):
        return {{'serve': {mime!r}}}
'''

TEMPLATE_VIEWER = '''
REQUIRES = ['preview']
def preview(post, ctx):
    if post.filename.endswith('.xyz'):
        return {answer}
'''


def file_post(client, data, name, prefix=''):
    upload(client, 'file', data, name, prefix=prefix)
    return messages(client, prefix)[0]


@pytest.fixture
def previews(plugin_dir):
    plugin_dir.copy_shipped('preview')
    return plugin_dir


def test_a_post_no_viewer_accepts_has_no_open_and_its_page_404s(previews, client):
    previews.write('view', SERVE_VIEWER.format(suffix='.xyz', mime='text/plain'))
    m = file_post(client, b'data', 'f.bin')
    assert m['buttons'] == []
    assert client.get(f'/p/preview/{m["id"]}').status_code == 404


def test_a_serve_viewer_gives_one_open_and_the_page_sends_the_post_inline(previews, client):
    previews.write('view', SERVE_VIEWER.format(suffix='.xyz', mime='text/plain; charset=utf-8'))
    m = file_post(client, b'some text', 'notes.xyz')
    assert m['buttons'] == OPEN
    for prefix in ('', None):
        if prefix is None:
            slug, _ = new_board(client)
            prefix = f'/b/{slug}'
            m = file_post(client, b'some text', 'notes.xyz', prefix)
            assert m['buttons'] == OPEN
        r = client.get(f'{prefix}/p/preview/{m["id"]}')
        assert r.status_code == 200 and r.data == b'some text'
        assert r.mimetype == 'text/plain' and r.headers['Content-Disposition'].startswith('inline')
        assert r.headers['Content-Security-Policy'] == 'sandbox'
        assert r.headers['X-Content-Type-Options'] == 'nosniff'


def test_two_viewers_accepting_give_one_open_and_the_first_by_name_wins(previews, client):
    previews.write('b-view', SERVE_VIEWER.format(suffix='.xyz', mime='text/csv'))
    previews.write('a-view', SERVE_VIEWER.format(suffix='.xyz', mime='application/json'))
    m = file_post(client, b'{}', 'x.xyz')
    assert m['buttons'] == OPEN
    assert client.get(f'/p/preview/{m["id"]}').mimetype == 'application/json'


def test_a_template_viewer_is_drawn_in_the_frame_under_the_strict_default(previews, client):
    previews.write('view', TEMPLATE_VIEWER.format(answer="{'template': 'v.html', 'word': '<i>hi</i>'}"),
                   **{'templates/v.html': '<p class="viewer">{{ word }} {{ post.id }}</p>'})
    m = file_post(client, b'x' * 12595, 'a<b>.xyz')
    assert m['buttons'] == OPEN
    r = client.get(f'/p/preview/{m["id"]}')
    assert r.status_code == 200 and r.mimetype == 'text/html'
    assert r.headers['Content-Security-Policy'] == wpaste.DEFAULT_PLUGIN_CSP
    page = r.get_data(as_text=True)
    assert 'a&lt;b&gt;.xyz' in page and 'a<b>' not in page
    assert '12.3 KB' in page
    assert f'href="/file/{m["id"]}" download' in page
    assert 'href="/"' in page
    assert f'<p class="viewer">&lt;i&gt;hi&lt;/i&gt; {m["id"]}</p>' in page
    assert '/p/preview/static/frame.css' in page and '/static/css/style.css' in page
    assert_theme_script_comes_first(page)
    assert '<script>' not in page and 'style=' not in page
    assert client.get('/p/preview/static/frame.css').status_code == 200

    slug, _ = new_board(client)
    m = file_post(client, b'x', 'b.xyz', f'/b/{slug}')
    page = client.get(f'/b/{slug}/p/preview/{m["id"]}').get_data(as_text=True)
    assert f'href="/b/{slug}"' in page and f'href="/b/{slug}/file/{m["id"]}" download' in page


def test_a_template_viewer_with_its_own_csp_gets_that_policy(previews, client):
    policy = "default-src 'self'; img-src 'self' blob: data:; form-action 'none'"
    previews.write('view', TEMPLATE_VIEWER.format(answer=f"{{'template': 'v.html', 'csp': {policy!r}}}"),
                   **{'templates/v.html': '<p>own</p>'})
    m = file_post(client, b'x', 'c.xyz')
    r = client.get(f'/p/preview/{m["id"]}')
    assert r.status_code == 200 and r.headers['Content-Security-Policy'] == policy
    assert '<p>own</p>' in r.get_data(as_text=True)


def test_a_viewer_that_raises_or_answers_junk_is_passed_over(previews, client, capsys):
    previews.write('a-raises', "REQUIRES = ['preview']\ndef preview(post, ctx):\n    raise RuntimeError('no')\n")
    for name, answer in (('b-num', "{'serve': 5}"), ('c-both', "{'serve': 'a/b', 'template': 'b'}"),
                         ('d-list', "['serve']"), ('e-csp', "{'serve': 'a/b', 'csp': 5}"), ('f-none', 'None')):
        previews.write(name, TEMPLATE_VIEWER.format(answer=answer))
    previews.write('z-good', SERVE_VIEWER.format(suffix='.xyz', mime='text/plain'))
    m = file_post(client, b'good', 'd.xyz')
    file_post(client, b'good', 'e.xyz')
    assert all(listed['buttons'] == OPEN for listed in messages(client))
    r = client.get(f'/p/preview/{m["id"]}')
    assert r.status_code == 200 and r.data == b'good'
    assert capsys.readouterr().out.count('Traceback') == 1


def test_viewers_need_preview_loaded(previews, client, capsys):
    previews.write('view', SERVE_VIEWER.format(suffix='.xyz', mime='text/plain'))
    previews.disable('preview')
    m = file_post(client, b'x', 'f.xyz')
    assert m['buttons'] == []
    assert 'view (requires preview: off)' in capsys.readouterr().out


def test_a_plugin_that_does_not_require_preview_is_no_viewer(previews, client):
    previews.write('loner', "def preview(post, ctx):\n    return {'serve': 'text/plain'}\n")
    assert file_post(client, b'x', 'g.xyz')['buttons'] == []


def test_open_needs_read_permission(previews, client):
    previews.write('view', SERVE_VIEWER.format(suffix='.xyz', mime='text/plain'))
    slug, _ = new_board(client)
    m = file_post(client, b'x', 'h.xyz', f'/b/{slug}')
    assert client.get(f'/b/{slug}/p/preview/{m["id"]}').status_code == 200
    assert wpaste.app.test_client().get(f'/b/{slug}/p/preview/{m["id"]}').status_code == 401


# --- the shipped pdf viewer, through the app's own host ---------------------------------
PDF = b'%PDF-1.4\n%%EOF\n'


def test_the_shipped_plugins_load():
    assert list(wpaste.plugins.take().plugins) == ['pdf', 'preview']


def test_a_pdf_file_post_has_an_open_button(client):
    assert file_post(client, PDF, 'doc.pdf')['buttons'] == OPEN
    assert file_post(client, PDF, 'no-extension')['buttons'] == OPEN


def test_open_shows_the_pdf_inline_with_no_csp(client):
    slug, _ = new_board(client)
    for prefix in ('', f'/b/{slug}'):
        m = file_post(client, PDF, 'doc.pdf', prefix)
        url = f'{prefix}/p/preview/{m["id"]}'
        r = client.get(url)
        assert r.status_code == 200 and r.data == PDF
        assert r.mimetype == 'application/pdf' and r.headers['Content-Disposition'].startswith('inline')
        assert 'Content-Security-Policy' not in r.headers
        assert r.headers['X-Content-Type-Options'] == 'nosniff'
        r = client.get(url, headers={'Range': 'bytes=0-4'})
        assert r.status_code == 206 and r.data == b'%PDF-'


def test_no_open_for_what_only_looks_like_a_pdf(client):
    client.post('/message', data={'text': (io.BytesIO(b'%PDF-1.4 is how a PDF starts'), 'x.txt')})
    assert messages(client)[0]['type'] == 'text'
    file_post(client, b'hello', 'fake.pdf')
    file_post(client, b'', 'empty.pdf')
    assert [m['buttons'] for m in messages(client)] == [[], [], []]
