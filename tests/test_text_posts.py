'''Text files sent in the `text` field keep their name; reserved board names.'''
import builtins
import io
import os
import re
import time
from datetime import datetime

import pytest

import app as wpaste
from boards import canonical_slug
from conftest import messages, new_board


def post_text(client, *parts, prefix=''):
    '''POST one request with a `text` part per (bytes, filename).'''
    files = [(io.BytesIO(data), name) for data, name in parts]
    r = client.post(f'{prefix}/message', data={'text': files})
    assert r.status_code == 200, r.get_data(as_text=True)
    return messages(client, prefix)


def test_text_part_keeps_name(client):
    [m] = post_text(client, (b'# Hi\n', 'notes.md'))
    assert (m['type'], m['filename'], m['content']) == ('text', 'notes.md', '# Hi\n')
    assert wpaste.mainIndex[m['id']][2].endswith(f"{m['id']}.md")


def test_text_part_without_extension_stored_as_txt(client):
    [m] = post_text(client, (b'read me\n', 'README'))
    assert (m['type'], m['filename']) == ('text', 'README')
    assert wpaste.mainIndex[m['id']][2].endswith(f"{m['id']}.txt")
    assert client.get(f"/text/{m['id']}").data == b'read me\n'


def test_several_text_parts_one_request(client):
    got = post_text(client, (b'a\n', 'a.md'), (b'b\n', 'b.py'), (b'c\n', 'c.log'))
    assert sorted((m['type'], m['filename'], m['content']) for m in got) == [
        ('text', 'a.md', 'a\n'), ('text', 'b.py', 'b\n'), ('text', 'c.log', 'c\n')]


def test_text_part_not_utf8_kept_as_file(client):
    [m] = post_text(client, (b'caf\xe9\n', 'a.txt'))
    assert (m['type'], m['filename']) == ('file', 'a.txt')
    assert client.get(m['content']).data == b'caf\xe9\n'


def test_text_part_too_big_to_inline_kept_as_file(client, monkeypatch):
    '''/messages inlines every text post; one bigger than a pasted message may
    be is kept as a file.'''
    monkeypatch.setattr(wpaste, 'TEXT_POST_MAX', 4)
    got = post_text(client, (b'1234', 'fits.md'), (b'12345', 'big.md'))
    assert sorted((m['filename'], m['type']) for m in got) == [('big.md', 'file'), ('fits.md', 'text')]


def test_text_part_on_a_private_board_needs_the_code(client):
    slug, _ = new_board(client)
    [m] = post_text(client, (b'x\n', 'x.md'), prefix=f'/b/{slug}')
    assert m['filename'] == 'x.md'
    anon = wpaste.app.test_client()
    r = anon.post(f'/b/{slug}/message', data={'text': (io.BytesIO(b'y'), 'y.md')})
    assert r.status_code == 401


def test_messages_reads_utf8_regardless_of_locale(client, monkeypatch):
    '''A server whose locale isn't UTF-8 still reads and writes text as UTF-8:
    `open` without an encoding here behaves as under a Latin-1 locale.'''
    def latin1_locale_open(file, mode='r', *args, encoding=None, **kwargs):
        if 'b' not in mode and encoding is None:
            encoding = 'latin-1'
        return builtins.open(file, mode, *args, encoding=encoding, **kwargs)
    monkeypatch.setattr(wpaste, 'open', latin1_locale_open, raising=False)
    text = 'é✓\n'
    [m] = post_text(client, (text.encode(), 'u.md'))
    assert m['content'] == text
    client.post('/message', data={'message': 'pasted é✓'})
    assert [m['content'] for m in messages(client) if m['filename'] != 'u.md'] == ['pasted é✓']


def test_main_is_reserved(client):
    assert canonical_slug('main') is None and canonical_slug('default') is None
    assert canonical_slug(' MAIN ') is None
    assert client.get('/b/main/messages').status_code == 404


def test_paste_unchanged(client):
    client.post('/message', data={'message': 'just a paste'})
    [m] = messages(client)
    assert (m['type'], m['filename'], m['content']) == ('text', f"{m['id']}.txt", 'just a paste')


# --- a POST that stores nothing says so ------------------------------------------

def test_post_that_stores_nothing_is_a_400(client):
    '''A plain `text` form value is not a file part, an empty or blank message
    and a part with no name store nothing: none of them may answer success.'''
    cases = [
        {'text': 'a form value, not a file'},
        {'message': ''},
        {'message': ' \n\t '},
        {'text': (io.BytesIO(b'nameless'), '')},
        {'file': (io.BytesIO(b'nameless'), '')},
        {},
    ]
    for data in cases:
        r = client.post('/message', data=data)
        assert r.status_code == 400, data
        assert r.get_json() == {'success': False, 'error': 'nothing to post'}, data
    assert messages(client) == []


def test_post_that_stores_something_is_still_200(client):
    r = client.post('/message', data={'message': 'x', 'text': 'ignored value'})
    assert r.status_code == 200 and r.get_json()['success'] is True
    r = client.post('/message', data={'text': 'ignored value', 'file': (io.BytesIO(b'f'), 'f.bin')})
    assert r.status_code == 200
    assert sorted(m['type'] for m in messages(client)) == ['file', 'text']


def test_nothing_to_post_on_a_private_board_still_needs_the_code_first(client):
    slug, _ = new_board(client)
    anon = wpaste.app.test_client()
    assert anon.post(f'/b/{slug}/message', data={'message': ''}).status_code == 401
    assert client.post(f'/b/{slug}/message', data={'message': ''}).status_code == 400


# --- a NUL byte means binary -----------------------------------------------------

def test_text_part_with_a_nul_byte_is_a_file(client):
    '''A NUL byte is valid UTF-8, but text never holds one: it is binary, and
    inlining it would put it in every listing.'''
    data = b'looks like text\x00but is not\n'
    [m] = post_text(client, (data, 'blob.txt'))
    assert (m['type'], m['filename']) == ('file', 'blob.txt')
    assert client.get(m['content']).data == data


# --- display strips a leading BOM, the stored bytes keep it ------------------------

def test_leading_bom_is_stripped_for_display_only(client):
    '''markdown-it doesn't strip U+FEFF, so `# Title` after a BOM would show
    literally. /messages and the curl view drop one; /text is exact.'''
    raw = b'\xef\xbb\xbf# Title\n'
    [m] = post_text(client, (raw, 'bom.md'))
    assert m['content'] == '# Title\n'
    assert client.get(f"/text/{m['id']}").data == raw
    page = client.get('/', headers={'User-Agent': 'curl/8.5'}).get_data(as_text=True)
    assert '# Title' in page and '﻿' not in page
    client.post('/message', data={'message': '﻿# Pasted'})
    assert '# Pasted' in [x['content'] for x in messages(client)]
    # only one: a second BOM is content
    [two] = [x for x in post_text(client, (b'\xef\xbb\xbf\xef\xbb\xbf2\n', 'two.md')) if x['filename'] == 'two.md']
    assert two['content'] == '﻿2\n'


# --- every text post is served as text, whatever its bytes look like ---------------

def test_text_post_is_served_as_plain_text_whatever_it_starts_with(client):
    '''filetype sniffs content: text starting %PDF-, BM or PK would be served as
    a PDF (no sandbox CSP), an image or a zip.'''
    bodies = {'a.txt': b'%PDF-1.4 but really text\n', 'b.txt': b'BM is a pair of letters\n',
              'c.txt': b'PK\x03\x04 and then words\n', 'd.html': b'<script>alert(1)</script>\n',
              'e.svg': b'<svg xmlns="http://www.w3.org/2000/svg"><script>1</script></svg>\n'}
    got = post_text(client, *[(data, name) for name, data in bodies.items()])
    assert {m['filename'] for m in got} == set(bodies)
    for m in got:
        assert m['type'] == 'text', m['filename']
        r = client.get(f"/text/{m['id']}")
        assert r.data == bodies[m['filename']]
        assert r.headers['Content-Type'] == 'text/plain; charset=utf-8', m['filename']
        assert r.headers['X-Content-Type-Options'] == 'nosniff'
        assert r.headers['Content-Security-Policy'] == wpaste.POST_CSP, m['filename']


def test_a_real_pdf_file_post_is_still_served_as_a_pdf(client):
    r = client.post('/message', data={'file': (io.BytesIO(b'%PDF-1.4\n%\xe2\xe3\xcf\xd3\n'), 'doc.pdf')})
    assert r.status_code == 200
    [m] = messages(client)
    assert m['type'] == 'file'
    r = client.get(m['content'])
    assert r.headers['Content-Type'] == 'application/pdf'
    assert 'Content-Security-Policy' not in r.headers


# --- a name with a control character is still downloadable --------------------------

# What gunicorn accepts in a response header value (gunicorn/http/wsgi.py HEADER_VALUE_RE): a download of a post
# whose Content-Disposition holds anything else is a 500.
GUNICORN_HEADER_VALUE = re.compile(r'[ \t\x21-\x7e\x80-\xff]*')


def test_a_name_with_control_characters_downloads_under_a_safe_name(client):
    '''The page can store such a name (ESC, BEL, DEL, C1, TAB); gunicorn
    refuses a Content-Disposition that holds one, so every download 500ed.
    The stored name stays as sent; only the download name is made safe.'''
    names = {'esc\x1bx.bin': 'esc_x.bin', 'bel\x07.bin': 'bel_.bin', 'del\x7f.bin': 'del_.bin',
             'c1\x85.bin': 'c1_.bin', 'tab\tx.bin': 'tab_x.bin'}
    for name in names:
        r = client.post('/message', data={'file': (io.BytesIO(b'data ' + name.encode()), name)})
        assert r.status_code == 200, name
    got = {m['filename']: m for m in messages(client)}
    assert set(got) == set(names)                         # stored and listed as sent
    for name, safe in names.items():
        r = client.get(got[name]['content'])
        assert r.status_code == 200, name
        assert r.data == b'data ' + name.encode()
        disposition = r.headers['Content-Disposition']
        assert GUNICORN_HEADER_VALUE.fullmatch(disposition), (name, disposition)
        assert f'filename={safe}' in disposition or f'filename="{safe}"' in disposition, (name, disposition)


def test_a_text_post_name_with_a_control_character_downloads_too(client):
    [m] = post_text(client, (b'# hi\n', 'bad\x1bname.md'))
    r = client.get(f"/text/{m['id']}")
    assert r.status_code == 200
    assert GUNICORN_HEADER_VALUE.fullmatch(r.headers['Content-Disposition'])


# --- a text over 64 KiB is stored as a file ----------------------------------------

KIB64 = 64 * 1024
OPEN = [{'plugin': 'preview', 'label': 'Open', 'kind': 'page', 'value': None}]


def paste(client, text, prefix=''):
    '''POST `text` as a pasted message; give the post it made.'''
    before = {m['id'] for m in messages(client, prefix)}
    r = client.post(f'{prefix}/message', data={'message': text})
    assert r.status_code == 200, r.status_code
    [m] = [m for m in messages(client, prefix) if m['id'] not in before]
    return m


def test_text_post_max_is_64k_and_the_form_still_takes_64m():
    assert wpaste.TEXT_POST_MAX == 65536
    assert wpaste.PASTE_MAX == min(wpaste.MAX_CONTENT_LENGTH, 64 * 1024**2)


def test_a_paste_up_to_64k_is_text_and_one_byte_more_is_a_file(client):
    m = paste(client, 'x' * KIB64)
    assert (m['type'], m['filename'], m['content']) == ('text', f"{m['id']}.txt", 'x' * KIB64)
    m = paste(client, 'x' * (KIB64 + 1))
    assert (m['type'], m['filename'], m['content']) == ('file', f"{m['id']}.txt", f"/file/{m['id']}")
    assert wpaste.mainIndex[m['id']][2].endswith(f"{m['id']}.txt")
    assert client.get(f"/file/{m['id']}").data == b'x' * (KIB64 + 1)


def test_a_paste_is_measured_in_utf8_bytes(client):
    assert paste(client, '中' * 21845)['type'] == 'text'          # 65,535 bytes
    m = paste(client, '中' * 21846)                                # 21,846 characters, 65,538 bytes
    assert m['type'] == 'file' and client.get(m['content']).data == ('中' * 21846).encode()


def test_a_text_part_up_to_64k_is_text_and_one_byte_more_is_a_file(client):
    got = post_text(client, (b'x' * KIB64, 'fits.md'), (b'x' * (KIB64 + 1), 'big.md'))
    assert sorted((m['filename'], m['type']) for m in got) == [('big.md', 'file'), ('fits.md', 'text')]


def test_a_megabyte_paste_is_stored_not_refused(client):
    '''Sent as the page sends it, multipart: Flask's own reading of a form refuses a field over 500 KB.'''
    r = client.post('/message', data={'message': 'z' * 1024**2}, content_type='multipart/form-data')
    assert r.status_code == 200
    [m] = messages(client)
    assert m['type'] == 'file' and client.get(m['content']).data == b'z' * 1024**2


def test_a_big_paste_on_a_named_board_is_a_file_there(client):
    slug, _ = new_board(client)
    m = paste(client, 'q' * (KIB64 + 1), prefix=f'/b/{slug}')
    assert (m['type'], m['filename'], m['content']) == ('file', f"{m['id']}.txt", f"/b/{slug}/file/{m['id']}")
    state = wpaste.boards.state(slug)
    assert state.index[m['id']][2].startswith(state.base_dir) and state.index[m['id']][2].endswith(f"{m['id']}.txt")
    assert client.get(m['content']).data == b'q' * (KIB64 + 1)
    assert messages(client) == []                    # nothing on the public board


def test_a_plugin_actions_long_text_is_stored_as_a_file(plugin_dir, client):
    plugin_dir.write('t', '''
        def action(post, ctx):
            return {'id': ctx.post_text('y' * 65537)}
    ''')
    mid = paste(client, 'a question')['id']
    new = client.post(f'/p/t/{mid}').get_json()['id']
    listed = {m['id']: m for m in messages(client)}
    assert (listed[new]['type'], listed[new]['filename']) == ('file', f'{new}.txt')
    assert client.get(f'/file/{new}').data == b'y' * 65537


def test_text_posts_stored_before_stay_text(client):
    '''A text post over 64 KiB stored before the bound came in keeps its type: nothing rewrites stored rows.'''
    folder = os.path.join(wpaste.default_board.base_dir, datetime.now().strftime('%Y-%m-%d'))
    os.makedirs(folder, exist_ok=True)
    mid = 'oldbig01'
    path = os.path.join(folder, f'{mid}.txt')
    with open(path, 'wb') as f:
        f.write(b'o' * (100 * 1024))
    wpaste.mainIndex[mid] = [str(time.time()), path, 'text', f'{mid}.txt']
    [m] = messages(client)
    assert (m['id'], m['type'], m['content']) == (mid, 'text', 'o' * (100 * 1024))


def test_the_curl_view_lists_a_big_paste_as_a_file(client):
    m = paste(client, 'w' * (KIB64 + 1))
    view = client.get('/', headers={'User-Agent': 'curl/8.5.0'}).get_data(as_text=True)
    assert re.search(rf"^\[[0-9: -]+\] {m['id']} file  http://localhost/file/{m['id']}  \({m['id']}\.txt\)$", view,
                     re.M), view
    assert 'w' * 100 not in view


def test_a_big_paste_gets_open_and_open_shows_it_as_text(plugin_dir, client):
    plugin_dir.copy_shipped('preview')
    plugin_dir.copy_shipped('text')
    text = ('2026-12-09 started 中文 ✓\n' * 3000)
    assert len(text.encode()) > KIB64
    m = paste(client, text)
    assert m['type'] == 'file' and m['buttons'] == OPEN
    r = client.get(f"/p/preview/{m['id']}")
    assert r.status_code == 200 and r.headers['Content-Type'] == 'text/plain; charset=utf-8'
    assert r.data == text.encode()


# A file post's name: at most NAME_MAX_BYTES (255) bytes of UTF-8, its extension kept (clean_name); the stored file is
# `<id><ext>` with the extension only when EXTENSION allows it.
def post_named(client, field, name, data=b'# Hi\n'):
    r = client.post('/message', data={field: (io.BytesIO(data), name)})
    assert r.status_code == 200, r.get_data(as_text=True)
    return messages(client)[0]          # newest first


@pytest.mark.parametrize('field, data', [('text', b'# Hi\n'), ('file', b'# Hi\n'), ('video', b'\0\0\0\x18ftypmp42'),
                                         ('image', b'# Hi\n')])
def test_a_long_name_is_stored_cut_with_its_extension(client, field, data):
    m = post_named(client, field, 'r' * 8000 + '.md', data)
    assert m['filename'] == 'r' * 252 + '.md'
    assert len(m['filename'].encode()) == wpaste.NAME_MAX_BYTES == 255
    assert m['type'] == {'image': 'file'}.get(field, field)         # no picture: kept as a file
    r = client.get(f"/{m['type']}/{m['id']}")
    assert r.status_code == 200 and 'r' * 252 + '.md' in r.headers['Content-Disposition']


@pytest.mark.parametrize('field', ['text', 'file'])
def test_a_name_at_the_cap_is_kept_and_one_byte_more_is_cut(client, field):
    at_cap = 'n' * 252 + '.md'
    assert post_named(client, field, at_cap)['filename'] == at_cap
    client.post('/delete_all')
    assert post_named(client, field, 'n' * 253 + '.md')['filename'] == at_cap


def test_a_multibyte_name_is_cut_between_characters(client):
    # 'a' and 83 of the 3-byte '€' are 250 bytes; one more '€' would pass the 252 left beside '.md'.
    m = post_named(client, 'file', 'a' + '€' * 100 + '.md')
    assert m['filename'] == 'a' + '€' * 83 + '.md'
    assert post_named(client, 'text', 'é' * 300)['filename'] == 'é' * 127     # 2 bytes each, no extension: 254


def test_a_name_that_is_all_extension_keeps_its_start(client):
    # A leading dot is no extension (a dot file), and an "extension" past 25 characters is part of the name.
    assert post_named(client, 'file', '.' + 'x' * 300)['filename'] == '.' + 'x' * 254
    client.post('/delete_all')
    assert post_named(client, 'file', 'a.' + 'x' * 300)['filename'] == 'a.' + 'x' * 253


@pytest.mark.parametrize('field, disk', [('file', ''), ('text', '.txt')])
def test_an_extension_too_long_for_a_file_name_is_stored_without_it(client, field, disk):
    # `<id>.` + 300 characters raised OSError (File name too long): a 500.
    m = post_named(client, field, 'a.' + 'x' * 300)
    assert wpaste.mainIndex[m['id']][2].endswith(os.sep + m['id'] + disk)
    assert client.get(f"/{m['type']}/{m['id']}").data == b'# Hi\n'


@pytest.mark.parametrize('name, disk', [
    ('a.md', '.md'), ('x.mobileprovision', '.mobileprovision'), ('p.sublime-project', '.sublime-project'),
    ('c.c++', '.c++'), ('a.sublime-workspace', '.sublime-workspace'), ('a.sarif-external-properties', '.sarif-external-properties'),
    ('a.' + 'x' * 25, '.' + 'x' * 25), ('a.' + 'x' * 26, ''), ('a.ê', ''), ('a.b c', ''), ('a.tar.gz', '.gz')])
def test_the_stored_file_takes_a_real_extension_only(client, name, disk):
    m = post_named(client, 'file', name)
    assert m['filename'] == name
    assert wpaste.mainIndex[m['id']][2].endswith(os.sep + m['id'] + disk)


@pytest.mark.parametrize('ext', ['.sublime-workspace', '.sublime-color-scheme', '.sarif-external-properties', '.' + 'x' * 25])
def test_a_long_real_extension_is_kept_in_a_cut(ext):
    # EXTENSION's 25 is the longest in the media-types list; the Sublime ones (17, 20) once lost theirs at 16.
    assert wpaste.clean_name('x' * 300 + ext) == 'x' * (255 - len(ext)) + ext
    assert wpaste.clean_name('x' * 300 + '.' + 'x' * 26) == 'x' * 255


@pytest.mark.parametrize('name, kept', [
    ('x' * 300 + '.tar.gz', '.tar.gz'), ('x' * 300 + '.d.ts', '.d.ts'), ('x' * 300 + '.user.js', '.user.js'),
    ('x' * 300 + '.a.b.md', '.b.md'),                                  # the last two parts only
    ('x' * 300 + '.tar.' + 'y' * 26, ''),                              # the last part is no extension: none kept
    ('x' * 300 + '.' + 'y' * 26 + '.gz', '.gz'),                       # the part before is none: only the last
    ('.tar.gz' + 'x' * 300, ''), ('.' + 'x' * 300 + '.gz', '.gz')])
def test_a_cut_keeps_a_compound_extension(name, kept):
    out = wpaste.clean_name(name)
    assert len(out.encode()) == wpaste.NAME_MAX_BYTES
    assert out.endswith(kept) and out.startswith(name[:1])
    assert out == name[:255 - len(kept)] + kept


def test_a_cut_keeps_one_stem_character_before_a_compound_extension():
    # The stem of `a.tar.gz` is `a`, never empty: a cut of a long stem shortens it, never the extension.
    assert wpaste.cut_extension('a.tar.gz') == '.tar.gz'
    assert wpaste.cut_extension('.tar.gz') == '.gz'                     # `.tar` is the stem: a dot file keeps its start
    assert wpaste.cut_extension('.gz') == ''
    assert wpaste.cut_extension('a..gz') == '.gz'
    assert wpaste.cut_extension('noext') == ''


def test_clean_name_counts_a_lone_surrogate_as_three_bytes():
    assert wpaste.clean_name('\ud800' * 100) == '\ud800' * 85
    assert wpaste.clean_name('a' * 300 + '\ud800.md') == 'a' * 252 + '.md'


# A name the cut meets that no path can hold. `clean_name` keeps the "extension" of such a name out of the stored file,
# so the post is stored (200), with its name as clean_name gives it, never a 500.
def post_raw_filename(client, field, filename_bytes, data=b'# Hi\n'):
    body = (b'--B\r\nContent-Disposition: form-data; name="' + field.encode() + b'"; filename="' + filename_bytes +
            b'"\r\nContent-Type: application/octet-stream\r\n\r\n' + data + b'\r\n--B--\r\n')
    return client.post('/message', data=body, content_type='multipart/form-data; boundary=B')


@pytest.mark.parametrize('field', ['text', 'file'])
def test_a_name_whose_extension_holds_a_nul_is_stored_without_it(client, field):
    name = 'x' * 300 + '.a\x00b'
    r = post_named_status(client, field, name)
    assert r.status_code == 200, r.get_data(as_text=True)
    m = messages(client)[0]
    assert m['filename'] == wpaste.clean_name(name) == name[:255]
    assert wpaste.mainIndex[m['id']][2].endswith(os.sep + m['id'] + ('.txt' if field == 'text' else ''))


@pytest.mark.parametrize('field', ['text', 'file'])
def test_a_part_named_with_a_lone_surrogates_bytes_stores_nothing_and_never_answers_500(client, field):
    # The multipart parser can't deliver a lone surrogate: the bytes of one (ED A0 80) are not valid UTF-8, and Werkzeug
    # drops the whole form, every part of it ("nothing to post", 400), so the surrogate branch of clean_name (pinned on
    # the function above) has no HTTP path today. What the test pins is that such a request is refused and stores
    # nothing, never a 500.
    r = post_raw_filename(client, field, b'x' * 300 + b'.a\xed\xa0\x80')
    assert r.status_code == 400, r.get_data(as_text=True)
    assert messages(client) == []


def test_a_picture_with_a_long_name_is_cut_and_its_file_takes_the_sniffed_extension(client):
    png = b'\x89PNG\r\n\x1a\n' + b'\x00' * 64
    m = post_named(client, 'image', 'p' * 300 + '.PNG', png)
    assert m['type'] == 'image' and m['filename'] == 'p' * 251 + '.PNG'
    assert wpaste.mainIndex[m['id']][2].endswith(os.sep + m['id'] + '.png')       # sniffed, not the name's `.PNG`


def post_named_status(client, field, name, data=b'# Hi\n'):
    return client.post('/message', data={field: (io.BytesIO(data), name)})
