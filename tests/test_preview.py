'''The preview plugin (one Open button for any post a viewer can show) and the viewers shipped with it. Every test loads
copies of the shipped plugins into a plugin folder of its own (plugin_dir), beside its test viewers: a plugin an admin
dropped into the checkout's plugins/ never changes what these tests see.'''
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


def loaded():
    return set(wpaste.plugins.take().plugins)


def test_a_post_no_viewer_accepts_has_no_open_and_its_page_404s(previews, client):
    previews.write('view', SERVE_VIEWER.format(suffix='.xyz', mime='text/plain'))
    assert loaded() == {'preview', 'view'}
    m = file_post(client, b'data', 'f.bin')
    assert m['buttons'] == []
    assert client.get(f'/p/preview/{m["id"]}').status_code == 404


def test_a_serve_viewer_gives_one_open_and_the_page_sends_the_post_inline(previews, client):
    previews.write('view', SERVE_VIEWER.format(suffix='.xyz', mime='text/plain; charset=utf-8'))
    slug, _ = new_board(client)
    for prefix in ('', f'/b/{slug}'):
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


@pytest.mark.parametrize('csp', ["''", "' '", "'\\n\\t '"])
def test_an_empty_csp_counts_as_none_and_gets_the_strict_default(previews, client, csp):
    previews.write('view', TEMPLATE_VIEWER.format(answer=f"{{'template': 'v.html', 'csp': {csp}}}"),
                   **{'templates/v.html': '<p>empty</p>'})
    m = file_post(client, b'x', 'c.xyz')
    r = client.get(f'/p/preview/{m["id"]}')
    assert r.status_code == 200 and r.headers['Content-Security-Policy'] == wpaste.DEFAULT_PLUGIN_CSP
    assert '<p>empty</p>' in r.get_data(as_text=True)


def test_a_csp_written_over_several_lines_is_folded_into_one(previews, client):
    """A header can't hold a line break: a policy written over several lines (a triple-quoted string) goes out on one."""
    policy = "default-src 'self';\n    img-src 'self' blob:;\r\n\tform-action 'none'\n"
    previews.write('view', TEMPLATE_VIEWER.format(answer=f"{{'template': 'v.html', 'csp': {policy!r}}}"),
                   **{'templates/v.html': '<p>own</p>'})
    m = file_post(client, b'x', 'c.xyz')
    r = client.get(f'/p/preview/{m["id"]}')
    assert r.status_code == 200
    assert r.headers['Content-Security-Policy'] == "default-src 'self'; img-src 'self' blob:; form-action 'none'"


def test_a_template_viewer_may_give_its_template_any_variable(previews, client):
    """The viewer's extra keys reach its template whatever their names (`self` and `template` are no trouble);
    `post` is always the post."""
    previews.write('view', TEMPLATE_VIEWER.format(
        answer="{'template': 'v.html', 'self': 'me', 'word': 'hi', 'post': 'not the post'}"),
        **{'templates/v.html': '<p>{{ word }} {{ post.filename }}</p>'})
    m = file_post(client, b'x', 'c.xyz')
    r = client.get(f'/p/preview/{m["id"]}')
    assert r.status_code == 200 and '<p>hi c.xyz</p>' in r.get_data(as_text=True)


def test_a_viewer_naming_a_template_it_does_not_have_is_passed_over_and_printed_once(previews, client, capsys):
    """Its Open would only answer 500, and it would hide a later viewer that can show the post."""
    previews.write('a-view', TEMPLATE_VIEWER.format(answer="{'template': 'missing.html'}"),
                   **{'templates/other.html': 'x'})
    previews.write('b-view', TEMPLATE_VIEWER.format(answer="{'template': '../../preview/templates/frame.html'}"))
    assert loaded() == {'preview', 'a-view', 'b-view'}
    m = file_post(client, b'x', 'c.xyz')
    assert m['buttons'] == []
    previews.write('z-view', SERVE_VIEWER.format(suffix='.xyz', mime='text/csv'))
    assert loaded() == {'preview', 'a-view', 'b-view', 'z-view'}
    capsys.readouterr()
    for _ in range(2):
        assert messages(client)[0]['buttons'] == OPEN
        assert client.get(f'/p/preview/{m["id"]}').mimetype == 'text/csv'
    out = capsys.readouterr().out
    for name in ('a-view', 'b-view'):
        assert out.count(f"preview: viewer {name} answered a 'template' it doesn't have; passed over") == 1


JUNK_ANSWERS = [
    "{'serve': 5}", "{'serve': 'a/b', 'template': 'b'}", "['serve']", "{'serve': 'a/b', 'csp': 5}",
    "{'serve': 'text/plain', 'csp': \"default-src 'none'\"}",     # a csp means nothing on a serve answer
    "{'serve': 'text/plain', 'csp': ''}", "{'serve': ''}", "{'serve': 'plain'}", "{'serve': 'text/'}",
    "{'serve': 'text/plain\\nX-Evil: 1'}", "{'serve': 'te xt/plain'}", "{'serve': 'text/pl\\u00e4in'}",
    "{'template': 5}", "{'template': 'v.html', 'csp': 5}", "{'template': None}", "{}", 'None',
]


ODD_ANSWER = '''
REQUIRES = ['preview']
class Odd(dict):
    def __contains__(self, key):
        raise SystemExit('no')
    def get(self, key, default=None):
        raise SystemExit('no')
def preview(post, ctx):
    return Odd(serve='text/plain')
'''


def test_a_viewer_that_raises_or_answers_junk_is_passed_over_and_printed_once_per_load(previews, client, capsys):
    previews.write('a-raises', "REQUIRES = ['preview']\ndef preview(post, ctx):\n    raise RuntimeError('no')\n")
    previews.write('a-odd', ODD_ANSWER)
    for i, answer in enumerate(JUNK_ANSWERS):
        previews.write(f'b-junk-{i:02}', TEMPLATE_VIEWER.format(answer=answer), **{'templates/v.html': 'x'})
    previews.write('z-good', SERVE_VIEWER.format(suffix='.xyz', mime='text/csv'))
    junk = sorted(f'b-junk-{i:02}' for i, answer in enumerate(JUNK_ANSWERS) if answer != 'None') + ['a-odd']
    assert loaded() == {'preview', 'a-raises', 'z-good', 'a-odd', *(f'b-junk-{i:02}' for i in range(len(JUNK_ANSWERS)))}
    m = file_post(client, b'good', 'd.xyz')
    file_post(client, b'good', 'e.xyz')
    for _ in range(2):
        assert all(listed['buttons'] == OPEN for listed in messages(client))
        r = client.get(f'/p/preview/{m["id"]}')
        assert r.status_code == 200 and r.data == b'good' and r.mimetype == 'text/csv'     # z-good answered
    out = capsys.readouterr().out
    assert out.count('Traceback') == 1 and 'plugin a-raises: preview failed' in out
    assert 'plugin preview:' not in out             # nothing a viewer returned ran its code in preview's calls
    printed = sorted(line.split()[2] for line in out.splitlines() if line.startswith('preview: viewer '))
    assert printed == sorted(junk)
    previews.write('z-good', None, **{'other.txt': ''})     # a reload prints them again
    messages(client)
    assert sum(line.startswith('preview: viewer ') for line in capsys.readouterr().out.splitlines()) == len(junk)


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
    assert loaded() == {'preview', 'loner'}
    assert file_post(client, b'x', 'g.xyz')['buttons'] == []


@pytest.mark.parametrize('mime, sent', [
    ('text/html', 'text/html'), ('image/svg+xml', 'image/svg+xml'), ('application/xhtml+xml', 'application/xhtml+xml'),
    ('text/javascript', 'text/plain'), ('application/javascript; charset=utf-8', 'text/plain'),
])
def test_a_served_post_keeps_the_sandbox_and_is_never_javascript(previews, client, mime, sent):
    """A viewer's serve answer goes out through the core's own sending: a page type still in the sandbox, and a
    JavaScript type as plain text, so script-src 'self' never runs a post."""
    previews.write('view', SERVE_VIEWER.format(suffix='.xyz', mime=mime))
    m = file_post(client, b'<script>alert(1)</script>', 'p.xyz')
    r = client.get(f'/p/preview/{m["id"]}')
    assert r.status_code == 200 and r.mimetype == sent
    assert r.headers['Content-Security-Policy'] == 'sandbox' and r.headers['X-Content-Type-Options'] == 'nosniff'


def test_open_needs_read_permission(previews, client):
    previews.write('view', SERVE_VIEWER.format(suffix='.xyz', mime='text/plain'))
    slug, _ = new_board(client)
    m = file_post(client, b'x', 'h.xyz', f'/b/{slug}')
    assert client.get(f'/b/{slug}/p/preview/{m["id"]}').status_code == 200
    assert wpaste.app.test_client().get(f'/b/{slug}/p/preview/{m["id"]}').status_code == 401


# --- the shipped pdf viewer ------------------------------------------------------------
PDF = b'%PDF-1.4\n%%EOF\n'


@pytest.fixture
def shipped(plugin_dir, capsys):
    plugin_dir.copy_shipped('preview')
    plugin_dir.copy_shipped('pdf')
    assert loaded() == {'pdf', 'preview'}
    capsys.readouterr()
    return plugin_dir


def test_the_shipped_plugins_load(plugin_dir, capsys):
    plugin_dir.copy_shipped('preview')
    plugin_dir.copy_shipped('pdf')
    wpaste.plugins.take()
    assert [line for line in capsys.readouterr().out.splitlines() if line.startswith('plugins: ')] == [
        'plugins: loaded pdf, preview']


def test_the_app_loads_the_shipped_plugins_from_its_own_folder(monkeypatch):
    """The app's own host loads plugins/ beside app.py; an admin's own plugin there may load beside them."""
    assert {'pdf', 'preview'} <= set(wpaste.plugins.take().plugins)


@pytest.mark.parametrize('size, shown', [
    (0, '0 B'), (1023, '1023 B'), (1024, '1.0 KB'), (12595, '12.3 KB'), (1048524, '1023.9 KB'),
    (1048525, '1.0 MB'), (1048575, '1.0 MB'), (1048576, '1.0 MB'), (1073689395, '1023.9 MB'), (1073689396, '1.0 GB'),
    (1024 ** 5, '1024.0 TB'),
])
def test_the_frame_shows_a_size_in_the_largest_unit_that_keeps_it_under_1024(shipped, size, shown):
    assert wpaste.plugins.take().plugins['preview'].module.human_size(size) == shown


def test_a_pdf_file_post_has_an_open_button(shipped, client):
    assert file_post(client, PDF, 'doc.pdf')['buttons'] == OPEN
    assert file_post(client, PDF, 'no-extension')['buttons'] == OPEN


def test_open_shows_the_pdf_inline_with_no_csp(shipped, client):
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


def test_no_open_for_what_only_looks_like_a_pdf(shipped, client):
    client.post('/message', data={'text': (io.BytesIO(b'%PDF-1.4 is how a PDF starts'), 'x.txt')})
    assert messages(client)[0]['type'] == 'text'
    for data in (b'hello', b'', b'junk %PDF-1.4', b'%PDF', b'%pdf-1.4'):
        file_post(client, data, 'fake.pdf')
    assert [m['buttons'] for m in messages(client)] == [[]] * 6


def test_the_pdf_viewer_reads_five_bytes_of_a_post(shipped, client, monkeypatch):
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
