'''`python app.py admin plugins`: lists the plugin folders and what is wrong with them that it can see without importing
anything, and turns plugins on and off by editing plugins.disabled. Each test runs the command in a copy of the app
folder, as the deploy would, with `-B` so the folder listings compare clean.'''
import io
import contextlib
import os
import shutil
import stat
import subprocess
import sys
import textwrap
import threading

import app as wpaste
from conftest import ROOT

NAME_NOTE = 'not a plugin name (a-z, 0-9, - and _, starting with a letter or digit)'
REQUIRES_NOTE = 'ValueError: REQUIRES is not a list of plugin names set at the top level'


def last_line(appdir):
    return (f"Plugin folders in {appdir / 'plugins'}, turned off in {appdir / 'plugins.disabled'}. Whether each "
            f"plugin loaded is in the server's log: one line per reload.")


def make_app(tmp_path, plugins, disabled=None):
    '''An app folder holding app.py, boards.py and plugins/<name>/plugin.py for each name (no plugin.py when its source
    is None); plugins.disabled holds `disabled` as given.'''
    appdir = tmp_path / 'wpaste'
    appdir.mkdir()
    for name in ('app.py', 'boards.py'):
        shutil.copy(os.path.join(ROOT, name), appdir)
    (appdir / 'plugins').mkdir()
    for name, source in plugins.items():
        folder = appdir / 'plugins' / name
        folder.mkdir()
        if source is not None:
            (folder / 'plugin.py').write_text(textwrap.dedent(source))
    if disabled is not None:
        (appdir / 'plugins.disabled').write_text(disabled)
    return appdir


def admin_plugins(appdir, *args, cwd=None, shell_first=None):
    '''Run the command; `shell_first` is a shell command run before it in the same process (a ulimit).'''
    command = [sys.executable, '-B', str(appdir / 'app.py'), 'admin', 'plugins', *args]
    if shell_first:
        command = ['sh', '-c', f'{shell_first} && exec "$@"', 'sh', *command]
    return subprocess.run(command, cwd=cwd or appdir, capture_output=True, text=True,
                          umask=0o077)       # the unit's UMask: the file must still be 0644


def test_admin_plugins_lists_every_folder_on_or_off_with_what_is_wrong(tmp_path):
    appdir = make_app(tmp_path, {
        'preview': 'X = 1\n',
        'pdf': "REQUIRES = ['preview']\n",
        'off-one': '',
        'Bad.Name': '',
        '.staging': '',
        '_lib': '',
        '__pycache__': None,
        'empty': None,
        'needs-ghost': "REQUIRES = ['ghost']\n",
        'needs-off': "REQUIRES = ('off-one',)\n",
        'computed': 'def make():\n    return []\nREQUIRES = make()\n',
        'added-to': "REQUIRES = []\nREQUIRES += ['preview']\n",
        'cycle-a': "REQUIRES = ['cycle-b']\n",
        'cycle-b': "REQUIRES = ['cycle-a']\n",
        'on-cycle': "REQUIRES = ['cycle-a']\n",
        'chain': "REQUIRES = ['needs-ghost']\n",
        'needs-computed': "REQUIRES = ['computed']\n",
    }, disabled='off-one\ngone\n')
    r = admin_plugins(appdir)
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [
        f'Bad.Name\t-\t{NAME_NOTE}',
        'added-to\ton',            # changed as it runs: only the import shows it, in the server's log
        'chain\ton\trequires needs-ghost: left out',
        f'computed\ton\t{REQUIRES_NOTE}',
        'cycle-a\ton\trequires cycle-b: a cycle',
        'cycle-b\ton\trequires cycle-a: a cycle',
        'empty\t-\tno plugin.py',
        'needs-computed\ton\trequires computed: failed',
        'needs-ghost\ton\trequires ghost: missing',
        'needs-off\ton\trequires off-one: off',
        'off-one\toff',
        'on-cycle\ton\trequires cycle-a: left out',
        'pdf\ton',
        'preview\ton',
        'gone\t-\tlisted in plugins.disabled, but no such plugin folder',
        last_line(appdir),
    ]
    assert admin_plugins(appdir, 'list').stdout == r.stdout


def test_admin_plugins_and_the_server_say_the_same_of_each_plugin(tmp_path):
    """One answer to "will this plugin load, and if not why": for every reason that shows without an import, the
    listing's note for a plugin is the reason the server's log line gives, a bad folder name too. A requirer named
    before its requirement (a-viewer) loads after it."""
    appdir = make_app(tmp_path, {
        'base': 'X = 1\n', 'viewer': "REQUIRES = ['base']\n", 'a-viewer': "REQUIRES = ['base']\n", 'Bad.Name': '',
        'off-one': '', 'needs-off': "REQUIRES = ['off-one']\n",
        'ghosted': "REQUIRES = ['ghost']\n", 'chain': "REQUIRES = ['ghosted']\n", 'empty': None,
        'needs-empty': "REQUIRES = ['empty']\n", 'p': "REQUIRES = ['q']\n", 'q': "REQUIRES = ['p']\n",
        'r': "REQUIRES = ['p']\n", 'unread': 'def (\n', 'needs-unread': "REQUIRES = ['unread']\n",
        'computed': 'REQUIRES = list()\n',
    }, disabled='off-one\n')
    listed = {}
    for line in admin_plugins(appdir).stdout.splitlines()[:-1]:
        name, state, *note = line.split('\t')
        listed[name] = (state, note[0] if note else None)
    host = wpaste.PluginHost(str(appdir / 'plugins'), str(appdir / 'plugins.disabled'), on_swap=lambda: None)
    with contextlib.redirect_stdout(io.StringIO()) as out:
        loaded = host.take().plugins
    assert set(loaded) == {name for name, (state, note) in listed.items() if state == 'on' and note is None}
    assert {'a-viewer', 'viewer'} <= set(loaded)
    skipped = out.getvalue().strip().split('; skipped ', 1)[1]
    for name, (state, note) in listed.items():
        if state == 'off':
            assert f'{name} (off)' in skipped, name
        elif note is not None:
            assert f'{name} ({note})' in skipped, name


def test_admin_plugins_reports_a_plugin_py_that_does_not_parse(tmp_path):
    appdir = make_app(tmp_path, {'broken': 'def (\n'})
    lines = admin_plugins(appdir).stdout.splitlines()
    assert lines[0].startswith('broken\ton\tSyntaxError: ') and lines[0].endswith(' (plugin.py line 1)')


def test_admin_plugins_says_what_turning_an_off_plugin_on_would_give(tmp_path, capsys):
    """An off plugin's line says what turning it on alone would give, and it is what the server says once it is on."""
    appdir = make_app(tmp_path, {
        'base': 'X = 1\n', 'off-ok': "REQUIRES = ['base']\n", 'off-broken': 'def (\n',
        'off-ghost': "REQUIRES = ['ghost']\n", 'off-needs-off': "REQUIRES = ['off-ok']\n",
    }, disabled='off-ok\noff-broken\noff-ghost\noff-needs-off\n')
    lines = admin_plugins(appdir).stdout.splitlines()
    assert lines[:-1] == [
        'base\ton',
        'off-broken\toff\tif turned on: SyntaxError: invalid syntax (plugin.py line 1)',
        'off-ghost\toff\tif turned on: requires ghost: missing',
        'off-needs-off\toff\tif turned on: requires off-ok: off',
        'off-ok\toff',
    ]
    disabled = {'off-ok', 'off-broken', 'off-ghost', 'off-needs-off'}
    for line in lines[1:-1]:
        name, _, *note = line.split('\t')
        path = tmp_path / f'disabled-{name}'
        wpaste.write_disabled(str(path), disabled - {name})
        host = wpaste.PluginHost(str(appdir / 'plugins'), str(path), on_swap=lambda: None)
        loaded = host.take().plugins
        said = capsys.readouterr().out
        if note:
            assert f"{name} ({note[0].removeprefix('if turned on: ')})" in said, name
        else:
            assert name in loaded


def test_admin_plugins_says_when_the_file_cannot_be_written(tmp_path):
    """A write that fails (here a file size limit of 0, which stops root too) changes nothing, says why and names the
    file, and leaves no temporary file behind."""
    appdir = make_app(tmp_path, {'pdf': ''}, disabled='')
    before = set(os.listdir(appdir))
    r = admin_plugins(appdir, 'disable', 'pdf', shell_first='ulimit -f 0')
    assert (r.returncode, r.stdout) == (1, '')
    assert r.stderr.startswith(f'{appdir / "plugins.disabled"} could not be written: ') and 'File too large' in r.stderr
    assert (appdir / 'plugins.disabled').read_text() == '' and set(os.listdir(appdir)) == before


def test_admin_plugins_opens_no_store_and_imports_no_plugin(tmp_path):
    marker = tmp_path / 'marker'
    appdir = make_app(tmp_path, {'preview': f'open({str(marker)!r}, "w").write("imported")\n'})
    before = set(os.listdir(appdir))
    assert admin_plugins(appdir).returncode == 0
    assert admin_plugins(appdir, 'disable', 'preview').returncode == 0
    assert not marker.exists()
    assert set(os.listdir(appdir)) == before | {'plugins.disabled'}
    assert os.listdir(appdir / 'plugins' / 'preview') == ['plugin.py']


def test_admin_plugins_disable_and_enable_edit_the_file(tmp_path):
    appdir = make_app(tmp_path, {'preview': '', 'pdf': "REQUIRES = ['preview']\n"})
    before = set(os.listdir(appdir))
    disabled = appdir / 'plugins.disabled'
    r = admin_plugins(appdir, 'disable', 'pdf')
    assert (r.returncode, r.stdout) == (
        0, f'pdf is now off in {disabled}; a running server picks it up at its next board poll, list or plugin '
           'request.\n')
    assert disabled.read_text() == 'pdf\n'
    assert stat.S_IMODE(disabled.stat().st_mode) == 0o644
    assert set(os.listdir(appdir)) == before | {'plugins.disabled'}

    r = admin_plugins(appdir, 'disable', 'pdf')
    assert (r.returncode, r.stdout) == (0, f'pdf is already off in {disabled}\n')

    elsewhere = tmp_path / 'elsewhere'
    elsewhere.mkdir()
    with open(disabled) as old:         # the server never reads half a file: a new file replaces the old by a rename
        r = admin_plugins(appdir, 'enable', 'pdf', cwd=elsewhere)
        assert old.read() == 'pdf\n'
    assert (r.returncode, r.stdout) == (
        0, f'pdf is now on in {disabled}; a running server picks it up at its next board poll, list or plugin '
           'request.\n')
    assert disabled.read_text() == ''
    assert list(elsewhere.iterdir()) == []
    assert set(os.listdir(appdir)) == before | {'plugins.disabled'}
    r = admin_plugins(appdir, 'enable', 'pdf')
    assert (r.returncode, r.stdout) == (0, f'pdf is already on in {disabled}\n')


def test_admin_plugins_refuses_a_name_that_is_no_plugin_folder_but_enable_clears_a_listed_one(tmp_path):
    '''A name that isn't a plugin folder is an error, except that `enable` also clears a name plugins.disabled lists
    with no folder (what `list` reports as listed with no folder).'''
    appdir = make_app(tmp_path, {'pdf': '', 'Bad.Name': '', 'empty': None}, disabled='gone\n')
    disabled = appdir / 'plugins.disabled'
    for name in ('ghost', 'Bad.Name', 'empty'):
        r = admin_plugins(appdir, 'disable', name)
        assert r.returncode == 1
        assert r.stderr == (f'No plugin folder named {name} in {appdir / "plugins"}; admin plugins lists them.\n')
        assert disabled.read_text() == 'gone\n'
    r = admin_plugins(appdir, 'enable', 'ghost')
    assert r.returncode == 1 and 'ghost' in r.stderr
    r = admin_plugins(appdir, 'enable', 'gone')
    assert r.returncode == 0, r.stderr
    assert disabled.read_text() == ''


def test_admin_plugins_reads_a_hand_edited_file(tmp_path):
    appdir = make_app(tmp_path, {'pdf': ''}, disabled='\n  pdf  \r\nghost\n\n')
    assert admin_plugins(appdir).stdout.splitlines() == [
        'pdf\toff',
        'ghost\t-\tlisted in plugins.disabled, but no such plugin folder',
        last_line(appdir),
    ]


def test_admin_plugins_reports_an_unreadable_file(tmp_path):
    appdir = make_app(tmp_path, {'pdf': ''})
    (appdir / 'plugins.disabled').mkdir()       # unreadable as a file for any user, root too
    for args in ((), ('disable', 'pdf')):
        r = admin_plugins(appdir, *args)
        assert r.returncode == 1
        assert r.stderr.startswith(f'{appdir / "plugins.disabled"} is unreadable: ') and r.stdout == ''


def test_admin_plugins_acts_on_the_file_beside_the_app_py_it_runs_and_names_it(tmp_path):
    """The command works on the plugins.disabled in the folder of the app.py it is run as (a link's folder, not the
    real file's), and names that file, so an operator who ran the wrong copy sees which file changed."""
    appdir = make_app(tmp_path, {'pdf': ''})
    linked = tmp_path / 'linked'
    linked.mkdir()
    (linked / 'app.py').symlink_to(appdir / 'app.py')
    (linked / 'boards.py').symlink_to(appdir / 'boards.py')
    r = admin_plugins(linked, 'disable', 'pdf', cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith(f'pdf is now off in {linked / "plugins.disabled"};')
    assert (linked / 'plugins.disabled').read_text() == 'pdf\n' and not (appdir / 'plugins.disabled').exists()


def test_write_disabled_puts_the_new_list_on_disk_before_the_rename(tmp_path, monkeypatch):
    """A crash right after the rename must find the new list, not an empty file (which would turn every plugin on): the
    whole list is in the file when it is synced (flushed first), and the sync comes before the rename; the same for the
    cookie key's file. Only this thread's calls count: a TSVZ writer thread may sync its own files meanwhile."""
    calls, me = [], threading.get_ident()
    real_fsync, real_replace = os.fsync, os.replace

    def fsync(fd):
        if threading.get_ident() == me:
            calls.append(('fsync', os.fstat(fd).st_size))
        return real_fsync(fd)

    def replace(source, target):
        if threading.get_ident() == me:
            calls.append(('replace',))
        return real_replace(source, target)

    monkeypatch.setattr(os, 'fsync', fsync)
    monkeypatch.setattr(os, 'replace', replace)
    wpaste.write_disabled(str(tmp_path / 'plugins.disabled'), {'pdf', 'preview'})
    assert calls == [('fsync', len('pdf\npreview\n')), ('replace',)]
    calls.clear()
    wpaste._persist_secret(str(tmp_path / '.wpaste_secret'), 'key')
    assert calls == [('fsync', len('key')), ('replace',)]


def test_admin_plugins_names_go_through_the_terminal_rule(tmp_path):
    appdir = make_app(tmp_path, {'bad\x1bname': ''})
    assert admin_plugins(appdir).stdout.splitlines()[0] == f'bad_name\t-\t{NAME_NOTE}'
