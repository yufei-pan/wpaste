'''The plugin interface: the host that loads plugins and swaps them live, the door every plugin page and action passes,
and the buttons plugins put on posts. Each test loads plugins of its own (the plugin_dir fixture); code a test must
observe running appends a line to a counter file under tmp_path, whose path the test writes into the plugin's source.'''
import dataclasses
import gc
import importlib.util
import json
import os
import py_compile
import sys
import threading
import time
import types
import weakref

import jinja2
import pytest

import app as wpaste
from conftest import WHATWG_JAVASCRIPT_TYPES, messages, new_board, upload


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
def test_only_validly_named_folders_load_in_name_order(plugin_dir, capsys):
    """A folder whose name is no plugin name is never loaded: one starting with . or _ (a plugin being copied in, a
    shared helper folder) is passed over in silence, and one holding a capital letter is named in the log, as the
    listing names it."""
    for name in ('b-c', 'a', '.new', '_lib', 'Bad'):
        plugin_dir.write(name, 'X = 1\n')
    assert list(wpaste.plugins.take().plugins) == ['a', 'b-c']
    assert reload_lines(capsys) == [
        f'plugins: loaded a, b-c; skipped Bad (not a plugin name ({wpaste.PLUGIN_NAME_RULE}))']


@pytest.mark.parametrize('source, reason', [
    ('def (\n', 'SyntaxError'),
    ('raise RuntimeError("x")\n', 'RuntimeError: x'),
    ('import sys; sys.exit(1)\n', 'SystemExit: 1'),
    ('raise KeyboardInterrupt("x")\n', 'KeyboardInterrupt: x'),
    ('raise GeneratorExit("x")\n', 'GeneratorExit: x'),
])
def test_a_plugin_that_fails_to_import_is_left_out_and_the_others_load(plugin_dir, capsys, source, reason):
    """Whatever an import raises (a BaseException too), the plugin is left out with the reason and the others load."""
    plugin_dir.write('good', 'X = 1\n')
    plugin_dir.write('broken', source)
    assert list(wpaste.plugins.take().plugins) == ['good']
    [line] = reload_lines(capsys)
    assert line.startswith('plugins: loaded good; skipped broken (')
    assert reason in line and 'plugin.py line 1' in line


def test_an_import_error_is_one_log_line_whatever_its_message_holds(plugin_dir, capsys):
    plugin_dir.write('broken', 'raise RuntimeError("two\\nlines\\r\\x1b[2J")\n')
    wpaste.plugins.take()
    assert capsys.readouterr().out == (
        'plugins: loaded (none); skipped broken (RuntimeError: two_lines__[2J (plugin.py line 1))\n')


def test_a_syntax_error_that_names_no_place_is_reported_without_one(plugin_dir, capsys):
    """A NUL byte in plugin.py is a SyntaxError that names no file and no line: the log says so, with no "? line
    None"."""
    plugin_dir.write('nul', 'X = 1\x00\n')
    wpaste.plugins.take()
    assert reload_lines(capsys) == [
        'plugins: loaded (none); skipped nul (SyntaxError: source code string cannot contain null bytes)']


def test_an_error_in_a_helper_is_reported_at_the_helpers_line(plugin_dir, capsys):
    plugin_dir.write('t', 'from . import helper\n', **{'helper.py': 'X = 1\nraise RuntimeError("in the helper")\n'})
    assert wpaste.plugins.take().plugins == {}
    assert reload_lines(capsys) == ['plugins: loaded (none); skipped t (RuntimeError: in the helper (helper.py line 2))']


def test_a_missing_off_or_failed_requirement_leaves_the_plugin_out_unimported(plugin_dir, tmp_path, capsys):
    """A requirement's own fate shows in one word: missing, off, failed (its import, or its plugin.py can't be read),
    or left out (for a reason of its own, down a chain)."""
    counts = {}
    for name, req in (('on-ghost', 'ghost'), ('on-base', 'base'), ('on-bad', 'bad'), ('on-unread', 'unread'),
                      ('on-on-ghost', 'on-ghost'), ('on-on-bad', 'on-bad')):
        counts[name], count_line = counter(tmp_path, name)
        plugin_dir.write(name, f'REQUIRES = [{req!r}]\n' + count_line)
    plugin_dir.write('base', 'X = 1\n')
    plugin_dir.write('bad', 'raise RuntimeError("no")\n')
    plugin_dir.write('unread', 'def (\n')
    plugin_dir.disable('base')
    assert list(wpaste.plugins.take().plugins) == []
    assert [count(path) for path in counts.values()] == [0] * 6
    [line] = reload_lines(capsys)
    for part in ('on-ghost (requires ghost: missing)', 'on-base (requires base: off)',
                 'on-bad (requires bad: failed)', 'on-unread (requires unread: failed)', 'base (off)',
                 'on-on-ghost (requires on-ghost: left out)', 'on-on-bad (requires on-bad: left out)'):
        assert part in line


def test_a_requirement_whose_folder_has_no_plugin_py_is_missing(plugin_dir, capsys):
    plugin_dir.write('t', "REQUIRES = ['empty']\n")
    os.mkdir(os.path.join(plugin_dir.path, 'empty'))
    assert wpaste.plugins.take().plugins == {}
    assert reload_lines(capsys) == ['plugins: loaded (none); skipped empty (no plugin.py), t (requires empty: missing)']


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
                 'r (requires p: left out)'):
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
    'REQUIRES = ["base", 5]\n',
    'REQUIRES = "base"\n',
])
def test_a_top_level_requires_that_is_no_literal_list_leaves_the_plugin_out_unimported(plugin_dir, tmp_path, capsys,
                                                                                       requires):
    """REQUIRES is read from the source, never run, so the server knows what to load first: a top-level REQUIRES that
    isn't a literal list (or tuple) of plugin names is refused before anything is imported."""
    path, count_line = counter(tmp_path, 'imports')
    plugin_dir.write('base', 'X = 1\n')
    plugin_dir.write('t', requires + count_line)
    assert list(wpaste.plugins.take().plugins) == ['base']
    assert count(path) == 0
    [line] = reload_lines(capsys)
    assert line == f'plugins: loaded base; skipped t (ValueError: {wpaste.REQUIRES_RULE})'


@pytest.mark.parametrize('requires', [
    'REQUIRES = []\nREQUIRES += ["base"]\n',
    'REQUIRES = []\nREQUIRES.append("base")\n',
    'REQUIRES = []\nREQUIRES[:] = ["base"]\n',
    'REQUIRES = []\nglobals()["REQUIRES"] = ["base"]\n',
    'if True:\n    REQUIRES = ["base"]\n',
    'try:\n    REQUIRES = ["base"]\nexcept Exception:\n    pass\n',
    'REQUIRES = ["base"]\nfrom os import sep as REQUIRES\n',
    'REQUIRES, OTHER = ["base"], 1\n',
    'from .other import *\n',
])
def test_a_requires_changed_as_the_plugin_runs_leaves_it_out(plugin_dir, tmp_path, capsys, requires):
    """What the module holds once imported must be what the source said at the top level: a REQUIRES changed in any
    way the reader can't see leaves the plugin out, never loaded with requirements it lacks."""
    path, count_line = counter(tmp_path, 'imports')
    plugin_dir.write('base', 'X = 1\n')
    plugin_dir.write('t', requires + count_line, **{'other.py': 'REQUIRES = ["base"]\n'})
    assert list(wpaste.plugins.take().plugins) == ['base']
    assert count(path) == 1
    [line] = reload_lines(capsys)
    assert line == f'plugins: loaded base; skipped t (ValueError: {wpaste.REQUIRES_CHANGED})'


@pytest.mark.parametrize('requires', [
    'REQUIRES = ["base"]\n',
    'REQUIRES = ("base",)\n',
    'REQUIRES: list = ["base"]\n',
    'REQUIRES = ["base"]\ndel REQUIRES\n',
    'REQUIRES = []\nREQUIRES = ["base"]\n',
])
def test_a_requires_the_import_leaves_as_written_or_deletes_loads(plugin_dir, requires):
    """What the module holds once imported is what the source said at the top level, or the import deleted the name:
    the plugin loads, with the requirements the source gave."""
    plugin_dir.write('base', 'X = 1\n')
    plugin_dir.write('t', requires)
    registry = wpaste.plugins.take()
    assert list(registry.plugins) == ['base', 't'] and registry.plugins['t'].requires == ('base',)


ODD_EXCEPTIONS = '''
class Odd(Exception):
    def __str__(self):
        raise KeyboardInterrupt('no message')
class Unprintable:
    def __format__(self, spec):
        raise SystemExit('no text')
class OddSyntax(SyntaxError):
    lineno = property(lambda self: 1 / 0)
'''


@pytest.mark.parametrize('raised, reason', [
    ('Odd()', 'Odd: (its message could not be read) (plugin.py line 10)'),
    ('SyntaxError("bad", (Unprintable(), 1, 1, "x"))', 'SyntaxError: bad (line 1)'),
    ('SyntaxError(Unprintable())', 'an exception that could not be described'),
    ('OddSyntax("bad")', 'an exception that could not be described'),
])
def test_an_import_error_that_fails_to_describe_itself_is_still_reported(plugin_dir, capsys, raised, reason):
    """The exception is the plugin's own object: a message, a file name or a line number that raises when read still
    leaves the plugin out with a line in the log, and the others load."""
    plugin_dir.write('good', 'X = 1\n')
    plugin_dir.write('broken', ODD_EXCEPTIONS + f'raise {raised}\n')
    assert list(wpaste.plugins.take().plugins) == ['good']
    [line] = reload_lines(capsys)
    assert line == f'plugins: loaded good; skipped broken ({reason})'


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
    """Every file of a plugin counts (a data file it reads at import too), but those in its own top-level static/ and
    templates/ (read fresh on every use), in __pycache__, those whose name, or a folder's, starts with a dot (vim's
    swap file), and those named #...# (Emacs' autosave). Every plugin folder's name counts (not one starting with `.`
    or `_`, which is no plugin folder: neither its name nor its files), a bad one's too, but not its files: it never
    loads."""
    folder = plugin_dir.write('t', 'X = 1\n', **{
        'helper.py': 'Y = 1\n', 'data.json': '{}', 'lib/static/x.py': '', 'lib/templates/y.txt': '',
        'static/a.css': '', 'templates/t.html': '', '.git/HEAD': '', '__pycache__/x.pyc': '', 'lib/__pycache__/y': '',
        '.plugin.py.swp': 'x', 'lib/.inner.swp': 'x', '#plugin.py#': 'x', 'lib/#helper.py#': 'x'})
    plugin_dir.write('Bad', 'X = 1\n')
    plugin_dir.write('.new', 'X = 1\n', **{'data.json': '{}'})
    plugin_dir.write('_lib', 'X = 1\n', **{'helper.py': ''})
    disabled, names, files = wpaste.plugins.signature()
    assert disabled is None and names == ('Bad', 't')
    assert files == tuple((os.path.join('t', name),) + (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
                          for name in ('data.json', 'helper.py', 'plugin.py', 'lib/static/x.py', 'lib/templates/y.txt')
                          for st in [os.stat(os.path.join(folder, name))])


def test_a_folder_with_a_bad_name_reloads_so_the_log_names_it_at_once(plugin_dir, capsys):
    """A folder dropped in under a name that is no plugin name (a capital, say) reloads at once, and the log line says
    why it is left out, as the listing does; an edit inside it changes nothing (it never loads); renamed to a good
    name, it loads."""
    plugin_dir.write('a', 'X = 1\n')
    first = wpaste.plugins.take()
    capsys.readouterr()
    plugin_dir.write('Bad', 'X = 1\n')
    second = wpaste.plugins.take()
    assert second is not first
    assert reload_lines(capsys) == [
        f'plugins: loaded a; skipped Bad (not a plugin name ({wpaste.PLUGIN_NAME_RULE}))']
    plugin_dir.write('Bad', 'X = 2\n')
    assert wpaste.plugins.take() is second
    os.rename(os.path.join(plugin_dir.path, 'Bad'), os.path.join(plugin_dir.path, 'bad'))
    assert list(wpaste.plugins.take().plugins) == ['a', 'bad']


def test_a_data_file_the_plugin_reads_reloads_it_and_its_static_files_do_not(plugin_dir):
    plugin_dir.write('t', '''
        import os
        with open(os.path.join(os.path.dirname(__file__), 'words.txt')) as f:
            WORDS = f.read()
    ''', **{'words.txt': 'one', 'static/a.css': 'p {}', 'templates/t.html': 'x'})
    first = wpaste.plugins.take()
    assert first.plugins['t'].module.WORDS == 'one'
    plugin_dir.write('t', None, **{'static/a.css': 'p { color: red }', 'templates/t.html': 'y'})
    assert wpaste.plugins.take() is first
    plugin_dir.write('t', None, **{'words.txt': 'two'})
    assert wpaste.plugins.take().plugins['t'].module.WORDS == 'two'


def test_an_edit_that_keeps_size_and_mtime_still_reloads(plugin_dir, tmp_path):
    """An editor or a copy that keeps a file's size and puts its mtime back (cp -p, rsync -t, an unpacked archive) still
    changes its ctime; a replacement by a rename changes its inode too (the signature's own test,
    test_the_signature_holds_each_files_inode_size_mtime_and_ctime, pins that the inode counts)."""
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


def test_no_bytecode_is_written_in_a_plugin_folder(plugin_dir, monkeypatch):
    # The container sets PYTHONDONTWRITEBYTECODE=1, which would hide a loader that writes it.
    monkeypatch.setattr(sys, 'dont_write_bytecode', False)
    folder = plugin_dir.write('t', 'from . import helper\n', **{'helper.py': 'VALUE = 1\n'})
    assert wpaste.plugins.take().plugins['t'].module.helper.VALUE == 1
    assert [d for _, dirs, _ in os.walk(folder) for d in dirs] == []


def test_no_bytecode_is_read_from_a_plugin_folder(plugin_dir):
    """A stale .pyc that a normal loader would take (its header matches the source's mtime and size) is never run:
    the source is."""
    folder = plugin_dir.write('t', 'from . import helper\n', **{'helper.py': 'VALUE = 9\n'})
    helper = os.path.join(folder, 'helper.py')
    py_compile.compile(helper, cfile=importlib.util.cache_from_source(helper), doraise=True)
    stamp = os.stat(helper).st_mtime_ns
    with open(helper, 'w') as f:
        f.write('VALUE = 1\n')                  # the same size and, below, the same mtime: only the bytes differ
    os.utime(helper, ns=(stamp, stamp))
    spec = importlib.util.spec_from_file_location('stale_check', helper)     # a normal loader runs the .pyc
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.VALUE == 9
    assert wpaste.plugins.take().plugins['t'].module.helper.VALUE == 1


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


def test_an_unreadable_plugins_folder_serves_without_plugins(tmp_path, client, monkeypatch, capsys):
    """A plugins path that can't be listed (here a file, unreadable as a folder for any user) loads no plugin and says
    so; every route still answers."""
    path = tmp_path / 'plugins'
    path.write_text('not a folder')
    host = wpaste.PluginHost(str(path), str(tmp_path / 'plugins.disabled'), on_swap=wpaste.bump_loaded_boards)
    monkeypatch.setattr(wpaste, 'plugins', host)
    mid = text_post(client)
    assert client.get('/last-update').status_code == 200
    assert messages(client)[0]['buttons'] == []
    assert client.get(f'/p/t/{mid}').status_code == 404
    [line] = reload_lines(capsys)
    assert line.startswith(f'plugins: loaded (none); {path} unreadable (NotADirectoryError: ')


def test_a_reload_moves_the_clock_of_every_loaded_board(plugin_dir, client):
    slug, _ = new_board(client)
    named = wpaste.boards.state(slug)
    wpaste.plugins.take()
    before = (wpaste.default_board.last_update, named.last_update)
    plugin_dir.write('t', 'X = 1\n')
    wpaste.plugins.take()
    assert wpaste.default_board.last_update > before[0] and named.last_update > before[1]


def test_the_clock_moves_after_the_swap_never_before(plugin_dir, monkeypatch):
    """A poll that sees the clock move fetches the list at once: by then the new registry must be in place, or the list
    is built with the old plugins and the clock never moves for the new ones."""
    host = wpaste.plugins
    seen = []
    monkeypatch.setattr(host, 'on_swap', lambda: seen.append(host.take()))     # what a request gets as the clock moves
    plugin_dir.write('t', 'X = 1\n')
    registry = host.take()
    assert 't' in registry.plugins and seen == [registry]


def test_last_update_answers_the_clock_its_own_check_moved(plugin_dir, client):
    """/last-update is all an open page polls: a plugin change must move the clock it answers, in that same answer."""
    wpaste.plugins.take()
    first = client.get('/last-update').get_json()['last_update']
    plugin_dir.write('t', 'X = 1\n')
    answered = client.get('/last-update').get_json()['last_update']
    assert answered > first and answered == wpaste.default_board.last_update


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


def test_a_thread_that_finds_the_reload_done_once_it_holds_the_lock_loads_nothing(plugin_dir, monkeypatch, capsys):
    """Two requests see the same change; the one that gets the lock second finds the reload done and loads nothing
    again (the signature is compared again under the lock)."""
    host = wpaste.plugins
    host.take()
    plugin_dir.write('t', 'X = 1\n')
    capsys.readouterr()
    real = host._lock

    class OtherRequestFirst:
        raced = False
        def acquire(self, blocking=True):
            if not self.raced:                  # another request takes the lock and reloads first
                self.raced = True
                other = threading.Thread(target=host.take)
                other.start()
                other.join(10)
            return real.acquire(blocking)
        def release(self):
            real.release()

    monkeypatch.setattr(host, '_lock', OtherRequestFirst())
    before = host._registry.load_id
    registry = host.take()
    assert registry.load_id == before + 1 and 't' in registry.plugins
    assert reload_lines(capsys) == ['plugins: loaded t']


def test_the_recorded_signature_is_the_one_taken_before_the_load(plugin_dir, tmp_path):
    """A file that changes while the imports run (an edit landing mid-reload; simulated here by the plugin rewriting
    itself once) differs from the recorded signature, so the next check loads the new version."""
    marker = str(tmp_path / 'rewritten')
    plugin_dir.write('t', f'''
        import os
        VERSION = 1
        if not os.path.exists({marker!r}):
            open({marker!r}, 'w').close()
            with open(__file__) as f:
                source = f.read()
            with open(__file__, 'w') as f:
                f.write(source.replace('VERSION = 1', 'VERSION = 22'))
    ''')
    assert wpaste.plugins.take().plugins['t'].module.VERSION == 1
    assert wpaste.plugins.take().plugins['t'].module.VERSION == 22


def modules_of(load_id):
    return sorted(m for m in sys.modules if m.startswith(f'{wpaste.PLUGIN_PACKAGE}{load_id}_'))


def test_a_replaced_load_is_freed_once_no_request_holds_it(plugin_dir):
    """A load no request holds leaves sys.modules at the swap, and what its module holds is freed (a module's functions
    and its namespace hold each other, so only the collector frees them); one a request still holds stays whole, across
    any number of swaps, until that request lets go."""
    plugin_dir.write('t', '''
        from . import helper
        class Kept:
            pass
        KEPT = Kept()
        def page(post, ctx):
            return 'ok'
    ''', **{'helper.py': 'VALUE = 1\n'})
    held = wpaste.plugins.take()
    held_id, kept = held.load_id, weakref.ref(held.plugins['t'].module.KEPT)
    assert modules_of(held_id) == [f'_wpaste_plugin_{held_id}_0', f'_wpaste_plugin_{held_id}_0.helper']
    swapped = []
    for value in (2, 3, 4):
        plugin_dir.write('t', None, **{'helper.py': f'VALUE = {value}\n'})
        swapped.append(wpaste.plugins.take().load_id)
    assert [modules_of(load_id) != [] for load_id in swapped] == [False, False, True]     # the last is in place
    assert len(modules_of(held_id)) == 2 and kept() is not None
    gc.disable()        # so only the finalizer's own collect can free it: no automatic one may run in between
    try:
        del held
        assert modules_of(held_id) == [] and kept() is None
    finally:
        gc.enable()


def test_a_replaced_load_leaves_even_when_a_module_is_added_while_its_names_are_read(plugin_dir):
    """An import on another thread may add a module while a replaced load's finalizer reads sys.modules: it reads a
    copy of the names, so the load still leaves (a read of the dict itself raised RuntimeError there, and the load
    stayed for good). A module name whose startswith() adds a module stands in for that thread."""
    plugin_dir.write('t', 'X = 1\n')
    held = wpaste.plugins.take()
    held_id = held.load_id

    class Adding(str):
        armed = False

        def startswith(self, prefix, *args):
            if Adding.armed:                    # once, while the finalizer reads the names
                Adding.armed = False
                sys.modules['_wpaste_test_added'] = types.ModuleType('_wpaste_test_added')
            return str.startswith(self, prefix, *args)
    adding = Adding('_wpaste_test_adding')
    sys.modules[adding] = types.ModuleType(adding)
    try:
        plugin_dir.write('t', 'X = 2\n')
        assert wpaste.plugins.take() is not held
        assert modules_of(held_id) != []
        Adding.armed = True
        del held                                # the finalizer runs here
        assert not Adding.armed and '_wpaste_test_added' in sys.modules
        assert modules_of(held_id) == []
    finally:
        sys.modules.pop(adding, None)
        sys.modules.pop('_wpaste_test_added', None)


def test_a_request_holding_a_replaced_load_can_still_import_its_helpers(plugin_dir):
    """A helper imported inside a function, by a request that took the registry before two swaps, still imports: its
    load stays whole while the request holds it. It is read from disk when it is first imported, so it is the newest
    (the README asks for helpers imported at the top of plugin.py)."""
    plugin_dir.write('t', '''
        def page(post, ctx):
            from . import helper
            return helper.VALUE
    ''', **{'helper.py': 'VALUE = 1\n'})
    held = wpaste.plugins.take()
    for value in (2, 3):
        plugin_dir.write('t', None, **{'helper.py': f'VALUE = {value}\n'})
        assert wpaste.plugins.take() is not held
    assert held.plugins['t'].hooks['page'](None, None) == 3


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
    assert client.get(f'/p/t/{public_id}').data == b'page ok'        # the plugin answers a live post on its board
    assert count(path) == 1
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
    assert count(path) == 1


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


@pytest.mark.parametrize('body', ['raise RuntimeError("x")', 'import sys; sys.exit(3)', 'raise KeyboardInterrupt',
                                  'raise GeneratorExit', 'return 42'])
def test_any_other_failure_answers_500_and_the_server_goes_on(plugin_dir, client, capsys, body):
    plugin_dir.write('t', f'def page(post, ctx):\n    {body}\ndef action(post, ctx):\n    {body}\n')
    plugin_dir.write('u', 'def page(post, ctx):\n    return "fine"\n')
    mid = text_post(client)
    for _ in range(3):
        r = client.get(f'/p/t/{mid}')
        assert r.status_code == 500 and r.headers['X-Content-Type-Options'] == 'nosniff'
        assert client.post(f'/p/t/{mid}').status_code == 500
    out = capsys.readouterr().out
    # Each kind of failure is logged once in a load, as a failing `buttons` is: any visitor can repeat the request.
    assert out.count('Traceback') == 2
    assert 'plugin t: page failed' in out and 'plugin t: action failed' in out
    assert client.get(f'/p/u/{mid}').data == b'fine'
    plugin_dir.write('t', None, **{'other.py': ''})         # a reload logs the next failure again
    assert client.get(f'/p/t/{mid}').status_code == 500
    assert capsys.readouterr().out.count('Traceback') == 1


def test_a_failure_is_logged_through_the_terminal_rule(plugin_dir, client, capsys):
    """An exception's message may hold a visitor's file name: its control characters never reach the log raw."""
    plugin_dir.write('t', '''
        def page(post, ctx):
            raise RuntimeError('name \\x1b[2J\\u202eevil\\x07')
    ''')
    mid = text_post(client)
    assert client.get(f'/p/t/{mid}').status_code == 500
    out = capsys.readouterr().out
    assert 'RuntimeError: name _[2J_evil_' in out and '\x1b' not in out and '\u202e' not in out
    assert '\n' in out.strip()             # the traceback keeps its lines


def test_an_action_that_returns_nothing_answers_204_and_a_page_that_does_500(plugin_dir, client):
    """An action that stores with post_text and returns nothing has done its work: 204, so the page takes it as done
    and a second tap isn't invited by "Action failed". A page that returns nothing has no answer to show: a 500."""
    plugin_dir.write('t', '''
        def action(post, ctx):
            ctx.post_text('stored once')
        def page(post, ctx):
            pass
    ''')
    mid = text_post(client)
    r = client.post(f'/p/t/{mid}')
    assert r.status_code == 204 and r.data == b'' and r.headers['X-Content-Type-Options'] == 'nosniff'
    assert [m['content'] for m in messages(client)] == ['stored once', 'hello']
    assert client.get(f'/p/t/{mid}').status_code == 500


STREAM_PLUGIN = '''
from flask import Response, request
def page(post, ctx):
    which = request.args['which']
    def body():
        if which == 'early':
            raise RuntimeError('before the first chunk')
        yield 'one '
        if which == 'late':
            raise RuntimeError('after the first chunk')
        yield 'two'
    return Response(body(), mimetype='text/plain')
'''


def test_a_body_the_plugin_generates_is_read_inside_the_guard(plugin_dir, client, capsys):
    """What a generated body raises, before or after its first chunk, is the plugin's failure: a 500 with the door's
    headers, each printed once per load (two lines that raise are two failures), never an error escaping the request
    or a cut-off 200."""
    plugin_dir.write('t', STREAM_PLUGIN)
    mid = text_post(client)
    r = client.get(f'/p/t/{mid}?which=ok')
    assert r.status_code == 200 and r.data == b'one two'
    for which in ('early', 'late', 'early', 'late'):
        r = client.get(f'/p/t/{mid}?which={which}')
        assert r.status_code == 500 and r.headers['X-Content-Type-Options'] == 'nosniff', which
    out = capsys.readouterr().out
    assert out.count('Traceback') == 2 and 'before the first chunk' in out and 'after the first chunk' in out


@pytest.mark.parametrize('how', ['generated', 'list'])
@pytest.mark.parametrize('items', ['5', 'None', '{}', "'one ', 5"])
def test_a_body_item_that_is_not_text_is_the_plugins_500(plugin_dir, client, capsys, how, items):
    """Werkzeug reads a body's items, and sums their lengths, only as the answer goes out: an item that is no text or
    bytes (a number, None, a dict) failed after the guard (gunicorn's bare 500, or a 200 cut off, and a traceback per
    request). The door joins the body inside the guard, so it is the plugin's 500, printed once per load; a good body
    goes out whole, with its Content-Length."""
    body = f'(item for item in [{items}])' if how == 'generated' else f'[{items}]'
    plugin_dir.write('t', f'''
        from flask import Response, request
        def page(post, ctx):
            if request.args.get('good'):
                return Response((item for item in ['one ', b'two']), mimetype='text/plain')
            return Response({body}, mimetype='text/plain')
    ''')
    mid = text_post(client)
    for _ in range(2):
        r = client.get(f'/p/t/{mid}')
        assert r.status_code == 500 and r.headers['X-Content-Type-Options'] == 'nosniff'
    out = capsys.readouterr().out
    assert out.count('Traceback') == 1 and 'plugin t: page failed' in out and 'TypeError' in out
    r = client.get(f'/p/t/{mid}?good=1')
    assert r.status_code == 200 and r.data == b'one two' and r.headers['Content-Length'] == '7'


def test_an_http_error_a_generated_body_raises_is_its_answer(plugin_dir, client, capsys):
    """abort() inside a generated body is the plugin's answer, as abort() in the hook is, never a 500."""
    plugin_dir.write('t', '''
        from flask import Response, abort
        def page(post, ctx):
            def body():
                yield 'half '
                abort(410)
            return Response(body(), mimetype='text/plain')
    ''')
    mid = text_post(client)
    r = client.get(f'/p/t/{mid}')
    assert r.status_code == 410 and b'half' not in r.data
    assert r.headers['X-Content-Type-Options'] == 'nosniff'
    assert r.headers['Content-Security-Policy'] == wpaste.DEFAULT_PLUGIN_CSP
    assert 'Traceback' not in capsys.readouterr().out


HEADER_PLUGIN = '''
from flask import Response, request
def page(post, ctx):
    case = request.args['case']
    if case == 'dash':
        return 'x', 200, {'Content-Security-Policy': "default-src 'self' \\u2013 img-src data:"}
    if case == 'esc':
        return 'x', 200, {'X-Note': 'a\\x1b[2Jb'}
    if case == 'name':
        return 'x', 200, {'Content Security Policy': "default-src 'none'"}
    if case == 'type':
        return ctx.send_post('text/pl\\u20acin')
    if case in ('1000', '99'):
        return 'x', int(case)
    if case == 'reason':
        return 'x', '200 Fine \\u2013 really'
    if case == 'reason-del':
        return 'x', '200 Fine\\x7freally'
    if case == 'del':
        return 'x', 200, {'X-Note': 'a\\x7fb'}
    if case == 'vt':
        return 'x', 200, {'X-Note': 'a\\x0bb'}
    if case == 'u100':
        return 'x', 200, {'X-Note': 'a\\u0100b'}
    if case == 'latin1':
        return 'x', 200, {'X-Note': 'caf\\u00e9'}
    if case == 'iri':
        return Response('x', 302, {'Location': '/b/\\u6587'})
'''


@pytest.mark.parametrize('case', ['dash', 'esc', 'name', 'type', '1000', '99', 'reason', 'reason-del', 'del', 'vt',
                                  'u100'])
def test_a_status_or_header_gunicorn_refuses_is_the_plugins_500(plugin_dir, client, capsys, case):
    """gunicorn answers a status or a header it refuses (an en dash or a curly quote pasted into a policy, an escape
    character, DEL or a vertical tab, U+0100, the first character past Latin-1, a header name with spaces, a type with
    a euro sign given to send_post, a status of 1000 or 99, DEL in a reason) with a bare 500 of its own that names no
    plugin; the test client sends them all, and Flask's own server all but those past Latin-1. The door checks them
    against gunicorn's rules, so each is the plugin's 500, printed once per load, naming the header, not its value."""
    plugin_dir.write('t', HEADER_PLUGIN)
    mid = text_post(client)
    for _ in range(2):
        r = client.get(f'/p/t/{mid}', query_string={'case': case})
        assert r.status_code == 500 and r.headers['X-Content-Type-Options'] == 'nosniff'
    out = capsys.readouterr().out
    assert out.count('Traceback') == 1 and 'plugin t: page failed' in out and 'gunicorn' in out
    assert 'img-src' not in out and '[2J' not in out


def test_the_door_checks_by_the_installed_gunicorns_own_rules():
    """SENDABLE_* are copies of the patterns gunicorn's wsgi module checks a response by (gunicorn is not pinned): an
    upgrade that changes what it sends fails here, not as a bare 500 under the real server. The token pattern is
    written differently, so it is compared by what it matches, over every code point."""
    from gunicorn.http import wsgi
    assert wpaste.SENDABLE_STATUS.pattern == wsgi.STATUS_RE.pattern
    assert wpaste.SENDABLE_HEADER_VALUE.pattern == wsgi.HEADER_VALUE_RE.pattern
    every = ''.join(map(chr, range(sys.maxunicode + 1)))
    assert ''.join(wpaste.SENDABLE_HEADER_NAME.findall(every)) == ''.join(wsgi.TOKEN_RE.findall(every))


def test_each_kind_of_failure_of_a_hook_is_logged_once_per_load(plugin_dir, client, capsys):
    """A failure is printed once per plugin, hook, exception type and the lines its traceback runs through in a load:
    a hook that fails on every post prints one traceback, and a different failure of the same hook still prints its
    own (it was once per hook, so after a first failure every other went silent). The message is no part of it: it may
    differ on every post, and two failures that differ only there print once."""
    plugin_dir.write('t', '''
        from flask import request
        def page(post, ctx):
            how = request.args['how']
            if how == 'value':
                raise ValueError('names ' + request.args['name'])
            if how == 'key':
                raise KeyError(how)
            if how == 'none':
                return None
            if how == 'status':
                return 'x', 1000
            return 'x', 200, {'X-Note': 'a\\x1bb'}
    ''')
    mid = text_post(client)
    for how, name in (('value', 'first.pdf'), ('value', 'second.pdf'), ('key', ''), ('none', ''), ('status', ''),
                      ('header', ''), ('key', ''), ('none', ''), ('status', ''), ('header', '')):
        assert client.get(f'/p/t/{mid}', query_string={'how': how, 'name': name}).status_code == 500
    out = capsys.readouterr().out
    assert out.count('Traceback') == 5 and out.count('plugin t: page failed') == 5
    assert 'names first.pdf' in out and 'second.pdf' not in out
    assert "KeyError: 'key'" in out and 'TypeError' in out and "status '1000" in out and "header 'X-Note'" in out


def test_one_line_that_raises_two_types_is_two_kinds(plugin_dir, client, capsys):
    """The exception's type is part of the kind: one plugin line that fails two ways (a JSON list has no key, a JSON
    object lacks it) prints once for each type, with the same lines in both tracebacks."""
    plugin_dir.write('t', '''
        import json
        from flask import request
        def page(post, ctx):
            doc = json.loads(request.args['doc'])
            return {'read': doc['read']}
    ''')
    mid = text_post(client)
    for doc in ('[1]', '{}', '[2]', '{}'):
        assert client.get(f'/p/t/{mid}', query_string={'doc': doc}).status_code == 500
    out = capsys.readouterr().out
    assert out.count('Traceback') == 2
    assert 'TypeError' in out and 'KeyError' in out
    assert out.count("return {'read': doc['read']}") == 2


def test_two_lines_that_reach_one_raise_in_a_library_are_two_kinds(plugin_dir, client, capsys):
    """A library raises from its own line whichever line of the plugin called it, so the kind is every line the
    traceback runs through, not only the last: two calls that fail in json's one raise (two documents that aren't
    JSON, read in two places) print once each, and neither prints again, whatever the documents held."""
    plugin_dir.write('t', '''
        import json
        from flask import request
        def page(post, ctx):
            if request.args['where'] == 'one':
                return json.loads(request.args['doc'])
            return {'read': json.loads(request.args['doc'])}
    ''')
    mid = text_post(client)
    for where, doc in (('one', 'first'), ('two', 'second'), ('one', 'third'), ('two', 'fourth')):
        assert client.get(f'/p/t/{mid}', query_string={'where': where, 'doc': doc}).status_code == 500
    out = capsys.readouterr().out
    assert out.count('Traceback') == 2 and out.count('JSONDecodeError: Expecting value') == 2
    assert out.count("return json.loads(request.args['doc'])") == 1
    assert out.count("return {'read': json.loads(request.args['doc'])}") == 1


def test_one_helper_reached_from_two_plugin_lines_is_two_kinds(plugin_dir, client, capsys):
    """Every line the traceback runs through is in the kind, not only the innermost of the plugin's: a helper of the
    plugin's raises from its one line (here through json's) whichever line called it, and only the calling line tells
    the two failures apart."""
    plugin_dir.write('t', '''
        import json
        from flask import request
        def helper(doc):
            return json.loads(doc)
        def page(post, ctx):
            if request.args['where'] == 'one':
                return helper(request.args['doc'])
            return {'read': helper(request.args['doc'])}
    ''')
    mid = text_post(client)
    for where, doc in (('one', 'first'), ('two', 'second'), ('one', 'third'), ('two', 'fourth')):
        assert client.get(f'/p/t/{mid}', query_string={'where': where, 'doc': doc}).status_code == 500
    out = capsys.readouterr().out
    assert out.count('Traceback') == 2
    assert out.count("return helper(request.args['doc'])") == 1
    assert out.count("return {'read': helper(request.args['doc'])}") == 1


def test_a_line_the_traceback_runs_through_again_counts_once(plugin_dir, client, capsys):
    """The kind keeps each line of the traceback once, in order: a recursion as deep as a visitor asks runs its own
    line again on each level, and every depth a kind of its own would print a traceback for each depth up to the
    recursion limit, on every line that can raise."""
    plugin_dir.write('t', '''
        from flask import request
        def down(n):
            if n:
                return down(n - 1)
            raise ValueError('at the bottom')
        def page(post, ctx):
            return down(int(request.args['depth']))
    ''')
    mid = text_post(client)
    for depth in range(1, 51):
        assert client.get(f'/p/t/{mid}', query_string={'depth': depth}).status_code == 500
    out = capsys.readouterr().out
    assert out.count('Traceback') == 1 and out.count('return down(n - 1)') == 1


def test_the_doors_refusals_of_a_status_a_header_name_and_a_header_value_are_three_kinds(plugin_dir, client, capsys):
    """The door refuses a status, a header's name and a header's value from three lines, so from one line of a plugin
    they are three kinds. What it refused is no part of the kind (a header's name, like its value and a status, may be
    a visitor's text, and every one a kind of its own would print once per visitor's request again): a second header
    refused for its value, or for its name, prints nothing, nor does a second status, whatever they held."""
    plugin_dir.write('t', '''
        from flask import request
        def page(post, ctx):
            return 'x', request.args['status'], {request.args['name']: request.args['value']}
    ''')
    mid = text_post(client)
    for status, name, value in (('200 OK', 'X-One', 'a\x1b1'), ('200 OK', 'X-Two', 'a\x1b2'), ('200 OK', 'X c', 'ok'),
                                ('200 OK', 'X d', 'ok'), ('200 Fine \u2013 e', 'X-Ok', 'ok'),
                                ('200 Fine \u2013 f', 'X-Ok', 'ok'), ('200 OK', 'X-One', 'a\x1b3')):
        r = client.get(f'/p/t/{mid}', query_string={'status': status, 'name': name, 'value': value})
        assert r.status_code == 500, (status, name, value)
    out = capsys.readouterr().out
    assert out.count('Traceback') == 3
    assert out.count("Unsendable: header 'X-One' holds") == 1 and "'X-Two'" not in out
    assert out.count("Unsendable: header 'X c' has a name") == 1 and "'X d'" not in out
    assert out.count("Unsendable: status '200 Fine \u2013 e'") == 1 and "Fine \u2013 f" not in out


def test_what_gunicorn_sends_passes_the_door(plugin_dir, client):
    """A header value of Latin-1 (U+00E9) is one gunicorn sends, and a Location that is an IRI is checked as it goes
    out: Werkzeug turns it into a URI only then."""
    plugin_dir.write('t', HEADER_PLUGIN)
    mid = text_post(client)
    r = client.get(f'/p/t/{mid}', query_string={'case': 'latin1'})
    assert r.status_code == 200 and r.headers['X-Note'] == 'caf\u00e9'
    r = client.get(f'/p/t/{mid}', query_string={'case': 'iri'})
    assert r.status_code == 302 and r.headers['Location'] == '/b/%E6%96%87'


def test_every_answer_of_an_action_moves_the_boards_clock(plugin_dir, client):
    """An action that ran moves its board's clock, whatever it answered and whatever it stored: it may change what a
    post's buttons are (a toggle only the plugin knows), or store and then fail or redirect, and a poll's clock moves
    whenever anything in the answer it guards changes, so the page that tapped it, and every other open page of the
    board, draws the change. A request refused before the action runs (no permission, no such plugin, a plugin with
    no action, a post that is gone), and a page, move nothing. The plugin here stores nothing the core sees (post_text
    moves the clock by itself), so only the door can move it."""
    plugin_dir.write('t', '''
        from flask import abort, redirect, request
        def action(post, ctx):
            code = request.form['code']
            if code == 'none':
                return None
            if code == 'raise':
                raise RuntimeError('no')
            if code == '303':
                return redirect('/', 303)
            if int(code) >= 400:
                abort(int(code))
            return 'done', int(code)
        def page(post, ctx):
            return 'seen'
    ''')
    plugin_dir.write('p', 'def page(post, ctx):\n    return "page only"\n')
    slug, _ = new_board(client, 'read')          # the client may post there; a visitor may only read
    for prefix, state in (('', wpaste.default_board), (f'/b/{slug}', wpaste.boards.state(slug))):
        gone = text_post(client, prefix, 'gone')
        assert client.post(f'{prefix}/delete/{gone}').get_json()['success']
        mid = text_post(client, prefix)
        for code, status in (('none', 204), ('200', 200), ('202', 202), ('303', 303), ('404', 404), ('raise', 500)):
            before = state.last_update
            assert client.post(f'{prefix}/p/t/{mid}', data={'code': code}).status_code == status
            assert state.last_update > before, code
            assert client.get(f'{prefix}/last-update').get_json()['last_update'] == state.last_update
        before = state.last_update
        assert client.get(f'{prefix}/p/t/{mid}').data == b'seen' and state.last_update == before
        assert client.post(f'{prefix}/p/none/{mid}', data={'code': '200'}).status_code == 404
        assert client.post(f'{prefix}/p/p/{mid}', data={'code': '200'}).status_code == 405
        assert client.post(f'{prefix}/p/t/{gone}', data={'code': '200'}).status_code == 404
        assert state.last_update == before
    before = wpaste.boards.state(slug).last_update
    assert wpaste.app.test_client().post(f'/b/{slug}/p/t/{mid}', data={'code': '200'}).status_code == 401
    assert wpaste.boards.state(slug).last_update == before


def test_an_actions_clock_moves_after_its_work_never_before(plugin_dir, client):
    """The door moves the clock once the action has run: moved before it, a poll that read the clock while the action
    was still storing would fetch a list without the change, and the clock would not move again after it, so no open
    page would draw the change. The action answers with the clock as it stood when its work was done: the clock as the
    tap found it (it did not move before), and the clock moves after."""
    plugin_dir.write('t', '''
        import app
        def action(post, ctx):
            return str(app.default_board.last_update)
    ''')
    mid = text_post(client)                     # the plugin loaded: no reload moves the clock during the requests
    for _ in range(2):
        before = wpaste.default_board.last_update
        assert int(client.post(f'/p/t/{mid}').data) == before
        assert wpaste.default_board.last_update > before


def test_a_file_from_send_post_stays_a_stream(plugin_dir, client, monkeypatch):
    """Only a body the plugin generates is read whole at the door: a post's file from send_post goes out as a stream
    (with ranges), never read into memory first."""
    plugin_dir.write('t', 'def page(post, ctx):\n    return ctx.send_post()\n')
    upload(client, 'file', b'x' * (1 << 20), 'big.bin')
    mid = messages(client)[0]['id']
    seen = []
    real = wpaste.finish_plugin_answer
    monkeypatch.setattr(wpaste, 'finish_plugin_answer', lambda response: seen.append(
        (response.direct_passthrough, response.is_sequence)) or real(response))
    r = client.get(f'/p/t/{mid}')
    assert r.status_code == 200 and r.data == b'x' * (1 << 20)
    assert seen == [(True, False)]
    r = client.get(f'/p/t/{mid}', headers={'Range': 'bytes=0-3'})
    assert r.status_code == 206 and r.data == b'xxxx'
    assert seen == [(True, False), (True, False)]


@pytest.mark.parametrize('mime', [*WHATWG_JAVASCRIPT_TYPES, 'TEXT/JavaScript',
                                  ' text/javascript ; charset=utf-8'])
def test_a_plugin_answer_never_goes_out_as_javascript(plugin_dir, client, mime):
    """`script-src 'self'` covers every plugin address too: a page that sends what a visitor uploaded under a response
    of its own still goes out as text/plain, as a post's bytes do. A plugin's static files are its own code and keep
    their type."""
    plugin_dir.write('t', '''
        from flask import Response, request
        def page(post, ctx):
            return Response(post.text(), headers={'Content-Type': request.args['mime']})
    ''', **{'static/x.js': 'alert(1)'})
    mid = text_post(client, text='alert(1)')
    r = client.get(f'/p/t/{mid}', query_string={'mime': mime})
    assert r.status_code == 200 and r.mimetype == 'text/plain' and r.data == b'alert(1)'
    assert r.headers['X-Content-Type-Options'] == 'nosniff'
    assert client.get('/p/t/static/x.js').mimetype == 'text/javascript'


def test_a_failure_whose_log_line_cannot_be_written_still_answers(plugin_dir, client, monkeypatch):
    """guarded() lets out nothing its failure callback raises either: with the log unwritable (stdout a broken pipe),
    a failing buttons hook still costs only its buttons and a failing page still answers 500 through the door."""
    plugin_dir.write('bad', '''
        def buttons(post, ctx):
            raise RuntimeError('no buttons')
        def page(post, ctx):
            raise RuntimeError('no page')
    ''')
    plugin_dir.write('good', "def buttons(post, ctx):\n    return [{'label': 'G', 'kind': 'page'}]\n")
    mid = text_post(client)
    wpaste.plugins.take()

    def broken(*args, **kwargs):
        raise BrokenPipeError('stdout is gone')
    monkeypatch.setattr(wpaste, 'print', broken)
    assert [b['plugin'] for b in messages(client)[0]['buttons']] == ['good']
    r = client.get(f'/p/bad/{mid}')
    assert r.status_code == 500 and r.headers['X-Content-Type-Options'] == 'nosniff'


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


def test_render_takes_a_variable_named_like_its_own_arguments_but_not_self(plugin_dir, client, capsys):
    """`template` and `vars` reach the template; `self` is Jinja's own name for the template, so a variable of that
    name would be hidden behind it: render refuses it, saying why, rather than draw the wrong page."""
    plugin_dir.write('t', '''
        from flask import request
        def page(post, ctx):
            if 'self' in request.args:
                return ctx.render('t.html', self='s')
            return ctx.render('t.html', template='t', vars='v')
    ''', **{'templates/t.html': '{{ template }} {{ vars }}'})
    mid = text_post(client)
    assert client.get(f'/p/t/{mid}').data == b't v'
    assert client.get(f'/p/t/{mid}?self=1').status_code == 500
    assert "a variable can't be named 'self'" in capsys.readouterr().out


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
    plugin_dir.write('exits', 'def answer(post, ctx):\n    raise SystemExit(1)\n')
    plugin_dir.write('stops', 'def answer(post, ctx):\n    raise KeyboardInterrupt\n')
    mid = text_post(client)
    for _ in range(2):
        assert client.get(f'/p/asker/{mid}').get_json() == {'asker': None, 'bad': None, 'exits': None,
                                                            'good': [mid, 'good'], 'stops': None}
    assert capsys.readouterr().out.count('Traceback') == 3


ODD_MODULE = '''
def __getattr__(name):
    raise {error}(name)
'''


@pytest.mark.parametrize('error', ['KeyError', 'SystemExit', 'KeyboardInterrupt'])
def test_a_module_that_raises_on_any_attribute_costs_nothing_but_itself(plugin_dir, client, capsys, error):
    """A plugin's functions are read once, at load, from the module's own namespace: nothing a module does when asked
    for an attribute (a module-level __getattr__) runs during a request, so the list, the door and the other plugins
    answer as if it had no hooks."""
    plugin_dir.write('odd', ODD_MODULE.format(error=error))
    plugin_dir.write('asker', '''
        def page(post, ctx):
            return {c.name: [c.defines('preview'), c.call('preview')] for c in ctx.plugins()}
    ''')
    plugin_dir.write('z', "def buttons(post, ctx):\n    return [{'label': 'Z', 'kind': 'page'}]\n")
    mid = text_post(client)
    assert client.get('/last-update').status_code == 200
    assert messages(client)[0]['buttons'] == [{'plugin': 'z', 'label': 'Z', 'kind': 'page', 'value': None}]
    assert client.get(f'/p/odd/{mid}').status_code == 405 and client.post(f'/p/odd/{mid}').status_code == 405
    assert client.get(f'/p/asker/{mid}').get_json() == {'asker': [False, None], 'odd': [False, None],
                                                        'z': [False, None]}
    assert 'Traceback' not in capsys.readouterr().out


def test_a_function_a_plugin_adds_after_its_import_is_no_hook(plugin_dir, client):
    """Another plugin gives buttons, so the list asks every plugin for its buttons hook: the one added late isn't."""
    plugin_dir.write('t', '''
        def page(post, ctx):
            globals()['buttons'] = lambda post, ctx: [{'label': 'Late', 'kind': 'page'}]
            return 'ok'
    ''')
    plugin_dir.write('u', "def buttons(post, ctx):\n    return [{'label': 'U', 'kind': 'page'}]\n")
    mid = text_post(client)
    assert client.get(f'/p/t/{mid}').data == b'ok'
    assert messages(client)[0]['buttons'] == [{'plugin': 'u', 'label': 'U', 'kind': 'page', 'value': None}]


def test_plugin_static_never_leaves_its_folder(plugin_dir, client, tmp_path):
    plugin_dir.write('t', 'X = 1\n', **{'static/a.css': 'p { color: red }'})
    plugin_dir.disable('other')
    (tmp_path / 'secret').write_text('three .. from static/ reach the folder that holds plugins/')
    r = client.get('/p/t/static/a.css')
    assert r.status_code == 200 and r.data == b'p { color: red }'
    assert r.mimetype == 'text/css' and r.headers['X-Content-Type-Options'] == 'nosniff'
    for path in ('/p/t/static/../plugin.py', '/p/t/static/%2e%2e/plugin.py', '/p/t/static/..%2f..%2fapp.py',
                 '/p/t/static/..%2f..%2f.wpaste_secret', '/p/t/static//etc/passwd', '/p/t/static/a\\..\\plugin.py',
                 '/p/t/static/%2fetc%2fpasswd', '/p/t/static/..%2f..%2f..%2fsecret',
                 '/p/t/static/..%2f..%2f..%2fplugins.disabled', '/p/t/static/a.css%2f..%2f..%2f..%2f..%2fsecret'):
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
    wpaste.default_board.bump()     # as every writer of an index does: the kept list is served until the clock moves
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
    assert r.mimetype == 'text/plain' and r.headers['Content-Security-Policy'] == wpaste.POST_CSP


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


@pytest.mark.parametrize('raised', ['SystemExit(1)', 'KeyboardInterrupt()', 'GeneratorExit()'])
def test_a_buttons_hook_raising_any_base_exception_gives_none(plugin_dir, client, capsys, raised):
    plugin_dir.write('bad', f'def buttons(post, ctx):\n    raise {raised}\n')
    plugin_dir.write('good', "def buttons(post, ctx):\n    return [{'label': 'G', 'kind': 'page'}]\n")
    text_post(client)
    assert [b['plugin'] for b in messages(client)[0]['buttons']] == ['good']
    assert 'plugin bad: buttons failed' in capsys.readouterr().out


def test_a_buttons_hook_may_not_post(plugin_dir, client, capsys):
    """buttons runs for every reader of the list, a reader with read permission only too: it may not write."""
    plugin_dir.write('t', '''
        def buttons(post, ctx):
            ctx.post_text('written by a list build')
            return [{'label': 'T', 'kind': 'page'}]
    ''')
    mid = text_post(client)
    listed = messages(client)
    assert [m['id'] for m in listed] == [mid] and listed[0]['buttons'] == []
    assert 'post_text is for an action only' in capsys.readouterr().out


def test_a_list_is_built_with_one_registry_throughout(plugin_dir, client):
    """A plugin change that lands while a list is being built (here the buttons hook edits its plugin's folder on
    every call) never mixes two versions in one answer: the next list has the new one."""
    folder = plugin_dir.write('t', '''
        import os
        def buttons(post, ctx):
            with open(os.path.join(os.path.dirname(__file__), 'edits.txt'), 'a') as f:
                f.write('x')
            return [{'label': __name__, 'kind': 'page'}]
    ''', **{'edits.txt': ''})
    for text in ('one', 'two', 'three'):
        text_post(client, text=text)
    labels = {m['buttons'][0]['label'] for m in messages(client)}
    assert len(labels) == 1
    assert {m['buttons'][0]['label'] for m in messages(client)} != labels
    assert os.path.getsize(os.path.join(folder, 'edits.txt')) > 0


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
