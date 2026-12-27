'''The server of tests/browser_check.js: the app under gunicorn, as in production, in an empty folder of its own, with
three routes more: the check itself, what tests/epub_books.py makes, and what the server was asked.
`python3 tests/browser_server.py [gunicorn's options]`, stopped with Ctrl+C; the folder goes with it. For the check alone:
it makes boards without end and lets a hostile book loose on one.'''
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='wpaste-check-') as folder:
        with open(os.path.join(folder, 'wpaste.config.json'), 'w') as f:
            f.write('{"MAX_CONTENT_LENGTH": "2MB"}')        # small, for the step that sends too much
        path = os.pathsep.join([ROOT, HERE, os.environ.get('PYTHONPATH', '')])
        sys.exit(subprocess.call([sys.executable, '-m', 'gunicorn', '-c', os.path.join(ROOT, 'gunicorn.conf.py'),
                                  *sys.argv[1:], 'browser_server:app'], cwd=folder, env={**os.environ, 'PYTHONPATH': path}))

import flask  # noqa: E402

import app as wpaste  # noqa: E402
import epub_books  # noqa: E402

app = wpaste.app
wpaste.PICTURE_MAX = 1024 * 1024        # small, for the step that sends a picture over it

# Every request since the last look, for this server or, as the browser's proxy, for any other site.
SEEN = []
flask.request_started.connect(lambda _, **__: SEEN.append(f'{flask.request.method} {flask.request.url}'), app, weak=False)


@app.get('/check')
def check():
    return flask.send_file(os.path.join(HERE, 'browser_check.js'))


@app.get('/made/<name>')
def made(name):
    given = {key: int(value) if value.isdigit() else value for key, value in flask.request.args.items()}
    return flask.Response(getattr(epub_books, name)(**given), mimetype='application/octet-stream')


@app.get('/asked')
def asked():
    seen, SEEN[:] = SEEN[:-1], []
    return seen
