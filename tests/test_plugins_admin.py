'''`python app.py admin plugins`: lists the plugin folders and what is wrong with them that it can see without importing
anything, and turns plugins on and off by editing plugins.disabled. Each test runs the command in a copy of the app
folder, as the deploy would, with `-B` so the folder listings compare clean.'''
import os
import shutil
import stat
import subprocess
import sys
import textwrap

from conftest import ROOT

NAME_NOTE = 'not a plugin name (a-z, 0-9, - and _, starting with a letter or digit)'
REQUIRES_NOTE = 'REQUIRES is not a list of plugin names set at the top level'
LAST_LINE = "Whether each plugin loaded is in the server's log: one line per reload."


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


def admin_plugins(appdir, *args, cwd=None):
    return subprocess.run([sys.executable, '-B', str(appdir / 'app.py'), 'admin', 'plugins', *args],
                          cwd=cwd or appdir, capture_output=True, text=True,
                          preexec_fn=lambda: os.umask(0o077))     # the unit's UMask: the file must still be 0644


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
    }, disabled='off-one\ngone\n')
    r = admin_plugins(appdir)
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [
        f'Bad.Name\t-\t{NAME_NOTE}',
        'added-to\ton',            # changed as it runs: only the import shows it, in the server's log
        f'computed\ton\t{REQUIRES_NOTE}',
        'empty\t-\tno plugin.py',
        'needs-ghost\ton\trequires ghost, which is no plugin folder',
        'needs-off\ton\trequires off-one, which is off',
        'off-one\toff',
        'pdf\ton',
        'preview\ton',
        'gone\t-\tlisted in plugins.disabled, but no such plugin folder',
        LAST_LINE,
    ]
    assert admin_plugins(appdir, 'list').stdout == r.stdout


def test_admin_plugins_reports_a_plugin_py_that_does_not_parse(tmp_path):
    appdir = make_app(tmp_path, {'broken': 'def (\n'})
    lines = admin_plugins(appdir).stdout.splitlines()
    assert lines[0].startswith('broken\ton\tplugin.py does not parse: ')
    assert 'line 1' in lines[0]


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
    r = admin_plugins(appdir, 'disable', 'pdf')
    assert (r.returncode, r.stdout) == (
        0, 'pdf is now off in plugins.disabled; a running server picks it up at its next request.\n')
    disabled = appdir / 'plugins.disabled'
    assert disabled.read_text() == 'pdf\n'
    assert stat.S_IMODE(disabled.stat().st_mode) == 0o644
    assert set(os.listdir(appdir)) == before | {'plugins.disabled'}

    r = admin_plugins(appdir, 'disable', 'pdf')
    assert (r.returncode, r.stdout) == (0, 'pdf is already off\n')

    elsewhere = tmp_path / 'elsewhere'
    elsewhere.mkdir()
    with open(disabled) as old:         # the server never reads half a file: a new file replaces the old by a rename
        r = admin_plugins(appdir, 'enable', 'pdf', cwd=elsewhere)
        assert old.read() == 'pdf\n'
        assert os.stat(disabled).st_ino != os.fstat(old.fileno()).st_ino
    assert (r.returncode, r.stdout) == (
        0, 'pdf is now on in plugins.disabled; a running server picks it up at its next request.\n')
    assert disabled.read_text() == ''
    assert list(elsewhere.iterdir()) == []
    assert set(os.listdir(appdir)) == before | {'plugins.disabled'}
    r = admin_plugins(appdir, 'enable', 'pdf')
    assert (r.returncode, r.stdout) == (0, 'pdf is already on\n')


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
        LAST_LINE,
    ]


def test_admin_plugins_reports_an_unreadable_file(tmp_path):
    appdir = make_app(tmp_path, {'pdf': ''})
    (appdir / 'plugins.disabled').mkdir()       # unreadable as a file for any user, root too
    for args in ((), ('disable', 'pdf')):
        r = admin_plugins(appdir, *args)
        assert r.returncode == 1
        assert 'plugins.disabled' in r.stderr and r.stdout == ''


def test_admin_plugins_names_go_through_the_terminal_rule(tmp_path):
    appdir = make_app(tmp_path, {'bad\x1bname': ''})
    assert admin_plugins(appdir).stdout.splitlines()[0] == f'bad_name\t-\t{NAME_NOTE}'
