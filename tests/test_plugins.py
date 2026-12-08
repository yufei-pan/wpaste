'''The plugin interface: the host that loads plugins and swaps them live, the door every plugin page and action passes,
and the buttons plugins put on posts. Each test loads plugins of its own (the plugin_dir fixture); code a test must
observe running appends a line to a counter file under tmp_path, whose path the test writes into the plugin's source.'''
import dataclasses
import json
import os
import sys
import threading
import time

import jinja2
import pytest

import app as wpaste
from conftest import messages, new_board, upload


def counter(tmp_path, name):
    '''A counter file's path, and the line of plugin source that counts one run.'''
    path = str(tmp_path / f'{name}.count')
    return path, f'open({path!r}, "a").write("x\\n")\n'


def count(path):
    try:
        with open(path) as f:
            return len(f.read().splitlines())
    except FileNotFoundError:
        return 0


def reload_lines(capsys):
    return [line for line in capsys.readouterr().out.splitlines() if line.startswith('plugins: ')]


# --- the host: load, live reload, swap, clock ------------------------------------
def test_plugins_load_in_name_order_and_skip_dot_underscore_and_bad_names(plugin_dir):
    for name in ('b-c', 'a', '.new', '_lib', 'Bad'):
        plugin_dir.write(name, 'X = 1\n')
    assert list(wpaste.plugins.take().plugins) == ['a', 'b-c']


@pytest.mark.parametrize('source, reason', [
    ('def (\n', 'SyntaxError'),
    ('raise RuntimeError("x")\n', 'RuntimeError: x'),
    ('import sys; sys.exit(1)\n', 'SystemExit: 1'),
])
def test_a_plugin_that_fails_to_import_is_left_out_and_the_others_load(plugin_dir, capsys, source, reason):
    plugin_dir.write('good', 'X = 1\n')
    plugin_dir.write('broken', source)
    assert list(wpaste.plugins.take().plugins) == ['good']
    [line] = reload_lines(capsys)
    assert line.startswith('plugins: loaded good; skipped broken (')
    assert reason in line and 'plugin.py line 1' in line
    assert not [m for m in sys.modules if m.startswith('_wpaste_plugin_') and
                getattr(sys.modules[m], '__file__', '').startswith(plugin_dir.path + '/broken')]


def test_a_missing_off_or_failed_requirement_leaves_the_plugin_out_unimported(plugin_dir, tmp_path, capsys):
    counts = {}
    for name, req in (('on-ghost', 'ghost'), ('on-base', 'base'), ('on-bad', 'bad')):
        counts[name], count_line = counter(tmp_path, name)
        plugin_dir.write(name, f'REQUIRES = [{req!r}]\n' + count_line)
    plugin_dir.write('base', 'X = 1\n')
    plugin_dir.write('bad', 'raise RuntimeError("no")\n')
    plugin_dir.disable('base')
    assert list(wpaste.plugins.take().plugins) == []
    assert [count(path) for path in counts.values()] == [0, 0, 0]
    [line] = reload_lines(capsys)
    for part in ('on-ghost (requires ghost: missing)', 'on-base (requires base: off)',
                 'on-bad (requires bad: failed)', 'base (off)'):
        assert part in line


def test_requirements_load_first_and_a_cycle_fails(plugin_dir, tmp_path, capsys):
    order = str(tmp_path / 'order')
    plugin_dir.write('a-viewer', f"REQUIRES = ['z-core']\nopen({order!r}, 'a').write('viewer\\n')\n")
    plugin_dir.write('z-core', f"open({order!r}, 'a').write('core\\n')\n")
    plugin_dir.write('p', "REQUIRES = ['q']\n")
    plugin_dir.write('q', "REQUIRES = ['p']\n")
    plugin_dir.write('r', "REQUIRES = ['p']\n")
    plugin_dir.write('s', "REQUIRES = ['s']\n")
    assert list(wpaste.plugins.take().plugins) == ['a-viewer', 'z-core']
    with open(order) as f:
        assert f.read() == 'core\nviewer\n'
    [line] = reload_lines(capsys)
    for part in ('p (requires q: a cycle)', 'q (requires p: a cycle)', 's (requires s: a cycle)',
                 'r (requires p: failed)'):
        assert part in line


def test_an_off_plugin_is_never_imported(plugin_dir, tmp_path, capsys):
    path, count_line = counter(tmp_path, 'off')
    plugin_dir.write('t', count_line)
    plugin_dir.disable('t')
    assert wpaste.plugins.take().plugins == {}
    plugin_dir.write('t', count_line + 'X = 2\n')       # an edit to an off plugin reloads, and still imports nothing
    assert wpaste.plugins.take().plugins == {}
    assert count(path) == 0
    assert reload_lines(capsys) == ['plugins: loaded (none); skipped t (off)'] * 2


@pytest.mark.parametrize('requires', [
    'def make():\n    return ["base"]\nREQUIRES = make()\n',
    'REQUIRES = []\nREQUIRES += ["base"]\n',
    'if True:\n    REQUIRES = ["base"]\n',
    'try:\n    REQUIRES = ["base"]\nexcept Exception:\n    pass\n',
    'REQUIRES = ["base"]\nfrom os import sep as REQUIRES\n',
    'REQUIRES, OTHER = ["base"], 1\n',
])
def test_a_requires_this_server_cannot_read_leaves_the_plugin_out_unimported(plugin_dir, tmp_path, capsys, requires):
    """REQUIRES is read from the source, never run: anything but a top-level literal list is refused, since what the
    plugin holds when it runs could differ from what the server read."""
    path, count_line = counter(tmp_path, 'imports')
    plugin_dir.write('base', 'X = 1\n')
    plugin_dir.write('t', requires + count_line)
    assert list(wpaste.plugins.take().plugins) == ['base']
    assert count(path) == 0
    [line] = reload_lines(capsys)
    assert line == f'plugins: loaded base; skipped t (ValueError: {wpaste.REQUIRES_RULE})'


def test_an_import_error_whose_message_fails_is_still_reported(plugin_dir, capsys):
    plugin_dir.write('good', 'X = 1\n')
    plugin_dir.write('broken', '''
        class Odd(Exception):
            def __str__(self):
                raise RuntimeError('no message')
        raise Odd()
    ''')
    assert list(wpaste.plugins.take().plugins) == ['good']
    [line] = reload_lines(capsys)
    assert line == 'plugins: loaded good; skipped broken (Odd: (its message could not be read) (plugin.py line 5))'


def test_a_changed_file_reloads_and_an_unchanged_one_does_not(plugin_dir, tmp_path):
    path, count_line = counter(tmp_path, 'imports')
    plugin_dir.write('t', count_line)
    first = wpaste.plugins.take()
    assert wpaste.plugins.take() is first
    assert count(path) == 1
    plugin_dir.write('t', count_line + 'X = 2\n')
    second = wpaste.plugins.take()
    assert count(path) == 2
    assert second.load_id > first.load_id and second.plugins['t'].module.X == 2


def test_the_signature_holds_each_files_inode_size_mtime_and_ctime(plugin_dir):
    folder = plugin_dir.write('t', 'X = 1\n', **{'helper.py': 'Y = 1\n'})
    disabled, files = wpaste.plugins.signature()
    assert disabled is None
    assert files == tuple((os.path.join('t', name),) + (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
                          for name in ('helper.py', 'plugin.py') for st in [os.stat(os.path.join(folder, name))])


def test_an_edit_that_keeps_size_and_mtime_still_reloads(plugin_dir, tmp_path):
    """An editor or a copy that keeps a file's size and puts its mtime back (cp -p, rsync -t, an unpacked archive) still
    changes its ctime, or its inode when it replaces the file."""
    folder = plugin_dir.write('t', 'X = 1\n')
    path = os.path.join(folder, 'plugin.py')
    assert wpaste.plugins.take().plugins['t'].module.X == 1
    before = os.stat(path)
    time.sleep(0.05)            # past the kernel's coarse clock tick, so the ctime moves
    with open(path, 'w') as f:  # in place: same inode
        f.write('X = 2\n')
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert (os.stat(path).st_size, os.stat(path).st_mtime_ns) == (before.st_size, before.st_mtime_ns)
    assert wpaste.plugins.take().plugins['t'].module.X == 2
    other = tmp_path / 'new.py'  # replaced by a rename: a new inode
    other.write_text('X = 3\n')
    os.utime(other, ns=(before.st_atime_ns, before.st_mtime_ns))
    os.replace(other, path)
    assert os.stat(path).st_ino != before.st_ino
    assert wpaste.plugins.take().plugins['t'].module.X == 3


def test_a_broken_plugin_is_not_retried_until_its_files_change(plugin_dir, tmp_path):
    path, count_line = counter(tmp_path, 'attempts')
    plugin_dir.write('t', count_line + 'raise RuntimeError("broken")\n')
    for _ in range(3):
        assert 't' not in wpaste.plugins.take().plugins
    assert count(path) == 1
    plugin_dir.write('t', count_line)
    assert 't' in wpaste.plugins.take().plugins


def test_a_helper_imported_relatively_comes_fresh_with_each_load(plugin_dir):
    plugin_dir.write('t', 'from . import helper\n', **{'helper.py': 'VALUE = 1\n'})
    assert wpaste.plugins.take().plugins['t'].module.helper.VALUE == 1
    plugin_dir.write('t', None, **{'helper.py': 'VALUE = 2\n'})
    assert wpaste.plugins.take().plugins['t'].module.helper.VALUE == 2


def test_a_helper_package_imports_relatively_too_and_its_edits_reload(plugin_dir):
    plugin_dir.write('t', 'from .lib import inner\n', **{'lib/__init__.py': '', 'lib/inner.py': 'VALUE = 3\n'})
    assert wpaste.plugins.take().plugins['t'].module.inner.VALUE == 3
    plugin_dir.write('t', None, **{'lib/inner.py': 'VALUE = 4\n'})
    assert wpaste.plugins.take().plugins['t'].module.inner.VALUE == 4


def test_no_bytecode_is_written_or_read_in_a_plugin_folder(plugin_dir, monkeypatch):
    # The container sets PYTHONDONTWRITEBYTECODE=1, which would hide a loader that writes it.
    monkeypatch.setattr(sys, 'dont_write_bytecode', False)
    folder = plugin_dir.write('t', 'from . import helper\n', **{'helper.py': 'VALUE = 1\n'})
    assert wpaste.plugins.take().plugins['t'].module.helper.VALUE == 1
    assert [d for _, dirs, _ in os.walk(folder) for d in dirs] == []


def test_disabling_and_enabling_through_the_file_takes_effect_without_a_restart(plugin_dir, capsys):
    plugin_dir.write('t', 'X = 1\n')
    assert 't' in wpaste.plugins.take().plugins
    plugin_dir.disable('t')
    assert 't' not in wpaste.plugins.take().plugins
    plugin_dir.enable('t')
    assert 't' in wpaste.plugins.take().plugins
    assert reload_lines(capsys) == ['plugins: loaded t', 'plugins: loaded (none); skipped t (off)', 'plugins: loaded t']


def test_removing_a_plugins_folder_unloads_it(plugin_dir, client):
    plugin_dir.write('t', '''
        def buttons(post, ctx):
            return [{'label': 'T', 'kind': 'page'}]
        def page(post, ctx):
            return 'ok'
    ''')
    mid = text_post(client)
    assert client.get(f'/p/t/{mid}').data == b'ok'
    assert messages(client)[0]['buttons'] == [{'plugin': 't', 'label': 'T', 'kind': 'page', 'value': None}]
    plugin_dir.remove('t')
    assert client.get(f'/p/t/{mid}').status_code == 404
    assert messages(client)[0]['buttons'] == []
    assert wpaste.plugins.take().plugins == {}


def test_an_unreadable_disabled_file_loads_no_plugin(plugin_dir, capsys):
    plugin_dir.write('t', 'X = 1\n')
    os.mkdir(plugin_dir.disabled)       # unreadable as a file for any user, root too
    assert wpaste.plugins.take().plugins == {}
    [line] = reload_lines(capsys)
    assert line.startswith('plugins: loaded (none); plugins.disabled unreadable (IsADirectoryError: ')


def test_a_reload_moves_the_clock_of_every_loaded_board(plugin_dir, client):
    slug, _ = new_board(client)
    named = wpaste.boards.state(slug)
    wpaste.plugins.take()
    before = (wpaste.default_board.last_update, named.last_update)
    plugin_dir.write('t', 'X = 1\n')
    wpaste.plugins.take()
    assert wpaste.default_board.last_update > before[0] and named.last_update > before[1]


def test_last_update_and_messages_check_for_changes(plugin_dir, client):
    first = client.get('/last-update').get_json()['last_update']
    plugin_dir.write('t', 'X = 1\n')
    assert client.get('/last-update').get_json()['last_update'] > first
    load_id = wpaste.plugins._registry.load_id
    plugin_dir.write('t', 'X = 2\n')
    assert client.get('/messages').status_code == 200
    assert wpaste.plugins._registry.load_id > load_id      # read without a check of its own: /messages reloaded


def test_a_refused_request_does_no_plugin_work(plugin_dir, tmp_path, client):
    slug, _ = new_board(client)                 # private
    path, count_line = counter(tmp_path, 'imports')
    plugin_dir.write('t', count_line + 'def page(post, ctx):\n    return "ok"\ndef action(post, ctx):\n    return "ok"\n')
    mid = text_post(client, f'/b/{slug}')
    load_id = wpaste.plugins._registry.load_id
    assert count(path) == 1
    plugin_dir.write('t', count_line + 'X = 2\n')
    stranger = wpaste.app.test_client()
    for r in (stranger.get(f'/b/{slug}/last-update'), stranger.get(f'/b/{slug}/messages'),
              stranger.get(f'/b/{slug}/p/t/{mid}'), stranger.post(f'/b/{slug}/p/t/{mid}')):
        assert r.status_code == 401
    assert wpaste.plugins._registry.load_id == load_id and count(path) == 1


def test_a_plugin_page_checks_for_changes(plugin_dir, client):
    plugin_dir.write('t', 'def page(post, ctx):\n    return "one"\n')
    mid = text_post(client)
    assert client.get(f'/p/t/{mid}').data == b'one'
    plugin_dir.write('t', 'def page(post, ctx):\n    return "two"\n')
    assert client.get(f'/p/t/{mid}').data == b'two'
    plugin_dir.write('t', 'def action(post, ctx):\n    return "three"\n')
    assert client.post(f'/p/t/{mid}').data == b'three'


def test_a_request_during_a_reload_goes_on_with_the_registry_in_place(plugin_dir, tmp_path):
    started, gate = tmp_path / 'started', tmp_path / 'gate'
    plugin_dir.write('t', 'VERSION = 1\n')
    v1 = wpaste.plugins.take()
    plugin_dir.write('t', f'''
        import os, time
        open({str(started)!r}, 'w').close()
        for _ in range(1000):               # 10 s at most, by 10 ms
            if os.path.exists({str(gate)!r}):
                break
            time.sleep(0.01)
        VERSION = 2
    ''')
    got = {}
    reloader = threading.Thread(target=lambda: got.setdefault('registry', wpaste.plugins.take()))
    reloader.start()
    try:
        deadline = time.monotonic() + 10
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert started.exists()
        t0 = time.monotonic()
        during = wpaste.plugins.take()
        assert time.monotonic() - t0 < 1
        assert during is v1 and during.plugins['t'].module.VERSION == 1
    finally:
        gate.touch()
        reloader.join(15)
    assert not reloader.is_alive()
    assert got['registry'].plugins['t'].module.VERSION == 2
    assert wpaste.plugins.take() is got['registry']


def test_old_loads_leave_sys_modules_one_swap_after_they_are_replaced(plugin_dir):
    def held(load_id):
        return any(m.startswith(f'_wpaste_plugin_{load_id}_') for m in sys.modules)
    plugin_dir.write('t', 'from . import helper\n', **{'helper.py': 'VALUE = 1\n'})
    first = wpaste.plugins.take().load_id
    plugin_dir.write('t', None, **{'helper.py': 'VALUE = 2\n'})
    second = wpaste.plugins.take().load_id
    assert held(first) and held(second)          # requests that took the first may still be running
    plugin_dir.write('t', None, **{'helper.py': 'VALUE = 3\n'})
    third = wpaste.plugins.take().load_id
    assert not held(first) and held(second) and held(third)


def test_a_request_holding_the_replaced_load_can_still_import_its_helpers(plugin_dir):
    """A plugin may import a helper inside a function; a request that took the registry before a swap runs that
    import after it, through sys.modules."""
    plugin_dir.write('t', '''
        def page(post, ctx):
            from . import helper
            return helper.VALUE
    ''', **{'helper.py': 'VALUE = 1\n'})
    held = wpaste.plugins.take()
    plugin_dir.write('t', None, **{'helper.py': 'VALUE = 2\n'})
    assert wpaste.plugins.take() is not held
    # Its package is still in sys.modules, so the import works; it reads the helper as the disk holds it now.
    assert held.plugins['t'].module.page(None, None) == 2


def test_each_load_gets_its_own_jinja_environment_and_a_template_folder_may_come_later(plugin_dir):
    plugin_dir.write('t', 'X = 1\n', **{'templates/t.html': '{{ x }}'})
    plugin_dir.write('u', 'X = 1\n')
    registry = wpaste.plugins.take()
    assert registry.plugins['t'].jinja.get_template('t.html').render(x='<b>') == '&lt;b&gt;'
    with pytest.raises(jinja2.TemplateNotFound):
        registry.plugins['u'].jinja.get_template('t.html')
    plugin_dir.write('u', None, **{'templates/t.html': 'late'})
    assert registry.plugins['u'].jinja.get_template('t.html').render() == 'late'
    plugin_dir.write('t', 'X = 2\n')
    assert wpaste.plugins.take().plugins['t'].jinja is not registry.plugins['t'].jinja


# --- the door: pages, actions and static files -------------------------------------
DOOR_PLUGIN = '''
def page(post, ctx):
    open({count!r}, "a").write("page\\n")
    return "page ok"

def action(post, ctx):
    open({count!r}, "a").write("action\\n")
    return "action ok"
'''


def door_plugin(plugin_dir, tmp_path, name='t'):
    path = str(tmp_path / f'{name}.count')
    plugin_dir.write(name, DOOR_PLUGIN.format(count=path))
    return path


def text_post(client, prefix='', text='hello'):
    client.post(f'{prefix}/message', data={'message': text})
    return messages(client, prefix)[0]['id']


@pytest.mark.parametrize('perm, get, post', [
    ('private', 401, 401),
    ('read', 200, 401),
    ('append', 200, 200),
    ('public', 200, 200),
])
def test_the_door_follows_the_board_level(plugin_dir, tmp_path, client, perm, get, post):
    path = door_plugin(plugin_dir, tmp_path)
    slug, _ = new_board(client, perm)
    mid = text_post(client, f'/b/{slug}')
    anon = wpaste.app.test_client()
    assert anon.get(f'/b/{slug}/p/t/{mid}').status_code == get
    assert anon.post(f'/b/{slug}/p/t/{mid}').status_code == post
    assert count(path) == (get == 200) + (post == 200)
    r = anon.get(f'/b/{slug}/p/t/{mid}')
    if get == 401:
        assert r.get_json() == {'success': False, 'auth_required': True, 'perm': perm}
    assert client.get(f'/b/{slug}/p/t/{mid}').data == b'page ok'
    assert client.post(f'/b/{slug}/p/t/{mid}').data == b'action ok'


def test_a_post_from_another_board_or_expired_404s_before_any_plugin_runs(plugin_dir, tmp_path, client,
                                                                          monkeypatch):
    path = door_plugin(plugin_dir, tmp_path)
    slug, _ = new_board(client, 'public')
    public_id = text_post(client)
    assert client.get(f'/b/{slug}/p/t/{public_id}').status_code == 404
    assert client.post(f'/b/{slug}/p/t/{public_id}').status_code == 404

    monkeypatch.setattr(wpaste, 'RETENTION_TIME', 3600)
    row = wpaste.mainIndex[public_id]
    wpaste.mainIndex[public_id] = [str(float(row[1]) - 7200)] + list(row[2:])
    assert client.get(f'/p/t/{public_id}').status_code == 404
    assert public_id not in wpaste.mainIndex

    gone = text_post(client)
    client.post(f'/delete/{gone}')
    assert client.get(f'/p/t/{gone}').status_code == 404
    assert client.post(f'/p/t/{gone}').status_code == 404
    assert client.get('/p/t/no-such-id').status_code == 404
    assert count(path) == 0


def test_an_unknown_off_or_failed_plugin_404s(plugin_dir, tmp_path, client):
    door_plugin(plugin_dir, tmp_path, 'off')
    plugin_dir.disable('off')
    plugin_dir.write('bad', 'raise RuntimeError("no")\n' + DOOR_PLUGIN.format(count=str(tmp_path / 'bad')))
    mid = text_post(client)
    for name in ('nope', 'off', 'bad'):
        assert client.get(f'/p/{name}/{mid}').status_code == 404
        assert client.post(f'/p/{name}/{mid}').status_code == 404


def test_a_hook_the_plugin_lacks_answers_405(plugin_dir, client):
    plugin_dir.write('reads', 'def page(post, ctx):\n    return "ok"\n')
    plugin_dir.write('writes', 'def action(post, ctx):\n    return "ok"\n')
    plugin_dir.write('neither', 'X = 1\n')
    mid = text_post(client)
    r = client.post(f'/p/reads/{mid}')
    assert r.status_code == 405 and r.headers['Allow'] == 'GET'
    r = client.get(f'/p/writes/{mid}')
    assert r.status_code == 405 and r.headers['Allow'] == 'POST'
    assert client.get(f'/p/neither/{mid}').status_code == 405
    assert client.get(f'/p/reads/{mid}').data == b'ok'
    assert client.post(f'/p/writes/{mid}').data == b'ok'


def test_an_http_error_a_plugin_raises_is_its_answer(plugin_dir, client):
    plugin_dir.write('t', '''
        from flask import abort, request
        def page(post, ctx):
            abort(int(request.args['code']))
    ''')
    mid = text_post(client)
    for code in (404, 400):
        r = client.get(f'/p/t/{mid}?code={code}')
        assert r.status_code == code and r.headers['X-Content-Type-Options'] == 'nosniff'


@pytest.mark.parametrize('body', ['raise RuntimeError("x")', 'import sys; sys.exit(3)', 'return None'])
def test_any_other_failure_answers_500_and_the_server_goes_on(plugin_dir, client, capsys, body):
    plugin_dir.write('t', f'def page(post, ctx):\n    {body}\ndef action(post, ctx):\n    {body}\n')
    plugin_dir.write('u', 'def page(post, ctx):\n    return "fine"\n')
    mid = text_post(client)
    for _ in range(3):
        r = client.get(f'/p/t/{mid}')
        assert r.status_code == 500 and r.headers['X-Content-Type-Options'] == 'nosniff'
        assert client.post(f'/p/t/{mid}').status_code == 500
    out = capsys.readouterr().out
    # Logged once per plugin and hook in a load, as a failing `buttons` is: any visitor can repeat the request.
    assert out.count('Traceback') == 2
    assert 'plugin t: page failed' in out and 'plugin t: action failed' in out
    assert client.get(f'/p/u/{mid}').data == b'fine'
    plugin_dir.write('t', None, **{'other.py': ''})         # a reload logs the next failure again
    assert client.get(f'/p/t/{mid}').status_code == 500
    assert capsys.readouterr().out.count('Traceback') == 1


def test_the_default_plugin_csp(plugin_dir):
    """The policy itself, once: scripts only from wpaste's own files, everything else from wpaste only, no <object> or
    <embed>, no form posts, no <base>, no framing by other sites."""
    assert wpaste.DEFAULT_PLUGIN_CSP == ("default-src 'self'; script-src 'self'; object-src 'none'; "
                                         "form-action 'none'; base-uri 'none'; frame-ancestors 'self'")


def test_every_plugin_answer_has_nosniff_and_all_but_a_pdf_the_strict_default(plugin_dir, client):
    plugin_dir.write('t', '''
        from flask import Response, request
        def page(post, ctx):
            kind, body = request.args['kind'], '<x xmlns="http://www.w3.org/1999/xhtml"><script>1</script></x>'
            if kind == 'html':
                return '<p>hi</p>'
            if kind == 'own':
                return '<p>hi</p>', 200, {'Content-Security-Policy': "default-src 'none'"}
            if kind == 'empty':
                return '<p>hi</p>', 200, {'Content-Security-Policy': ' '}
            if kind == 'none':
                response = Response('<p>hi</p>')
                del response.headers['Content-Type']
                return response
            return Response(body, headers={'Content-Type': kind})
    ''')
    mid = text_post(client)
    defaulted = ['html', 'empty', 'none', 'image/svg+xml', 'application/xhtml+xml', 'text/xml', 'application/xml',
                 'TEXT/HTML; charset=utf-8', 'text/plain', 'application/json', 'application/octet-stream',
                 'application/pdf-not', 'x/application/pdf']
    kept = ['own', 'application/pdf', 'APPLICATION/PDF', ' application/pdf ; x=1']
    for kind in defaulted + kept:
        r = client.get(f'/p/t/{mid}', query_string={'kind': kind})
        assert r.status_code == 200 and r.headers['X-Content-Type-Options'] == 'nosniff', kind
        expected = (wpaste.DEFAULT_PLUGIN_CSP if kind in defaulted else
                    "default-src 'none'" if kind == 'own' else None)
        assert r.headers.get('Content-Security-Policy') == expected, kind


def test_render_escapes_every_template_whatever_its_name(plugin_dir, client):
    plugin_dir.write('t', '''
        from flask import request
        def page(post, ctx):
            return ctx.render(request.args['t'], name='<b>')
    ''', **{'templates/t.html': 'html {{ name }}', 'templates/t.j2': 'j2 {{ name }}'})
    mid = text_post(client)
    assert client.get(f'/p/t/{mid}?t=t.html').data == b'html &lt;b&gt;'
    assert client.get(f'/p/t/{mid}?t=t.j2').data == b'j2 &lt;b&gt;'
    plugin_dir.write('t', None, **{'templates/t.j2': 'changed {{ name }}'})
    assert client.get(f'/p/t/{mid}?t=t.j2').data == b'changed &lt;b&gt;'
    assert client.get(f'/p/t/{mid}?t=missing.html').status_code == 500


def test_ctx_addresses(plugin_dir, client):
    plugin_dir.write('t', '''
        def page(post, ctx):
            return {'url': ctx.url(), 'static': ctx.static_url('x.css'), 'names': [c.name for c in ctx.plugins()],
                    'defines': [c.defines('page') for c in ctx.plugins()]}
    ''')
    plugin_dir.write('a', 'X = 1\n')
    mid = text_post(client)
    assert client.get(f'/p/t/{mid}').get_json() == {
        'url': f'/p/t/{mid}', 'static': '/p/t/static/x.css', 'names': ['a', 't'], 'defines': [False, True]}
    slug, _ = new_board(client)
    bid = text_post(client, f'/b/{slug}')
    assert client.get(f'/b/{slug}/p/t/{bid}').get_json()['url'] == f'/b/{slug}/p/t/{bid}'


def test_ctx_call_runs_another_plugins_hook_and_a_failure_is_none(plugin_dir, client, capsys):
    plugin_dir.write('asker', '''
        def page(post, ctx):
            return {c.name: c.call('answer') for c in ctx.plugins()}
    ''')
    plugin_dir.write('good', 'def answer(post, ctx):\n    return [post.id, ctx.name]\n')
    plugin_dir.write('bad', 'def answer(post, ctx):\n    raise RuntimeError("no")\n')
    mid = text_post(client)
    for _ in range(2):
        assert client.get(f'/p/asker/{mid}').get_json() == {'asker': None, 'bad': None, 'good': [mid, 'good']}
    assert capsys.readouterr().out.count('Traceback') == 1


def test_plugin_static_never_leaves_its_folder(plugin_dir, client):
    plugin_dir.write('t', 'X = 1\n', **{'static/a.css': 'p { color: red }'})
    r = client.get('/p/t/static/a.css')
    assert r.status_code == 200 and r.data == b'p { color: red }'
    assert r.mimetype == 'text/css' and r.headers['X-Content-Type-Options'] == 'nosniff'
    for path in ('/p/t/static/../plugin.py', '/p/t/static/%2e%2e/plugin.py', '/p/t/static/..%2f..%2fapp.py',
                 '/p/t/static/..%2f..%2f.wpaste_secret', '/p/t/static//etc/passwd', '/p/t/static/a\\..\\plugin.py',
                 '/p/t/static/%2fetc%2fpasswd'):
        assert client.get(path, follow_redirects=True).status_code == 404, path
    assert client.get('/p/nope/static/a.css').status_code == 404
    plugin_dir.disable('t')
    assert client.get('/p/t/static/a.css').status_code == 404


def test_the_post_view(plugin_dir, client):
    plugin_dir.write('t', '''
        SEEN = []
        def page(post, ctx):
            SEEN.append(post)
            return 'ok'
    ''')
    slug, _ = new_board(client)
    prefix = f'/b/{slug}'
    tid = text_post(client, prefix, 'some text')
    upload(client, 'file', b'\x00\x01bytes', 'data.bin', prefix=prefix)
    fid = messages(client, prefix)[0]['id']
    for mid in (tid, fid):
        assert client.get(f'{prefix}/p/t/{mid}').status_code == 200
    text, file = wpaste.plugins.take().plugins['t'].module.SEEN
    assert (text.id, text.board, text.type, text.filename) == (tid, slug, 'text', f'{tid}.txt')
    assert (file.id, file.board, file.type, file.filename) == (fid, slug, 'file', 'data.bin')
    assert isinstance(text.timestamp, int) and abs(text.timestamp - time.time()) < 60
    assert (text.size, file.size) == (9, 7)
    assert (text.url, file.url) == (f'{prefix}/text/{tid}', f'{prefix}/file/{fid}')
    assert (text.text(), file.text()) == ('some text', None)
    with file.open() as f:
        assert f.read() == b'\x00\x01bytes'
    with pytest.raises(dataclasses.FrozenInstanceError):
        text.id = 'other'
    pid = text_post(client, text='on the public board')
    assert client.get(f'/p/t/{pid}').status_code == 200
    public = wpaste.plugins.take().plugins['t'].module.SEEN[-1]
    assert (public.id, public.board, public.url, public.text()) == (pid, None, f'/text/{pid}', 'on the public board')


def test_the_door_never_reaches_a_file_outside_the_boards_folder(plugin_dir, tmp_path, client):
    """A row whose path leads out of the board's folder (a hand-edited or damaged index) is a 404 before any page or
    action runs, and gives no buttons."""
    path = door_plugin(plugin_dir, tmp_path)
    plugin_dir.write('b', "def buttons(post, ctx):\n    return [{'label': 'B', 'kind': 'page'}]\n")
    outside = tmp_path / 'outside.txt'
    outside.write_text('secret')
    mid = text_post(client)
    row = wpaste.mainIndex[mid]
    wpaste.mainIndex[mid] = [row[1], str(outside), row[3], row[4]]
    assert client.get(f'/p/t/{mid}').status_code == 404
    assert client.post(f'/p/t/{mid}').status_code == 404
    assert count(path) == 0
    assert messages(client)[0]['buttons'] == []


def test_post_text_from_an_action_stores_a_paste_and_moves_the_clock(plugin_dir, client):
    plugin_dir.write('t', '''
        from flask import request
        def action(post, ctx):
            return {'id': ctx.post_text(f're {post.id}: ' + request.form['value'])}
    ''')
    mid = text_post(client, text='Deploy now?')
    before = client.get('/last-update').get_json()['last_update']
    new = client.post(f'/p/t/{mid}', data={'value': 'Deploy now'}).get_json()['id']
    listed = {m['id']: m for m in messages(client)}
    assert listed[new]['content'] == f're {mid}: Deploy now'
    assert listed[new]['filename'] == f'{new}.txt' and listed[new]['type'] == 'text'
    assert client.get('/last-update').get_json()['last_update'] > before
    plugin_dir.write('t', '''
        from flask import request
        def action(post, ctx):
            return {'id': ctx.post_text(request.form['value'])}
    ''')
    assert client.post(f'/p/t/{mid}', data={'value': '   '}).get_json() == {'id': None}
    assert len(messages(client)) == 2


def test_post_text_on_a_named_board_stores_on_that_board(plugin_dir, client):
    plugin_dir.write('t', '''
        def action(post, ctx):
            return {'id': ctx.post_text(f're {post.id}')}
    ''')
    slug, _ = new_board(client, 'append')
    prefix = f'/b/{slug}'
    mid = text_post(client, prefix)
    public_before = messages(client)
    before = client.get(f'{prefix}/last-update').get_json()['last_update']
    new = wpaste.app.test_client().post(f'{prefix}/p/t/{mid}').get_json()['id']     # a visitor who may post
    assert {m['id']: m['content'] for m in messages(client, prefix)} == {mid: 'hello', new: f're {mid}'}
    assert messages(client) == public_before
    assert client.get(f'{prefix}/last-update').get_json()['last_update'] > before


def test_post_text_outside_an_action_is_refused(plugin_dir, client):
    plugin_dir.write('t', 'def page(post, ctx):\n    return ctx.post_text("sneaky")\n')
    mid = text_post(client)
    assert client.get(f'/p/t/{mid}').status_code == 500
    assert [m['id'] for m in messages(client)] == [mid]


def test_send_post_is_the_core_sending(plugin_dir, client):
    plugin_dir.write('t', '''
        from flask import request
        def page(post, ctx):
            return ctx.send_post(request.args['mime'])
    ''')
    upload(client, 'file', b'%PDF-1.4\n%%EOF', 'doc.pdf')
    mid = messages(client)[0]['id']
    r = client.get(f'/p/t/{mid}?mime=application/pdf')
    assert r.mimetype == 'application/pdf' and r.headers['Content-Disposition'].startswith('inline')
    assert 'Content-Security-Policy' not in r.headers and r.headers['X-Content-Type-Options'] == 'nosniff'
    r = client.get(f'/p/t/{mid}?mime=text/javascript')
    assert r.mimetype == 'text/plain' and r.headers['Content-Security-Policy'] == 'sandbox'


# --- buttons in /messages -----------------------------------------------------------
PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 64


def test_every_message_has_buttons_empty_without_plugins(plugin_dir, client):
    text_post(client)
    upload(client, 'image', PNG, 'p.png')
    upload(client, 'file', b'data', 'f.bin')
    listed = messages(client)
    assert len(listed) == 3 and all(m['buttons'] == [] for m in listed)


def test_buttons_come_in_plugin_name_order_with_their_shape_checked(plugin_dir, client):
    plugin_dir.write('b', '''
        def buttons(post, ctx):
            return ({'label': 'B', 'kind': 'page', 'value': post.id},)
    ''')
    plugin_dir.write('a', '''
        def buttons(post, ctx):
            return [{'label': 'One', 'kind': 'page'}, {'label': '', 'kind': 'page'}, {'label': 5, 'kind': 'page'},
                    {'label': 'X', 'kind': 'link'}, {'label': 'V', 'kind': 'action', 'value': 3}, 'junk',
                    {'label': 'Two', 'kind': 'action', 'value': 'v', 'extra': 1}, {'kind': 'page'},
                    {'label': 'L', 'kind': ['page']}]
    ''')
    mid = text_post(client)
    assert messages(client)[0]['buttons'] == [
        {'plugin': 'a', 'label': 'One', 'kind': 'page', 'value': None},
        {'plugin': 'a', 'label': 'Two', 'kind': 'action', 'value': 'v'},
        {'plugin': 'b', 'label': 'B', 'kind': 'page', 'value': mid},
    ]


ODD_RETURNS = '''
class RaisingGet(dict):
    def get(self, key, default=None):
        raise RuntimeError('no get')

class RaisingIter(list):
    def __iter__(self):
        raise RuntimeError('no iter')

class RaisingEq(str):
    def __eq__(self, other):
        raise RuntimeError('no eq')
    __hash__ = str.__hash__
'''


@pytest.mark.parametrize('returned, buttons', [
    ('None', []),
    ("{'label': 'x', 'kind': 'page'}", []),
    ("(b for b in [{'label': 'x', 'kind': 'page'}])", []),
    ("[{'label': '\\ud800', 'kind': 'page'}]", [{'plugin': 't', 'label': '\ud800', 'kind': 'page', 'value': None}]),
    ("'a string'", []),
    ('42', []),
    ("[{'label': 'ok', 'kind': 'page'}, RaisingGet(label='x', kind='page')]", []),
    ("RaisingIter([{'label': 'x', 'kind': 'page'}])", []),
    ("[{'label': 'x', 'kind': RaisingEq('page')}]", []),
])
def test_the_list_answers_whatever_a_plugin_returns(plugin_dir, client, returned, buttons):
    """Whatever comes back, /messages answers, the other plugins keep their buttons, and a return that raises while it
    is read costs this plugin's buttons on that post, as a raising hook does."""
    plugin_dir.write('t', ODD_RETURNS + f'def buttons(post, ctx):\n    return {returned}\n')
    plugin_dir.write('u', "def buttons(post, ctx):\n    return [{'label': 'U', 'kind': 'page'}]\n")
    text_post(client)
    r = client.get('/messages')
    assert r.status_code == 200
    [message] = json.loads(r.data)['messages']
    assert message['buttons'] == buttons + [{'plugin': 'u', 'label': 'U', 'kind': 'page', 'value': None}]


def test_a_plugin_whose_buttons_raise_gives_none_and_is_logged_once_per_load(plugin_dir, client, capsys):
    plugin_dir.write('bad', 'def buttons(post, ctx):\n    raise RuntimeError("x")\n')
    plugin_dir.write('good', "def buttons(post, ctx):\n    return [{'label': 'G', 'kind': 'page'}]\n")
    text_post(client)
    text_post(client)
    for _ in range(2):
        assert [[b['plugin'] for b in m['buttons']] for m in messages(client)] == [['good'], ['good']]
    assert capsys.readouterr().out.count('Traceback') == 1
    plugin_dir.write('bad', 'def buttons(post, ctx):\n    raise RuntimeError("y")\n')
    messages(client)
    messages(client)
    assert capsys.readouterr().out.count('Traceback') == 1


def test_action_buttons_are_hidden_from_a_visitor_who_may_not_post(plugin_dir, client):
    plugin_dir.write('t', '''
        def buttons(post, ctx):
            return [{'label': 'Look', 'kind': 'page'}, {'label': 'Reply', 'kind': 'action', 'value': 'yes'}]
    ''')
    kinds = lambda listed: [b['kind'] for b in listed[0]['buttons']]
    for perm, anon_kinds in (('read', ['page']), ('append', ['page', 'action'])):
        slug, _ = new_board(client, perm)
        text_post(client, f'/b/{slug}')
        assert kinds(messages(wpaste.app.test_client(), f'/b/{slug}')) == anon_kinds
        assert kinds(messages(client, f'/b/{slug}')) == ['page', 'action']
    text_post(client)
    assert kinds(messages(wpaste.app.test_client())) == ['page', 'action']


def test_buttons_read_a_text_posts_text_without_reading_it_again(plugin_dir, client, monkeypatch):
    plugin_dir.write('t', '''
        def buttons(post, ctx):
            return [{'label': post.text() or post.filename, 'kind': 'page'}]
    ''')
    text_post(client, text='first')
    text_post(client, text='second')
    upload(client, 'file', b'data', 'f.bin')
    reads = []
    real = wpaste.read_text
    monkeypatch.setattr(wpaste, 'read_text', lambda path: reads.append(path) or real(path))
    assert [m['buttons'][0]['label'] for m in messages(client)] == ['f.bin', 'second', 'first']
    assert len(reads) == 2
