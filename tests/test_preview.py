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


def test_an_empty_csp_counts_as_none_and_gets_the_strict_default(previews, client):
    previews.write('view', TEMPLATE_VIEWER.format(answer="{'template': 'v.html', 'csp': ''}"),
                   **{'templates/v.html': '<p>empty</p>'})
    m = file_post(client, b'x', 'c.xyz')
    r = client.get(f'/p/preview/{m["id"]}')
    assert r.status_code == 200 and r.headers['Content-Security-Policy'] == wpaste.DEFAULT_PLUGIN_CSP
    assert '<p>empty</p>' in r.get_data(as_text=True)


JUNK_ANSWERS = [
    "{'serve': 5}", "{'serve': 'a/b', 'template': 'b'}", "['serve']", "{'serve': 'a/b', 'csp': 5}",
    "{'serve': 'text/plain', 'csp': \"default-src 'none'\"}",     # a csp means nothing on a serve answer
    "{'serve': 'text/plain', 'csp': ''}", "{'serve': ''}", "{'serve': 'plain'}", "{'serve': 'text/'}",
    "{'serve': 'text/plain\\nX-Evil: 1'}", "{'serve': 'te xt/plain'}", "{'serve': 'text/pl\\u00e4in'}",
    "{'template': 5}", "{'template': 'v.html', 'csp': 5}", "{'template': None}", "{}", 'None',
]


def test_a_viewer_that_raises_or_answers_junk_is_passed_over(previews, client, capsys):
    previews.write('a-raises', "REQUIRES = ['preview']\ndef preview(post, ctx):\n    raise RuntimeError('no')\n")
    for i, answer in enumerate(JUNK_ANSWERS):
        previews.write(f'b-junk-{i:02}', TEMPLATE_VIEWER.format(answer=answer))
    previews.write('z-good', SERVE_VIEWER.format(suffix='.xyz', mime='text/csv'))
    assert len(wpaste.plugins.take().plugins) == len(JUNK_ANSWERS) + 3
    m = file_post(client, b'good', 'd.xyz')
    file_post(client, b'good', 'e.xyz')
    assert all(listed['buttons'] == OPEN for listed in messages(client))
    r = client.get(f'/p/preview/{m["id"]}')
    assert r.status_code == 200 and r.data == b'good' and r.mimetype == 'text/csv'     # z-good answered
    assert capsys.readouterr().out.count('Traceback') == 1


@pytest.mark.parametrize('mime', ['text/plain', 'text/plain; charset=utf-8', 'application/epub+zip',
                                  'application/vnd.ms-excel', 'TEXT/CSV;charset="utf-8"'])
def test_a_serve_answer_takes_any_media_type(previews, client, mime):
    previews.write('view', SERVE_VIEWER.format(suffix='.xyz', mime=mime))
    m = file_post(client, b'x', 'k.xyz')
    assert m['buttons'] == OPEN
    assert client.get(f'/p/preview/{m["id"]}').headers['Content-Type'].startswith(mime.split(';')[0])


def test_viewers_need_preview_loaded(previews, client, capsys):
    previews.write('view', SERVE_VIEWER.format(suffix='.xyz', mime='text/plain'))
    previews.disable('preview')
    m = file_post(client, b'x', 'f.xyz')
    assert m['buttons'] == []
    assert 'view (requires preview: off)' in capsys.readouterr().out


def test_a_plugin_that_does_not_require_preview_is_no_viewer(previews, client):
    previews.write('loner', "def preview(post, ctx):\n    return {'serve': 'text/plain'}\n")
    assert 'loner' in wpaste.plugins.take().plugins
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


@pytest.mark.parametrize('size, shown', [
    (0, '0 B'), (1023, '1023 B'), (1024, '1.0 KB'), (12595, '12.3 KB'), (1048524, '1023.9 KB'),
    (1048525, '1.0 MB'), (1048575, '1.0 MB'), (1048576, '1.0 MB'), (1073689395, '1023.9 MB'), (1073689396, '1.0 GB'),
    (1024 ** 5, '1024.0 TB'),
])
def test_the_frame_shows_a_size_in_its_largest_unit_below_1024(size, shown):
    assert wpaste.plugins.take().plugins['preview'].module.human_size(size) == shown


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
    for data in (b'hello', b'', b'junk %PDF-1.4', b'%PDF', b'%pdf-1.4'):
        file_post(client, data, 'fake.pdf')
    assert [m['buttons'] for m in messages(client)] == [[]] * 6


def test_the_pdf_viewer_reads_five_bytes_of_a_post(client, monkeypatch):
    """preview() runs for every post on every list build, so it never reads a file whole."""
    reads = []
    real_open = wpaste.Post.open

    class Counted:
        def __init__(self, f):
            self.f = f
        def __enter__(self):
            return self
        def __exit__(self, *exc):
            self.f.close()
        def read(self, size=-1):
            data = self.f.read(size)
            reads.append(len(data))
            return data

    monkeypatch.setattr(wpaste.Post, 'open', lambda post: Counted(real_open(post)))
    file_post(client, PDF + b'x' * 1_000_000, 'big.pdf')
    file_post(client, b'y' * 1_000_000, 'big.bin')
    assert [m['buttons'] for m in messages(client)] == [[], OPEN]
    assert reads and max(reads) == 5
