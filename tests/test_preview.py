'''The preview plugin (one Open button for any post a viewer can show) and the viewer shipped with it. The tests load
copies of the shipped plugins into a plugin folder of their own (plugin_dir), beside their own test viewers, so a
plugin an admin dropped into the checkout's plugins/ never changes what they see; one test loads the checkout's own
folder, as the app does.'''
import io

import pytest

import app as wpaste
from conftest import WHATWG_JAVASCRIPT_TYPES, messages, new_board, upload

OPEN = [{'plugin': 'preview', 'label': 'Open', 'kind': 'page', 'value': None}]

VIEWER = '''
REQUIRES = {requires}
def can_preview(post, ctx):
    {can}
def preview(post, ctx):
    {answer}
'''


def viewer(suffix='.xyz', answer="return ctx.send_post('text/plain')", can=None, requires="['preview']"):
    '''A viewer that says yes to a file named *<suffix> (or answers can_preview with `can`) and answers Open with
    `answer`, each one line of Python.'''
    return VIEWER.format(requires=requires, can=can or f'return post.filename.endswith({suffix!r})', answer=answer)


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
    previews.write('view', viewer())
    assert loaded() == {'preview', 'view'}
    m = file_post(client, b'data', 'f.bin')
    assert m['buttons'] == []
    assert client.get(f'/p/preview/{m["id"]}').status_code == 404


def test_a_viewer_gives_one_open_and_open_answers_with_its_answer(previews, client):
    """Here the post's own bytes, inline, through the core's sending: the sandbox and nosniff as /file gives them."""
    previews.write('view', viewer())
    slug, _ = new_board(client)
    for prefix in ('', f'/b/{slug}'):
        m = file_post(client, b'some text', 'notes.xyz', prefix)
        assert m['buttons'] == OPEN
        r = client.get(f'{prefix}/p/preview/{m["id"]}')
        assert r.status_code == 200 and r.data == b'some text'
        assert r.headers['Content-Type'] == 'text/plain; charset=utf-8'
        assert r.headers['Content-Disposition'].startswith('inline')
        assert r.headers['Content-Security-Policy'] == wpaste.POST_CSP
        assert r.headers['X-Content-Type-Options'] == 'nosniff'


def test_two_viewers_accepting_give_one_open_and_the_first_by_name_wins(previews, client):
    previews.write('b-view', viewer(answer="return ctx.send_post('text/csv')"))
    previews.write('a-view', viewer(answer="return ctx.send_post('application/json')"))
    m = file_post(client, b'{}', 'x.xyz')
    assert m['buttons'] == OPEN
    assert client.get(f'/p/preview/{m["id"]}').mimetype == 'application/json'


def test_a_viewer_may_answer_with_a_page_of_its_own_under_the_strict_default(previews, client):
    previews.write('view', viewer(answer="return ctx.render('v.html', post=post, word='<i>hi</i>')"),
                   **{'templates/v.html': '<p>{{ word }} {{ post.filename }}</p>'})
    m = file_post(client, b'x', 'a<b>.xyz')
    r = client.get(f'/p/preview/{m["id"]}')
    assert r.status_code == 200 and r.mimetype == 'text/html'
    assert r.data == b'<p>&lt;i&gt;hi&lt;/i&gt; a&lt;b&gt;.xyz</p>'
    assert r.headers['Content-Security-Policy'] == wpaste.DEFAULT_PLUGIN_CSP
    assert r.headers['X-Content-Type-Options'] == 'nosniff'


def test_a_viewers_headers_are_its_own(previews, client):
    policy = "default-src 'self'; img-src 'self' blob: data:; form-action 'none'"
    previews.write('view', viewer(answer=f"return '<p>own</p>', 200, {{'Content-Security-Policy': {policy!r}}}"))
    m = file_post(client, b'x', 'c.xyz')
    r = client.get(f'/p/preview/{m["id"]}')
    assert r.status_code == 200 and r.data == b'<p>own</p>'
    assert r.headers['Content-Security-Policy'] == policy and r.headers['X-Content-Type-Options'] == 'nosniff'


@pytest.mark.parametrize('answer, status', [
    ("raise RuntimeError('no')", 500), ('return None', 500), ('return 42', 500), ("ctx.render('missing.html')", 500),
    ('raise SystemExit(1)', 500), ("from flask import abort; abort(410)", 410),
])
def test_a_viewer_that_accepts_and_then_fails_answers_open_under_its_own_name(previews, client, capsys, answer,
                                                                              status):
    """It shows Open, and Open answers 500 (an HTTP error it raises is its answer), logged once per load under the
    viewer's own name, not preview's: a later viewer that could show the post doesn't, until it is fixed or off."""
    previews.write('a-view', viewer(answer=answer))
    previews.write('b-view', viewer())
    m = file_post(client, b'x', 'c.xyz')
    capsys.readouterr()
    for _ in range(2):
        assert messages(client)[0]['buttons'] == OPEN
        r = client.get(f'/p/preview/{m["id"]}')
        assert r.status_code == status and r.headers['X-Content-Type-Options'] == 'nosniff'
    out = capsys.readouterr().out
    assert out.count('Traceback') == (status == 500)
    assert ('plugin a-view: preview failed' in out) == (status == 500) and 'plugin preview:' not in out
    previews.disable('a-view')
    assert client.get(f'/p/preview/{m["id"]}').data == b'x'


def test_a_viewer_whose_can_preview_raises_is_passed_over_and_logged_once_per_load(previews, client, capsys):
    previews.write('a-raises', viewer(answer='pass', can="raise RuntimeError('no')"))
    previews.write('b-view', viewer())
    m = file_post(client, b'good', 'd.xyz')
    file_post(client, b'good', 'e.xyz')
    for _ in range(2):
        assert all(listed['buttons'] == OPEN for listed in messages(client))
        assert client.get(f'/p/preview/{m["id"]}').data == b'good'
    out = capsys.readouterr().out
    assert out.count('Traceback') == 1 and 'plugin a-raises: can_preview failed' in out
    previews.write('b-view', None, **{'other.txt': ''})     # a reload prints it again
    messages(client)
    assert capsys.readouterr().out.count('Traceback') == 1


def test_a_plugin_with_can_preview_but_no_preview_is_no_viewer(previews, client, tmp_path):
    """A viewer defines both; one with only can_preview is never asked, and a later viewer opens the post."""
    asked = tmp_path / 'asked'
    previews.write('a-half', f'''
        REQUIRES = ['preview']
        def can_preview(post, ctx):
            open({str(asked)!r}, 'a').write('x')
            return True
    ''')
    assert loaded() == {'preview', 'a-half'}
    m = file_post(client, b'x', 'f.bin')
    assert m['buttons'] == [] and client.get(f'/p/preview/{m["id"]}').status_code == 404
    previews.write('b-view', viewer(suffix='.bin'))
    assert messages(client)[0]['buttons'] == OPEN
    assert client.get(f'/p/preview/{m["id"]}').data == b'x'
    assert not asked.exists()


@pytest.mark.parametrize('said', ["b'%PDF-'", "'yes'", '1', '[True]'])
def test_only_a_can_preview_that_returns_true_says_yes(previews, client, capsys, said):
    """A yes is True, nothing else: a truthy answer of another type (bytes left from reading the file, a string, a
    number) is a mistake, not a yes, so the post has no Open and its page 404s; the viewer's preview never runs."""
    previews.write('a-odd', viewer(can=f'return {said}', answer="raise RuntimeError('asked')"))
    m = file_post(client, b'x', 'f.xyz')
    assert m['buttons'] == [] and client.get(f'/p/preview/{m["id"]}').status_code == 404
    previews.write('a-odd', viewer(can='return True'))
    assert messages(client)[0]['buttons'] == OPEN and client.get(f'/p/preview/{m["id"]}').data == b'x'
    assert 'asked' not in capsys.readouterr().out


def test_viewers_need_preview_loaded(previews, client, capsys):
    previews.write('view', viewer())
    previews.disable('preview')
    m = file_post(client, b'x', 'f.xyz')
    assert m['buttons'] == []
    assert 'view (requires preview: off)' in capsys.readouterr().out


def test_a_plugin_that_does_not_require_preview_is_no_viewer(previews, client):
    previews.write('loner', viewer(requires='[]'))
    assert loaded() == {'preview', 'loner'}
    assert file_post(client, b'x', 'g.xyz')['buttons'] == []


@pytest.mark.parametrize('how', ['send_post', 'own'])
@pytest.mark.parametrize('mime, sent', [
    ('text/html', 'text/html'), ('image/svg+xml', 'image/svg+xml'), ('application/xhtml+xml', 'application/xhtml+xml'),
    *((mime, 'text/plain') for mime in [*WHATWG_JAVASCRIPT_TYPES, 'TEXT/JAVASCRIPT']),
])
def test_a_viewer_never_sends_a_post_as_javascript(previews, client, how, mime, sent):
    """Whether through the core's sending (a page type still in the sandbox) or a response of its own (the default
    policy), a viewer's answer under a JavaScript type goes out as plain text, so script-src 'self' never runs a
    post."""
    answer = (f'return ctx.send_post({mime!r})' if how == 'send_post' else
              f"return post.open().read(), 200, {{'Content-Type': {mime!r}}}")
    previews.write('view', viewer(answer=answer))
    m = file_post(client, b'<script>alert(1)</script>', 'p.xyz')
    r = client.get(f'/p/preview/{m["id"]}')
    assert r.status_code == 200 and r.mimetype == sent and r.headers['X-Content-Type-Options'] == 'nosniff'
    assert r.headers['Content-Security-Policy'] == (wpaste.POST_CSP if how == 'send_post' else wpaste.DEFAULT_PLUGIN_CSP)


def test_open_needs_read_permission(previews, client):
    previews.write('view', viewer())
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


def test_the_app_loads_the_shipped_plugins_from_its_own_folder():
    """The app's own host loads plugins/ beside app.py; an admin's own plugin there may load beside them."""
    assert {'pdf', 'preview'} <= set(wpaste.plugins.take().plugins)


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
    """can_preview() runs for every post on every list build, so it never reads a file whole."""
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
