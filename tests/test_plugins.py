'''The plugin interface: the host that loads plugins and swaps them live, the door every plugin page and action passes,
and the buttons plugins put on posts. Each test loads plugins of its own (the plugin_dir fixture); code a test must
observe running appends a line to a counter file under tmp_path, whose path the test writes into the plugin's source.'''
import os
import sys
import threading
import time

import jinja2
import pytest

import app as wpaste
from conftest import new_board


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
    assert list(wpaste.plugins.take().plugins) == ['a-viewer', 'z-core']
    with open(order) as f:
        assert f.read() == 'core\nviewer\n'
    [line] = reload_lines(capsys)
    assert 'p (requires q: failed)' in line and 'q (requires p: failed)' in line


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


def test_a_helper_package_imports_relatively_too(plugin_dir):
    plugin_dir.write('t', 'from .lib import inner\n', **{'lib/__init__.py': '', 'lib/inner.py': 'VALUE = 3\n'})
    assert wpaste.plugins.take().plugins['t'].module.inner.VALUE == 3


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
    load_id = wpaste.plugins.take().load_id
    plugin_dir.write('t', 'X = 2\n')
    assert client.get('/messages').status_code == 200
    assert wpaste.plugins.take().load_id > load_id


def test_a_refused_request_does_no_plugin_work(plugin_dir, client):
    slug, _ = new_board(client)                 # private
    load_id = wpaste.plugins.take().load_id
    plugin_dir.write('t', 'X = 1\n')
    stranger = wpaste.app.test_client()
    assert stranger.get(f'/b/{slug}/last-update').status_code == 401
    assert stranger.get(f'/b/{slug}/messages').status_code == 401
    assert wpaste.plugins._registry.load_id == load_id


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


def test_old_loads_leave_sys_modules(plugin_dir):
    plugin_dir.write('t', 'from . import helper\n', **{'helper.py': 'VALUE = 1\n'})
    first = wpaste.plugins.take().load_id
    assert any(m.startswith(f'_wpaste_plugin_{first}_') for m in sys.modules)
    plugin_dir.write('t', None, **{'helper.py': 'VALUE = 2\n'})
    second = wpaste.plugins.take().load_id
    assert not [m for m in sys.modules if m.startswith(f'_wpaste_plugin_{first}_')]
    assert any(m.startswith(f'_wpaste_plugin_{second}_') for m in sys.modules)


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
