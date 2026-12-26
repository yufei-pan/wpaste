'''What the page is made of: the clock its list carries, its static files by version, its policy, and the pieces of its
scripts that Python can run on samples (render.js's patterns, RTL_CAPABLE). What the page does with them is
tests/browser_check.js's.'''
from collections import Counter
import gzip
import hashlib
import os
import re
import shutil
import unicodedata

import flask
import pytest

import app as wpaste
from conftest import ROOT, code_lines, new_board


# --- the list starts at once ------------------------------------------------------------------------------------
def test_the_list_carries_the_boards_clock(client):
    # The first request that takes the plugins loads them and moves every board's clock (get_messages reads the clock
    # first, then takes them): warmed here, so the test holds on its own and not only after another test has loaded them.
    client.get('/last-update')
    client.post('/message', data={'message': 'one'})
    answer = client.get('/messages').get_json()
    assert answer['last_update'] == client.get('/last-update').get_json()['last_update']
    slug, _ = new_board(client)
    client.post(f'/b/{slug}/message', data={'message': 'two'})
    answer = client.get(f'/b/{slug}/messages').get_json()
    assert answer['last_update'] == client.get(f'/b/{slug}/last-update').get_json()['last_update']
    assert answer['last_update'] == wpaste.boards.state(slug).last_update


def test_the_lists_clock_is_read_before_the_list_is_built(client, monkeypatch):
    '''A post that lands while the list is built is not in it, and the clock the list carries is the one before that
    post, so the page's next poll finds the clock moved and fetches the list again (read after the build, the page
    would keep a list without the post until something else changed).'''
    client.post('/message', data={'message': 'before'})
    real = wpaste.live_rows

    def a_post_lands_meanwhile(state):
        rows = real(state)
        wpaste.store_paste(state, 'landed meanwhile')
        return rows

    monkeypatch.setattr(wpaste, 'live_rows', a_post_lands_meanwhile)
    before = wpaste.default_board.last_update
    answer = client.get('/messages').get_json()
    assert [m['content'] for m in answer['messages']] == ['before']
    assert answer['last_update'] == before
    assert client.get('/last-update').get_json()['last_update'] != answer['last_update']


def test_the_pages_help_and_compose_box_say_what_renders_on_each_kind_of_board(client):
    '''On a board anyone may post to an HTML post shows its source and Show Rendered renders it; on a private or
    read board HTML renders as it did. The page is one text for both, so the help says both and the compose box
    promises only what is true on every board: Markdown renders automatically (HTML is not named there).'''
    slug, _ = new_board(client)
    for url in ('/', f'/b/{slug}'):
        # What the browser shows: the page without its HTML comments (a bullet commented out is still in its bytes).
        page = re.sub(r'<!--.*?-->', '', client.get(url).get_data(as_text=True), flags=re.S)
        assert 'placeholder="Type or paste a message…  Markdown renders automatically."' in page
        assert page.count('<textarea ') == 1 and '<textarea id="message" name="message" dir="auto" ' in page
        assert ('renders automatically (on a board anyone may post to, HTML shows its source and '
                '<em>Show Rendered</em> renders it); hit <em>Show Raw</em> on a rendered message to see the source.') in page
        assert 'Markdown and HTML render automatically' not in page


# --- the page's static files under versioned URLs -----------------------------------------------------------------
GZ = {'Accept-Encoding': 'gzip'}
LONG = {'public', 'max-age=31536000', 'immutable'}
PAGE_FILES = ['css/style.css', 'favicon.ico', 'js/render.js', 'js/scripts.js', 'js/theme.js',
              'js/vendor/markdown-it.min.js', 'js/vendor/purify.min.js', 'js/vendor/qrcode.min.js', 'logo.png', 'logo.svg']


def static_links(client, path):
    page = client.get(path).get_data(as_text=True)
    return re.findall(r'(?:src|href)="(/static/[^"]*)"', page)


def content_version(folder, name):
    """A file's version as the page should name it, made here apart from the app's function: the first 12 hex digits
    of the SHA-256 of its bytes."""
    with open(os.path.join(folder, name), 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()[:12]


def cache_control(r):
    return {d.strip() for d in r.headers.get('Cache-Control', '').split(',') if d.strip()}


def test_the_page_names_each_of_its_static_files_by_its_content(client):
    """Every file of static/ the page links (its scripts, the stylesheet, the icons) carries ?v= and a hash of its
    content, on the default board's page and on a named board's."""
    slug, _ = new_board(client)
    folder = os.path.join(ROOT, 'static')
    for path in ('/', f'/b/{slug}'):
        links = static_links(client, path)
        assert sorted(link.split('?')[0] for link in links) == sorted('/static/' + name for name in PAGE_FILES)
        for link in links:
            name = link.split('?')[0][len('/static/'):]
            assert link == f'/static/{name}?v={content_version(folder, name)}', link
    with wpaste.app.test_request_context():
        assert flask.url_for('static', filename='nothing-here.js') == '/static/nothing-here.js'


def test_a_static_file_asked_for_by_its_version_is_kept_for_a_year(client):
    """A 200 whose bytes have the version it was asked by gets Cache-Control: public, max-age=31536000, immutable,
    and is gzipped like the other static files where it is text (a weak ETag, Vary)."""
    links = static_links(client, '/')
    assert len(links) == len(PAGE_FILES)        # the page's links were found: the loop below checks each
    for link in links:
        r = client.get(link, headers=GZ)
        assert r.status_code == 200 and cache_control(r) == LONG, link
        name = link.split('?')[0][len('/static/'):]
        if not name.endswith(('.ico', '.png')):
            assert r.headers['Content-Encoding'] == 'gzip' and r.headers['ETag'].startswith('W/"'), link
            assert 'Accept-Encoding' in r.headers['Vary'], link
        assert int(r.headers['Content-Length']) == len(r.data), link


def test_a_range_and_a_revalidation_of_a_versioned_url_are_not_kept_for_a_year(client):
    """Only a 200 is judged, by the bytes it sends: a 304 has none and a 206 only some of them, so both keep
    send_file's no-cache."""
    [link] = [link for link in static_links(client, '/') if link.startswith('/static/js/scripts.js?')]
    first = client.get(link)
    assert first.status_code == 200 and cache_control(first) == LONG
    r = client.get(link, headers={'If-None-Match': first.headers['ETag']})
    assert r.status_code == 304 and cache_control(r) == {'no-cache'}
    r = client.get(link, headers={'Range': 'bytes=0-99'})
    assert r.status_code == 206 and len(r.data) == 100 and cache_control(r) == {'no-cache'}


def test_a_static_file_asked_for_without_its_version_is_revalidated_as_before(client):
    """A request with no version, or another (a page from before a deploy), gets the file as it is now with no-cache,
    as every static file had before: it still works, and no copy outlives the next change."""
    with open(os.path.join(ROOT, 'static', 'js', 'scripts.js'), 'rb') as f:
        current = f.read()
    for link in ('/static/js/scripts.js', '/static/js/scripts.js?v=000000000000', '/static/js/scripts.js?v='):
        r = client.get(link)
        assert r.status_code == 200 and r.data == current, link
        assert cache_control(r) == {'no-cache'}, link
    r = client.get('/p/epub/static/reader.js')     # a plugin's static files stay as they are
    assert r.status_code == 200 and cache_control(r) == {'no-cache'}


def test_a_changed_file_gets_a_new_url_and_its_old_url_still_answers(client, monkeypatch, tmp_path):
    """After a deploy changes a file, the page names it by its new content, and a page loaded before the deploy that
    asks by the old version gets the new file, revalidated (no-cache)."""
    folder = tmp_path / 'static'
    shutil.copytree(os.path.join(ROOT, 'static'), folder)
    monkeypatch.setattr(wpaste.app, 'static_folder', str(folder))
    [old] = [link for link in static_links(client, '/') if link.startswith('/static/js/scripts.js?')]
    with open(folder / 'js' / 'scripts.js', 'ab') as f:
        f.write(b'\n// a later version\n')
    [new] = [link for link in static_links(client, '/') if link.startswith('/static/js/scripts.js?')]
    assert new != old and new == '/static/js/scripts.js?v=' + content_version(str(folder), 'js/scripts.js')
    r = client.get(old)
    assert r.status_code == 200 and r.data.endswith(b'// a later version\n') and cache_control(r) == {'no-cache'}
    r = client.get(new)
    assert r.status_code == 200 and cache_control(r) == LONG


ONE, TWO = b'one one one ' * 500, b'two two ' * 600       # two versions of a file, of different sizes


# .js is gzipped by compress_answer, .png is not; the hook reads either whole
@pytest.mark.parametrize('name', ['swapped.js', 'swapped.png'])
@pytest.mark.parametrize('asked', ['one', 'two'])
@pytest.mark.parametrize('when', ['before', 'after'])
def test_a_file_replaced_while_it_is_served_is_never_kept_under_another_versions_url(client, monkeypatch, tmp_path,
                                                                                      name, asked, when):
    """Whether an answer is kept for a year is decided from the bytes it sends, which are read once and sent as read:
    a file overwritten in place (a deploy's git pull) right before or right after the answer's first use of its
    bytes (the hash) is sent as it was read, and kept only under the version of those bytes. Before, the
    file was read for the answer and again, later, for the mark: a request for the second version, made while the
    file was still the first, was kept for a year with the first one's bytes, and a stream that had not been read
    yet sent the second's under the first's mark."""
    folder = tmp_path / 'static'
    folder.mkdir()
    path = folder / name
    path.write_bytes(ONE)
    monkeypatch.setattr(wpaste.app, 'static_folder', str(folder))
    version = {'one': hashlib.sha256(ONE).hexdigest()[:12], 'two': hashlib.sha256(TWO).hexdigest()[:12]}
    real_sha256, real_compress = hashlib.sha256, gzip.compress
    swapped = []

    def swap_once():
        if not swapped:
            swapped.append(True)
            path.write_bytes(TWO)           # in place, as a copy over the file does

    def swap_around(real):
        def wrapper(*args, **kwargs):
            if when == 'before':
                swap_once()
            result = real(*args, **kwargs)
            if when == 'after':
                swap_once()
            return result
        return wrapper

    def open_of_the_file(file, *args, **kwargs):          # a read of the file by app.py itself (it makes none now)
        if when == 'before' and os.path.abspath(str(file)) == str(path):
            swap_once()
        return open(file, *args, **kwargs)

    monkeypatch.setattr(wpaste, 'open', open_of_the_file, raising=False)
    monkeypatch.setattr(wpaste.hashlib, 'sha256', swap_around(real_sha256))
    monkeypatch.setattr(wpaste.gzip, 'compress', swap_around(real_compress))
    r = client.get(f'/static/{name}?v={version[asked]}', headers=GZ)
    monkeypatch.delattr(wpaste, 'open')
    monkeypatch.setattr(wpaste.hashlib, 'sha256', real_sha256)
    monkeypatch.setattr(wpaste.gzip, 'compress', real_compress)
    assert swapped and path.read_bytes() == TWO
    body = gzip.decompress(r.data) if r.headers.get('Content-Encoding') == 'gzip' else r.data
    assert r.status_code == 200 and body == ONE                 # the bytes it read, whole
    if 'Content-Encoding' not in r.headers:
        assert int(r.headers['Content-Length']) == len(ONE)
    assert cache_control(r) == (LONG if asked == 'one' else {'no-cache'})


def test_a_file_replaced_after_send_file_has_sized_the_answer_is_sent_with_its_own_length(client, monkeypatch,
                                                                                         tmp_path):
    """send_file sizes its answer (Content-Length) from the file as it stands when the answer is made; a file replaced
    in place after that and before the hook reads it is sent as read, with the length of those bytes: the answer
    carried the old file's size over the new file's bytes (a client reads them cut short, or waits for bytes that
    never come), and the browser kept that answer for a year."""
    folder = tmp_path / 'static'
    folder.mkdir()
    path = folder / 'swapped.png'
    path.write_bytes(ONE)
    monkeypatch.setattr(wpaste.app, 'static_folder', str(folder))
    real = wpaste.app.send_static_file

    def send_then_swap(filename):
        response = real(filename)       # sized from the file as it is now (ONE)
        path.write_bytes(TWO)           # in place: the bytes read afterwards are TWO's
        return response

    monkeypatch.setattr(wpaste.app, 'send_static_file', send_then_swap)
    r = client.get('/static/swapped.png?v=' + hashlib.sha256(TWO).hexdigest()[:12])
    assert r.status_code == 200 and r.data == TWO
    assert int(r.headers['Content-Length']) == len(TWO)
    assert cache_control(r) == LONG


# --- the Markdown renderer --------------------------------------------------------------------------------------------
MARKDOWN_IT = 'js/vendor/markdown-it.min.js'
MARKDOWN_IT_SHA256 = '159c396ab8f3058ee9b7a831c42e9baecf325af16c099de6a632c642ced1e77c'


def test_the_markdown_renderer_is_markdown_it_15_2_1_as_npm_ships_it():
    """static/js/vendor/markdown-it.min.js is dist/browser/markdown-it.umd.min.js of the npm tarball markdown-it 15.2.1
    byte for byte (its integrity and how to check it: docs/deps.md, markdown-it), marked is gone, and the licence file
    beside it carries every bundled package's notice, which the minified file does not. The file still reads
    `env.tableCellBudget`, which render.js sets: a later version that did not would fall back to its own limit in
    silence."""
    with open(os.path.join(ROOT, 'static', MARKDOWN_IT), 'rb') as f:
        data = f.read()
    assert hashlib.sha256(data).hexdigest() == MARKDOWN_IT_SHA256
    assert b'.env.tableCellBudget' in data
    assert not os.path.exists(os.path.join(ROOT, 'static', 'js', 'vendor', 'marked.min.js'))
    with open(os.path.join(ROOT, 'static', MARKDOWN_IT + '.LICENSE'), encoding='utf-8') as f:
        heads = re.findall(r'^==== (\S+ \S+) \(', f.read(), re.M)
    assert heads == ['markdown-it 15.2.1', 'linkify-it 6.1.2', 'mdurl 2.1.0', 'uc.micro 3.0.0', 'entities 8.1.0',
                     'punycode.js 2.3.1']


# The names of HTML's elements that a Markdown post's raw HTML may use, and those that are tags only whole (render.js, TAG).
TAG_NAMES = (
    'a|abbr|acronym|article|aside|b|bdi|bdo|big|blockquote|br|caption|center|cite|code|col|colgroup|'
    'dd|del|details|dfn|div|dl|dt|em|figcaption|figure|font|footer|h[1-6]|header|hgroup|hr|i|img|ins|'
    'kbd|li|main|mark|marquee|nav|nobr|ol|p|picture|pre|q|rp|rt|ruby|s|samp|section|small|source|span|'
    'strike|strong|sub|summary|sup|table|tbody|td|tfoot|th|thead|time|tr|tt|u|ul|var|wbr')
WHOLE_NAMES = 'audio|math|meter|progress|svg|video'


def page_tags(client, text):
    """The tags of a text by the page's own pattern, as its block rule looks for them: from each `<` that starts none it
    goes on to the next."""
    render = client.get('/static/js/render.js').get_data(as_text=True)
    pattern = re.search(r'^const TAG = /(.*)/iy;$', render, re.M).group(1)
    return [found.group(0) for found in re.finditer(pattern + '|<', text, re.I) if found.group(0) != '<']


# A name in angle brackets in a post on a board only its owner posts to, and whether it is a tag (else it is text).
RAW_TAGS = dict.fromkeys(['b', 'BR', 'h2', 'h6', 'img', 'details', 's', 'summary', 'p', 'td', 'sup', 'kbd', 'rp'], True) | dict.fromkeys(
    ['title', 'textarea', 'style', 'xmp', 'iframe', 'noembed', 'noframes', 'script', 'plaintext',     # GitHub's nine
     'int', 'branch', 'post-id', 'path', 'T,', 'my@example.com', 'h7', 'bold', 'b-c', 'b:c', 'b)', 'b<EOF', 'form', 'body',
     'link', 'dialog', 'select', 'template', 'dir', 'address', 'button', 'input', 'label', 'audio', 'math', 'meter',
     'progress', 'video', 'svg'], False)


def test_a_name_in_angle_brackets_is_a_tag_only_when_it_is_an_html_element_that_shows_what_is_in_it(client):
    """Where a Markdown post's raw HTML is kept, `reads <int> as a tag` lost the word, and "the <script> tag is removed"
    all that followed. Its opening tag, with an attribute too, and its closing one are tags by the page's own pattern,
    or none of the three is. Which lone opening tag in a paragraph is a word is below."""
    for name, is_tag in RAW_TAGS.items():
        for tag in (f'<{name}>', f'<{name} x="1">', f'</{name}>', f'<{name}/>'):
            assert bool(page_tags(client, tag)) is is_tag, tag
    assert page_tags(client, '<!-- note -->') == ['<!--']
    assert page_tags(client, '<a> and <a href="/">') == ['<a']       # without an attribute it is no link, but a word
    # The cleaner keeps every one of these names, so none is a tag here and gone there.
    with open(os.path.join(ROOT, 'static', 'js', 'vendor', 'purify.min.js'), encoding='utf-8') as f:
        source = f.read()
    # Its first three lists are the tags it allows (HTML's, SVG's, MathML's); the attributes' lists follow.
    tags = [names.split('.') for names in re.findall(r'`([a-z][\w:.-]+)`\.split\(`\.`\)', source)][:3]
    assert [names[0] for names in tags] == ['a', 'svg', 'math']
    kept = {name for names in tags for name in names}
    assert set(TAG_NAMES.replace('h[1-6]', 'h1|h2|h3|h4|h5|h6').split('|')) | set(WHOLE_NAMES.split('|')) <= kept


def test_a_bare_opening_tag_with_no_closing_one_left_for_it_in_its_paragraph_is_a_word(client):
    """`Wrap it in <details> (closed by `</details>`).` hid all that followed: a closing tag that code only names is no
    tag, and one closes one. The rule reads the paragraph's finished tokens, from the end, so it is asked of the tags
    markdown-it made of it, by the page's own pattern, in the loop the page has; here the tags alone, as their
    tokens hold them."""
    render = client.get('/static/js/render.js').get_data(as_text=True)
    pattern = re.search(r"const \[, slash, tag = '', bare\] = /(.*?)/\.exec\(token\.content\)", render).group(1)
    closed_at_start = re.search(r"closed \?\?= \{(.*)\};", render).group(1)

    def words(tags):
        closed, found = Counter({name: 1000 for name in re.findall(r'(\w+): Infinity', closed_at_start)}), []
        for tag in reversed(tags):
            slash, name, bare = (re.match(pattern, tag) or re.match('()()()', '')).groups()
            if slash:
                closed[name.lower()] += 1
            elif closed[name.lower()]:
                closed[name.lower()] -= 1
            elif bare:
                found.append(tag)
        return found

    assert words(['<details>']) == ['<details>']           # its closing one named in code is no token
    assert words(['<b>', '</B>', '<b>']) == ['<b>']
    assert words(['<details>', '<details>', '</details>']) == ['<details>']
    assert words(['</kbd>', '<kbd>']) == ['<kbd>']
    assert words(['<kbd>', '</kbd >']) == []
    assert words(['<br>', '<hr>', '<wbr>', '<a href="x">', '<b/>', '<svg a></svg>', '<!-- x -->']) == []


SVG = '<svg width="9">\n<rect/>\n\n<text x="1">a</text>\n</svg>'
WHOLE = {
    'an SVG with a blank line in it, and its closing tag named after it': (f'{SVG}\n\nended without </svg>', [SVG]),
    'a word before it, and one after it': (f'<int> {SVG} <branch>', [SVG]),
    'an opening tag over two lines, in capitals': ('<VIDEO\nsrc="a.mp4"></video >', ['<VIDEO\nsrc="a.mp4"></video >']),
    'a word, with no attribute': ('the <svg> element ends with </svg>', []),
    'left open': ('needs <video preload="none"> here', []),
    'left open, its closing tag in a code span': ('<video controls> (closed by `</video>`)', []),
    'left open, its closing tag in a fence': ('<svg width="9">\n\n```\n</svg>\n```', []),
    'left open, then another': (f'<svg width="5"/> {SVG}', [SVG]),
    'another element closed': ('<svg width="9"></svgs></video>', []),
}


@pytest.mark.parametrize('name', WHOLE)
def test_an_svg_or_a_video_is_a_tag_only_whole_so_none_is_left_open_over_what_follows(client, name):
    """`The <video> tag` or `Use <svg width="9">` in a report hid all that followed it, or a part of it: such an element is
    one tag from its opening one, with an attribute, to its first closing one, or it is text. A backtick between the two
    is Markdown's code, where a closing tag is only named; another opening one starts its own (and keeps the search as
    long as the text: each `<svg ` read to the end of a post of nothing else would take its square)."""
    text, tags = WHOLE[name]
    assert page_tags(client, text) == tags


# A post that starts with a whole SVG or video, and whether that is a block of raw HTML of its own: one that Markdown would
# not cut stays where Markdown has it, and so does one that was left open, whose closing tag the prose below only names.
DRAWN = {
    'on lines of its own': ('<svg a="1">\n\n<g/>\n</svg>\n\n**b**', True),
    'its opening tag over lines, a comment in it': ('<svg\n a="1">\n  <!-- bars -->\n  <g></g></svg>  \nx', True),
    'in a quote': ('<svg a="1"><g/>\n>\n> </svg>', True),
    'after text on a line before it': ('<video a="1">\n\nno player\n</video>', True),
    'left open, then named inside a line': ('<svg a="1">\n\nadd </svg> at the end', False),
    'left open, then named at a line\'s end': ('<svg a="1">\n\n- it renders once you add </svg>\n\n**b**', False),
    'a video with its opening tag on lines and a paragraph in it': ('<video\n a="1">\n<p>No video.</p>\n</video>', True),
    'on one line': ('<svg a="1"><g/></svg> **Status**', False),
    'over lines that Markdown keeps together': ('<svg\n a="1">\n<g/>\n</svg> **Status**', False),
    'a video with its sources on lines': ('<video\n a="1">\n<source src="a">\n</video> **Demo**', False),
}


@pytest.mark.parametrize('name', DRAWN)
def test_an_svg_or_a_video_that_markdown_would_cut_is_a_block_unless_a_word_stands_before_its_closing_tag(client, name):
    """A blank line or a comment cut a chart in two, and it showed as source. An `<svg ...>` left open takes nothing along,
    though: what tells the two apart is what stands before the closing tag, a tag's end or a line's start, or a word. The
    page's own patterns, asked of TAG's match as its block rule asks them."""
    render = client.get('/static/js/render.js').get_data(as_text=True)
    cuts, closes = re.search(r'^const CUTS = /(.*)/, CLOSES_MARKUP = /(.*)/;$', render, re.M).groups()
    pattern = re.search(r'^const TAG = /(.*)/iy;$', render, re.M).group(1)
    text, drawn = DRAWN[name]
    found = re.compile(pattern, re.I).match(text)
    assert found and found.group(1)
    assert bool(re.search(cuts, found.group(0)) and re.search(closes, found.group(0))) is drawn


def test_the_characters_that_need_no_space_beside_emphasis_are_the_chinese_japanese_and_korean_ones(client):
    """`**结论：**可以上线` is bold up to the colon although a letter follows the closing stars: the mark before them, or the
    letter after, is among CJK, the published amendment's characters (East Asian wide, full and half width, no emoji, and
    every Hangul letter). A curly quote, an ellipsis, a Latin or Cyrillic letter, an ASCII blank and an emoji are not,
    so CommonMark's rule stands beside them. The ideographic space, U+3000, is in the range, and is a blank all the same:
    no run opens or closes toward it."""
    render = client.get('/static/js/render.js').get_data(as_text=True)
    written = re.search(r'^const CJK = /(.*)/u;$', render, re.M).group(1)
    cjk = re.compile(re.sub(r'\\u\{?([0-9A-F]+)\}?', lambda code: chr(int(code.group(1), 16)), written))
    for char in '结論か。、：，！（）「」《》【】アｱ｡한ᄀㄱㄅ𠮷々〇':
        assert cjk.fullmatch(char), char
    for char in 'a1é.,:*~“”…—·Жا🚀✅ \n':
        assert not cjk.search(char), char


def test_a_run_of_stars_beside_chinese_opens_nothing_before_a_closing_mark(client):
    """`王**、李**` and `好的~~，明天见~~` are masked names and drawn-out words, and their marks were gone. The marks before
    which our rule opens nothing are CLOSING's, as the page writes them: those that end a word, or close a bracket or a
    quote, and no opening one and no ASCII full stop (`これは**「強調」**です`, `使用**.env**文件`)."""
    render = client.get('/static/js/render.js').get_data(as_text=True)
    marks = re.search(r'^const CLOSING = /\[\\p\{Pe\}\\p\{Pf\}(.*)\]/u;$', render, re.M).group(1)

    def closing(char):
        return char in marks or unicodedata.category(char) in ('Pe', 'Pf')      # what `\p{Pe}` and `\p{Pf}` are

    assert all(map(closing, '、，。；：！？…,;:!?）」』】》〉〕)]}”’'))
    assert not any(map(closing, '「『（【《〈“‘([{.结重한aA1*~`-/ '))


def test_a_run_of_stars_beside_chinese_closes_nothing_after_an_opening_mark(client):
    """`支持 **kwargs 参数（**必填**）` paired the stars before `kwargs` with those after `（`, and lost the bold word. The
    marks after which our rule closes nothing are OPENING's, by their Unicode categories: opening brackets and quotes, and
    no closing one, stop or letter."""
    render = client.get('/static/js/render.js').get_data(as_text=True)
    written = re.search(r'^const OPENING = /\[(.*)\]/u;$', render, re.M).group(1)
    categories = set(re.findall(r'\\p\{(\w+)\}', written))

    def opening(char):
        return unicodedata.category(char) in categories

    assert all(map(opening, '（「『【《〈〔“‘([{'))
    assert not any(map(opening, '）」』】》〉〕”’)]}、。，,.!*~`-/ 结重aA1'))


def test_the_page_loads_dompurify_markdown_it_and_render_js_before_scripts_js_none_of_them_async_or_deferred(client):
    """A script with `async` or `defer`, or markdown-it.min.js, DOMPurify or render.js after scripts.js, would not be
    there when buildTextElement calls renderHTML, and every Markdown and HTML post would show as plain text, silently
    (the card's catch). render.js needs DOMPurify as it runs (its hook), and markdown-it only when renderHTML does, but
    a reader of the page expects its libraries first. So the page's script tags, in order: the head's inline one (only
    when secure cookies are preferred: it hops a plain-HTTP visitor to HTTPS) and theme.js, then the libraries,
    render.js and scripts.js at the end of the body, each a plain blocking script."""
    page = client.get('/').get_data(as_text=True)
    tags = re.findall(r'<script\b[^>]*>', page)
    assert [t for t in tags if re.search(r'\b(async|defer|type)\b', t)] == []
    sources = [re.search(r'\bsrc="/static/([^"?]+)\?v=[0-9a-f]{12}"', t).group(1) for t in tags if ' src=' in t]
    assert sources == ['js/theme.js', 'js/vendor/purify.min.js', 'js/vendor/markdown-it.min.js', 'js/render.js',
                       'js/vendor/qrcode.min.js', 'js/scripts.js']
    inline = [m.start() for m in re.finditer(r'<script\b(?![^>]*\ssrc=)[^>]*>', page)]
    # at most one, the head's, there only under secure_cookies; one in the body would run after the first frame
    assert len(inline) == len(tags) - len(sources) <= 1 and all(at < page.index('<body') for at in inline)
    assert page.rindex('<script src="/static/js/scripts.js') > page.rindex('<script src="/static/js/render.js')
    assert page.rindex('<script src="/static/js/render.js') > page.rindex('<script src="/static/js/vendor/markdown-it')
    assert page.index('<body') < page.index('<script src="/static/js/vendor/purify.min.js')


CHECK_LIMIT = [
    'const checkLimit = (raw) => {',
    "const cut = (s, ms) => { try { renderHTML(s, mode, raw, 'Ab12Cd34', ms); return false; } catch (e) { return true; } };",
    "const parts = '*a* `a` ![a](b) a@b.co\\n'.repeat(100);",
    'let reads = 0;',
    'performance.now = () => reads++;',
    "const wrong = [!cut('---\\n'.repeat(100), 50) && 'the block rule does not cut',",
    "!cut('*a '.repeat(100), 50) && 'the inline rule does not cut',",
    "cut(`${parts}a\\n\\n${parts}a`, 1e9) && 'two paragraphs of 500 parts are cut',",
    "!cut(parts + '*a*', 1e9) && 'one of 501 is not'];",
    'delete performance.now;',
    'return wrong.filter((why) => why);',
    '};']
JUDGING = [
    "const box = document.querySelector('.content-container');",
    'const run = (s, raw) => {',
    'const t = performance.now();',
    "let failed = '';",
    "const el = document.createElement('div');",
    "el.className = 'markdown-body';",
    'try {',
    "el.innerHTML = renderHTML(s, mode, raw, 'Ab12Cd34');",
    'box.appendChild(el);',
    'el.offsetHeight;',
    '} catch (e) {',
    'failed = ` (throws ${e.name})`;',
    '}',
    'const ms = performance.now() - t;',
    'el.remove();',
    'return { ms, failed };',
    '};',
    'const median = (runs) => runs.map((r) => r.ms).sort((a, b) => a - b)[1];',
    *CHECK_LIMIT,
    'const check = (renderer, raw) => {',
    'const rows = [];',
    'for (const [name, make] of Object.entries(SHAPES)) {',
    'const small = run(make(16384), raw);',
    'if (small.ms > SKIP_MS) {',
    'rows.push({ name, big: Infinity,',
    'notRun: `not run at 64 KiB: ${Math.round(small.ms)} ms at 16 KiB, over ${SKIP_MS}` });',
    'continue;',
    '}',
    'const text = make(65536);',
    'const runs = [run(text, raw), run(text, raw), run(text, raw)];',
    'rows.push({ name, big: median(runs), length: text.length,',
    "failed: small.failed || runs.map((r) => r.failed).find((f) => f) || '' });",
    '}',
    'rows.sort((a, b) => b.big - a.big);',
    'const ref = rows.find((r) => r.name === REF).big;',
    'const judged = Number.isFinite(ref);',
    'const line = (r) => r.notRun ? `${renderer}: ${r.name}: not run` : `${renderer}: ${r.name}: ${Math.round(r.big)} ms${r.failed}`;',
    'const problems = (r) => r.notRun ? [r.notRun] : [',
    "judged && r.big > RATIO * ref && `over ${RATIO} times ${REF}`, r.failed && 'throws',",
    "r.length > 65536 && 'longer than 64 KiB',",
    '].filter((why) => why);',
    'const ran = rows.filter((r) => !r.notRun), slowest = ran.slice(0, 5);',
    'return { shapes: rows.length, ref: judged ? `${renderer}: ${REF}: ${Math.round(ref)} ms` : `${renderer}: ${REF}: not run, no ratio judged`,',
    "slowest: slowest.map(line), slowestRatio: judged ? (slowest[0].big / ref).toFixed(2) : 'not judged',",
    'over: [...checkLimit(raw).map((why) => `${renderer}: the limit: ${why}`),',
    '...(judged ? [] : [`${renderer}: ${REF} was not run: no ratio was judged`]),',
    "...rows.filter((r) => problems(r).length).map((r) => `${line(r)} [${problems(r).join(', ')}]`)] };",
    '};',
    'return check(renderer, raw);',
    '}, [REF, RATIO, SKIP_MS, renderer]);']


def test_the_shapes_check_runs_the_pages_own_render_js_and_judges_each_shape_by_the_same_rules(client):
    """tests/markdown_shapes.js draws each shape through the page's own `renderHTML` (render.js loaded with addScriptTag
    after DOMPurify and markdown-it: no copy of the renderers, the bound or `sanitize`) into a `.markdown-body` in the
    page's structure, 390 px wide with style.css loaded, and forces its layout, as a layout alone can hold a tab; in the
    three engines, under every renderer (a paste's and a file's, raw HTML kept and as text), each in a page of its own
    and judged against its own REF, with no limit on the parse; `checkLimit` alone passes one. The page it draws in, and the judging, from `run` to the answer's `over`,
    are pinned, and so is its budget, RATIO times REF's time: each part of them is a way to pass what should fail."""
    with open(os.path.join(ROOT, 'tests', 'markdown_shapes.js'), encoding='utf-8') as f:
        shapes = code_lines(f.read())
    assert [line for line in shapes if 'addScriptTag(' in line] == [
        'await p.addScriptTag({ path: `${DIR}/purify.min.js` });',
        'await p.addScriptTag({ path: `${DIR}/markdown-it.min.js` });',
        'await p.addScriptTag({ path: `${DIR}/render.js` });']
    # Every renderer, each drawn through renderHTML with its own mode and rawHTML (`check`'s), never a fixed one.
    assert [line for line in shapes if 'renderHTML(' in line] == [
        "el.innerHTML = renderHTML(s, mode, raw, 'Ab12Cd34');", CHECK_LIMIT[1]]
    start = shapes.index("const RENDERERS = [['raw HTML kept', true, 'markdown'], ['raw HTML as text', false, 'markdown'],")
    assert shapes[start + 1] == "['a file, raw HTML kept', true, 'markdown-file'], ['a file, raw HTML as text', false, 'markdown-file']];"
    start = shapes.index('for (const renderer of RENDERERS) {')
    assert shapes[start - 1:start + 8] == [
        'out[engine] = {};', 'for (const renderer of RENDERERS) {',
        'const p = await (await browser.newContext({ viewport: VIEWPORT })).newPage();', 'await p.setContent(PAGE);',
        'await p.addStyleTag({ path: `${DIR}/style.css` });',
        'await p.addScriptTag({ path: `${DIR}/purify.min.js` });',
        'await p.addScriptTag({ path: `${DIR}/markdown-it.min.js` });',
        'await p.addScriptTag({ path: `${DIR}/render.js` });',
        'out[engine][renderer[0]] = await p.evaluate(([REF, RATIO, SKIP_MS, [renderer, raw, mode]]) => {']
    names = r'markdownit\(|\b(sanitize|markdownRenderers|PADDED_CELLS_MAX|PARAGRAPH_PARTS_MAX|DOMPurify|8000)\b'
    assert not [line for line in shapes if re.search(names, line)]
    assert "const REF = 'table rows', RATIO = 4, SKIP_MS = 1000;" in shapes
    assert "const ENGINES = ['webkit', 'chromium', 'firefox'];" in shapes
    # The page's own elements around a Markdown post, in standards mode, at a phone's width.
    start = shapes.index('const VIEWPORT = { width: 390, height: 844 };')
    assert shapes[start - 3:start] == [
        """const PAGE = '<!DOCTYPE html><meta name="viewport" content="width=device-width, initial-scale=1.0">' +""",
        """'<div class="container"><div class="layout"><main class="main"><div id="messages">' +""",
        """'<div class="message"><div class="content-container"></div></div></div></main></div></div>';"""]
    start = shapes.index(JUDGING[0])
    assert shapes[start:start + len(JUDGING) + 1] == JUDGING + ['await p.close();']


def test_the_vendored_dompurify_keeps_out_of_a_post_what_sanitize_does_not_name():
    """What else would let a post reach the page's controls, or take the visitor's keys, is not among the attributes
    DOMPurify allows, so `sanitize` names none of it: an update that adds one fails here. It allows on every element the
    union of its HTML, SVG, MathML and XML lists, so the union is what is asked. The control: it holds what `sanitize`
    does name, what a report needs, and one name of each list."""
    with open(os.path.join(ROOT, 'static', 'js', 'vendor', 'purify.min.js'), encoding='utf-8') as f:
        source = f.read()
    lists = [set(words.split('.')) for words in re.findall(r'`([a-z][\w:.-]+)`\.split\(`\.`\)', source)]
    html, = [words for words in lists if 'usemap' in words]
    svg, = [words for words in lists if 'viewbox' in words]
    mathml, = [words for words in lists if 'columnalign' in words]
    xml, = [set(re.findall(r'`([^`]+)`', found)) for found in re.findall(r'\[(`xlink:href`[^\]]*)\]', source)]
    allowed = html | svg | mathml | xml
    assert {'action', 'method', 'for', 'popover', 'command', 'popovertarget', 'commandfor', 'id', 'name', 'href', 'style',
            'headers', 'tabindex', 'viewbox', 'columnalign', 'xlink:href'} <= allowed
    assert not allowed & {'form', 'formaction', 'formmethod', 'formtarget', 'accesskey', 'autofocus', 'contenteditable',
                          'interestfor', 'ping', 'srcdoc', 'shadowrootmode', 'target', 'http-equiv'}
    tags, = [words for words in lists if 'blockquote' in words]
    assert {'form', 'input', 'button', 'label'} <= tags and not tags & {'iframe', 'object', 'embed', 'base', 'meta', 'link'}


PREFIX = 'user-content-M1-'          # what render.js puts before a name in the post `M1`


def render_lines():
    with open(os.path.join(ROOT, 'static', 'js', 'render.js'), encoding='utf-8') as f:
        return code_lines(f.read())


def reference(name, value):
    """What render.js's hook makes of an attribute of the post `M1`: its REFERENCES, read by Python's `re` (the patterns
    use nothing the two engines read differently)."""
    render = render_lines()
    rows = render[render.index('const REFERENCES = [') + 1:render.index('];')]
    assert len(rows) == 4
    for row in rows:
        names, start, flags = re.fullmatch(r'\[/(.+)/, /(.+)/([gi]*)\],', row).groups()
        if re.search(names, name):
            value = re.sub(start, lambda found: found[0] + PREFIX, value, count=0 if 'g' in flags else 1,
                           flags=re.I if 'i' in flags else 0)
    return value


@pytest.mark.parametrize('name, value, expected', [
    # the names themselves, whatever they are written with: a post can write no other post's prefix
    ('id', 'part', PREFIX + 'part'),
    ('name', 'old', PREFIX + 'old'),
    ('id', 'user-content-part', PREFIX + 'user-content-part'),
    ('id', 'user-content-M2-part', PREFIX + 'user-content-M2-part'),
    # a label, and the lists of ids
    ('for', 'deleteAllBtn', PREFIX + 'deleteAllBtn'),
    ('for', 'a b', f'{PREFIX}a {PREFIX}b'),
    ('for', 'user-content-a', PREFIX + 'user-content-a'),
    ('headers', 'c1 r1', f'{PREFIX}c1 {PREFIX}r1'),
    ('aria-labelledby', 'title desc', f'{PREFIX}title {PREFIX}desc'),
    # a place in the post
    ('href', '#part', f'#{PREFIX}part'),
    ('href', '#user-content-part', f'#{PREFIX}user-content-part'),
    ('xlink:href', '#shade', f'#{PREFIX}shade'),
    ('usemap', '#plan', f'#{PREFIX}plan'),
    # an inline SVG's paint, arrowheads and clips
    ('fill', 'url(#shade)', f'url(#{PREFIX}shade)'),
    ('fill', 'URL(#shade)', f'URL(#{PREFIX}shade)'),
    ('marker-end', "url('#arrow')", f"url('#{PREFIX}arrow')"),
    ('style', 'fill:url(#a);stroke:Url( "#b" )', f'fill:url(#{PREFIX}a);stroke:Url( "#{PREFIX}b" )'),
    # what refers to nothing in the post stays as it is
    ('href', '#', '#'),
    ('href', 'https://example.com/#part', 'https://example.com/#part'),
    ('href', '/b/notes#part', '/b/notes#part'),
    ('fill', '#fff', '#fff'),
    ('style', 'color:#abc;background:url(/image/a#b)', 'color:#abc;background:url(/image/a#b)'),
    ('title', 'url(#shade) for #part', 'url(#shade) for #part'),
    ('aria-label', 'deleteAllBtn', 'deleteAllBtn'),
    ('for', '', ''),
])
def test_a_posts_references_follow_its_names(name, value, expected):
    """A post's names get a prefix of its own, so what refers to them in the same post (a table of contents, a label, an
    SVG's arrowheads) gets it too and goes on working, and names no element of the page's own or of another post's. The
    hook looks no further at a value with no `#` in it unless the attribute is one that holds bare names."""
    assert reference(name, value) == expected
    holds, = [line for line in render_lines() if line.startswith('const HOLDS_NAMES = ')]
    if expected != value:
        assert '#' in value or re.search(re.fullmatch(r'const HOLDS_NAMES = /(.+)/;', holds)[1], name)


def test_only_a_link_to_the_top_or_to_a_card_may_mean_a_place_outside_its_post(monkeypatch):
    """`#top`, in any case, is the top of the page to a browser, and `#message-<id>` is a card: such a link stays as it is
    unless the post has an element of that name (the hook). The id is a card's own, as
    generate_random_id makes it, so a report's own `#message-format` follows its names like any other link."""
    line, = [line for line in render_lines() if line.startswith('const OUTSIDE = ')]
    pattern = re.fullmatch(r'const OUTSIDE = /(.+)/i;', line)[1]
    made = wpaste.generate_random_id({})
    asked = []                  # every letter an id can hold, not the ones one draw happened to pick
    with monkeypatch.context() as patch:
        patch.setattr(wpaste.random, 'choice', lambda letters: asked.append(letters) or letters[0])
        wpaste.generate_random_id({})
    assert len(asked) == len(made) == 8 and len(set(asked)) == 1
    assert all(re.search(pattern, f'#message-{letter * len(made)}', re.I) for letter in asked[0])
    assert [v for v in ['#top', '#Top', f'#message-{made}', '#topic', '#message-format', '#message', '#', 'top',
                        '/b/notes#top', f'#{PREFIX}top'] if re.search(pattern, v, re.I)] == [
        '#top', '#Top', f'#message-{made}']


def test_the_page_carries_a_policy_of_its_own(client):
    """The page's policy takes from a post what `sanitize` might let through: no form is sent by the browser, no <base>
    moves the page's addresses, no other site frames the board. On every page index draws (the default board, a board
    logged in and out, one that doesn't exist; gzipped too), once, and on nothing else that index or the list answers:
    the control, as a header put on every answer would replace the policies posts and plugins are sent with."""
    assert wpaste.PAGE_CSP == "form-action 'none'; base-uri 'none'; frame-ancestors 'self'"
    slug, _ = new_board(client)
    stranger = wpaste.app.test_client()
    for r in (client.get('/'), client.get(f'/b/{slug}'), stranger.get(f'/b/{slug}'), client.get('/b/no-such-board'),
              client.get('/', headers={'Accept-Encoding': 'gzip'})):
        assert r.status_code == 200 and r.content_type == 'text/html; charset=utf-8'
        assert r.headers.getlist('Content-Security-Policy') == [wpaste.PAGE_CSP]
    for r in (client.get('/', headers={'User-Agent': 'curl/8.5.0'}), client.get('/messages')):
        assert r.status_code == 200 and 'Content-Security-Policy' not in r.headers


# --- text that runs in both directions ------------------------------------------------------------------------------
RTL_CLASS = re.compile(r'^const RTL_CAPABLE = /(\[[^\]/]*\])/;$', re.M)


def test_rtl_capable_is_unicode_15_1s_right_to_left_characters_and_what_stands_among_them(client):
    """RTL_CAPABLE (scripts.js) against Python's unicodedata (Unicode 15.1 in Python 3.13; a newer Python may say
    otherwise, and then the ranges need their review), as the page reads it: on each character's UTF-16 code units (no
    `u` flag, so an astral character matches by its high surrogate). Every assigned character of bidi class R, AL, RLE,
    RLO or RLI matches. What else matches is an assigned character that is no letter (a mark, a punctuation sign)
    standing in a 256-code-point row (U+0500 to U+05FF, say) that holds an assigned R or AL letter (an unassigned code
    point is not checked), never a left-to-right letter or start (L, LRE, LRO, LRI), and no digit or number sign below
    U+10000 (bidi AN and EN). RLM, RLE, RLO and RLI are
    checked apart and make no row, so a range grown into the general punctuation fails. A list of code points just outside the ranges, among them the neighbours
    that a range cut or grown by one would take, must not match; a list of code points inside them (each range's ends,
    the Arabic comma, a vowel mark) must. A range cut short, grown into a left-to-right script or into a row with no
    right-to-left letter, or a changed code point fails one of these."""
    found = RTL_CLASS.findall(client.get('/static/js/scripts.js').get_data(as_text=True))
    assert len(found) == 1, 'one class literal with no flag: a `u` flag would read an astral character whole'
    rtl = re.compile(found[0])

    def units_of(cp):
        if cp > 0xFFFF:
            return chr(0xD800 + ((cp - 0x10000) >> 10)) + chr(0xDC00 + ((cp - 0x10000) & 0x3FF))
        return chr(cp)

    right_to_left = ('R', 'AL', 'RLE', 'RLO', 'RLI')
    left_to_right = ('L', 'LRE', 'LRO', 'LRI')
    formatting = (0x200F, 0x202B, 0x202E, 0x2067)      # RLM, RLE, RLO, RLI: they say nothing about the row they stand in
    rows, matched = set(), {}
    for cp in range(0x110000):
        if 0xD800 <= cp <= 0xDFFF:
            continue                        # surrogates are no characters
        bidi = unicodedata.bidirectional(chr(cp))
        if bidi in ('R', 'AL') and cp not in formatting:
            rows.add(cp >> 8)
        matched[cp] = bool(rtl.search(units_of(cp)))
    missed, strong, stray, digits = [], [], [], []
    for cp, hit in matched.items():
        bidi = unicodedata.bidirectional(chr(cp))
        if bidi in right_to_left and not hit:
            missed.append(f'U+{cp:04X} {bidi}')
        elif hit and bidi in left_to_right:
            strong.append(f'U+{cp:04X} {bidi}')
        elif hit and bidi in ('AN', 'EN') and cp <= 0xFFFF:
            digits.append(f'U+{cp:04X} {bidi}')
        elif hit and bidi and bidi not in right_to_left and cp >> 8 not in rows:
            stray.append(f'U+{cp:04X} {bidi}')
    assert not missed, f'{len(missed)} right-to-left characters missed: {missed[:10]}'
    assert not strong, f'{len(strong)} left-to-right characters caught: {strong[:10]}'
    assert not stray, f'{len(stray)} neutrals caught in a row with no right-to-left letter: {stray[:10]}'
    assert not digits, f'{len(digits)} digits or number signs caught (they are no right-to-left letters): {digits[:10]}'
    outside = ([0x058F, 0x0900, 0xFB1C, 0xFE6F, 0xFEFF, 0x107FF, 0x11000, 0x1E7FF, 0x1F000, 0x00A0, 0xFE0F, 0x1F600]
               + list(range(0x80)) + list(range(0x2010, 0x2028)) + list(range(0x200B, 0x200F)) + [0x2028, 0x2029])
    assert [f'U+{cp:04X}' for cp in outside if matched[cp]] == []
    inside = [0x0590, 0x05D0, 0x0627, 0x060C, 0x064B, 0x066A, 0x10D30, 0x08FF, 0xFB1D, 0xFDFF, 0xFE70, 0xFEFE, 0x200F,
              0x202B, 0x202E, 0x2067, 0x10800, 0x10FFF, 0x1E800, 0x1EFFF, 0x05FF, 0x0606, 0x065F, 0x066D, 0x06DC,
              0x06DE, 0x06EF, 0x06FA, 0x088F, 0x0892, 0x08E1, 0x08E3, 0x10BFF, 0x10C00, 0x1EBFF, 0x1EC00]
    assert [f'U+{cp:04X}' for cp in inside if not matched[cp]] == []
