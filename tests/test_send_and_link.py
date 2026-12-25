'''The new posts a POST answers, the page opened at one of them (`#message-<id>`), the page's one-column layout, and what
the page sends (the form, a paste, a drop). No test runs the page: what it does in a browser is checked by hand, and its
statements and rules are pinned here, whole.'''
import io

import app as wpaste
from conftest import LINKED_LINE, code_lines, messages, new_board
from test_page_load import css_blocks


# The start of an MP4: its first box, `ftyp`.
MP4 = b'\0\0\0\x18ftypisom\0\0\0\0isommp42'


def page_code(client):
    return code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))


def block(lines, first, count):
    '''`count` statements of the script from the one that is `first`.'''
    start = lines.index(first)
    return lines[start:start + count]


# --- /message answers the new posts ------------------------------------------------------------------------------------
def test_a_post_answers_its_new_posts_in_the_order_they_were_stored(client, monkeypatch):
    '''Each with its id, its type and its name as stored, so that no client has to know the storing order: the pasted
    message first, then the `text`, `image`, `video` and `file` parts, each in the order sent. A part with no name stores
    nothing and is not among them; a picture the server doesn't know is a file. On a named board too.'''
    slug, _ = new_board(client)
    for prefix in ('', f'/b/{slug}'):
        r = client.post(f'{prefix}/message', data={
            'file': [(io.BytesIO(b'1'), 'one.bin'), (io.BytesIO(b'no name'), ''), (io.BytesIO(b'2'), 'two.bin')],
            'video': (io.BytesIO(MP4), 'clip.mp4'),
            'image': [(io.BytesIO(b'GIF89a' + b'\0' * 20), 'dot.gif'), (io.BytesIO(b'<svg/>'), 'x.svg')],
            'text': (io.BytesIO(b'# hi\n'), 'notes.md'),
            'message': 'pasted'})
        answer = r.get_json()
        assert r.status_code == 200
        assert answer == {'success': True, 'message': 'Message saved successfully.', 'posts': answer['posts']}
        assert [(p['type'], p['filename']) for p in answer['posts']] == [
            ('text', f"{answer['posts'][0]['id']}.txt"), ('text', 'notes.md'), ('image', 'dot.gif'), ('file', 'x.svg'),
            ('video', 'clip.mp4'), ('file', 'one.bin'), ('file', 'two.bin')]
        listed = [{key: m[key] for key in ('id', 'type', 'filename')} for m in messages(client, prefix)]
        by_id = lambda post: post['id']
        assert sorted(answer['posts'], key=by_id) == sorted(listed, key=by_id)


def test_a_post_deleted_before_its_answer_is_left_out_of_it(client, monkeypatch):
    '''A delete (or the sweep) may take a new post's row before the answer reads it: no KeyError, a 500 for what was
    stored.'''
    kept = []

    def paste_then_gone(state, text):
        kept.append(store_paste(state, text))
        wpaste.delete_file_on_disk(state.index, kept[0])
        del state.index[kept[0]]
        return kept[0]
    store_paste = wpaste.store_paste
    monkeypatch.setattr(wpaste, 'store_paste', paste_then_gone)
    r = client.post('/message', data={'message': 'gone at once', 'file': (io.BytesIO(b'x'), 'stays.bin')})
    assert r.status_code == 200 and [p['filename'] for p in r.get_json()['posts']] == ['stays.bin'] and kept[0]


def test_a_post_that_stores_nothing_answers_no_posts(client):
    r = client.post('/message', data={'message': ' \n'})
    assert r.status_code == 400 and r.get_json() == {'success': False, 'error': 'nothing to post'}


# --- the page opened at a post -----------------------------------------------------------------------------------------
def test_the_page_goes_to_the_card_its_address_names_once_it_is_in_place(client):
    '''A card has the DOM id a link names. drawCards looks for it as it puts a new card in place, whichever part of the
    list the card comes in, so an id that is gone does nothing. showLinked marks the card, gives it the focus when nothing
    has it, and goes to it at each change of the list's height (a picture above that loads, a card above drawn at its real
    height), after that frame's layout, until the address names another place (Chromium follows a `#` only as it lays the
    frame out, just before the observer runs, which would pull the page back) or the scroll is not where it left it: the
    visitor's own, which also takes the post out of the address, or every reload of the tab would jump back to it (the
    post alone: a `#` followed in the same frame stays). The browser's own keeping of the scroll is off meanwhile: opened
    at a card among the first drawn, Chromium followed the help box to the page's end as the list grew, which looked like
    the visitor's scroll.'''
    scripts = page_code(client)
    assert 'messageElement.id = `message-${message.id}`;' in scripts
    assert [line for line in scripts if 'showLinked(' in line or 'location.hash' in line] == [
        LINKED_LINE, 'function showLinked(card) {', "const named = () => location.hash === '#' + card.id;",
        "const entry = renderedMessages.get(location.hash.replace('#message-', ''));", 'if (entry) showLinked(entry.el);']
    at = scripts.index(LINKED_LINE)
    assert scripts[at - 2:at] == ['} else {', 'messagesDiv.insertBefore(entry.el, state.next);']
    assert block(scripts, 'let leaveLinked = () => {};', 36) == [
        'let leaveLinked = () => {};',
        'function showLinked(card) {',
        'leaveLinked();',
        'const page = document.documentElement;',
        "const named = () => location.hash === '#' + card.id;",
        'let at = null;',
        'const hold = new ResizeObserver(() => {',
        'if (!named()) return leaveLinked();',
        'if (at === null && document.activeElement === document.body) {',
        'card.tabIndex = -1;',
        'card.focus({ preventScroll: true });',
        '}',
        'card.scrollIntoView();',
        'at = scrollY;',
        '});',
        'const moved = () => {',
        'if (at === null || Math.abs(scrollY - at) <= 1) return;',
        'leaveLinked();',
        "if (named()) history.replaceState(history.state, '', location.pathname + location.search);",
        '};',
        'leaveLinked = () => {',
        'hold.disconnect();',
        "window.removeEventListener('scroll', moved);",
        "page.style.overflowAnchor = '';",
        '};',
        "card.classList.add('linked');",
        "page.style.overflowAnchor = 'none';",
        'hold.observe(card.parentNode);',
        "window.addEventListener('scroll', moved);",
        '}',
        "window.addEventListener('hashchange', () => {",
        'leaveLinked();',
        "const entry = renderedMessages.get(location.hash.replace('#message-', ''));",
        'if (entry) showLinked(entry.el);',
        '});',
        'async function drawRest() {',
    ]


def test_a_login_on_the_board_itself_keeps_the_post_a_link_named(client):
    '''A login to the board the page shows loads the page again as it was addressed, `#` and all; one to another board
    goes to that board.'''
    scripts = page_code(client)
    at = scripts.index('announceLogin(slug);')
    assert scripts[at - 1:at + 4] == [
        'if (r.ok) {', 'announceLogin(slug);',
        "if (slug === BOARD) location.reload(); else window.location = '/b/' + slug;", 'return;', '}']


def test_the_linked_card_is_ringed_for_two_seconds_and_stands_off_the_windows_edge(client):
    '''The 2 s are a delay, not a duration: the rule for a visitor who asked for less motion cuts durations only.'''
    css = [(depth, selector, ' '.join(body.split()))
           for depth, selector, body in css_blocks(client.get('/static/css/style.css').get_data(as_text=True))]
    assert (0, '.message.linked', 'animation: linked 0.5s 2s backwards;') in css
    assert (0, '.message.linked:focus', 'outline: none;') in css
    assert (1, 'from', 'box-shadow: 0 0 0 3px var(--accent);') in css
    [card] = [body for depth, selector, body in css if (depth, selector) == (0, '.message')]
    assert 'scroll-margin-top: 1rem;' in card
    assert (1, '*, *::before, *::after',
            'animation-duration: 0.01ms !important; transition-duration: 0.01ms !important;') in css


# --- one column: the first post on a phone's first screen --------------------------------------------------------------
def css_rules(css):
    return {selector: ' '.join(body.split()) for depth, selector, body in css_blocks(css) if depth == 0}


ONE_COLUMN = {
    '.container': 'padding-top: 0.75rem;',
    '.topbar, .board-context': 'margin-bottom: 0.75rem;',
    '.layout': 'display: flex; flex-direction: column;',
    '.sidebar': 'display: contents;',
    '.help': 'order: 1; margin-bottom: 0;',
    '.compose': 'padding: 0.75rem; margin-bottom: 1rem;',
    '.uploads, .form-buttons, .progress': 'margin-top: 0.6rem;',
    '.file-upload': 'padding: 0.5em 0.7em;',
    '.file-name': 'min-height: 0;',
    '.messages-heading': 'margin-bottom: 0.5rem;',
    'textarea#message': 'height: calc(3.25em + 2px); min-height: 0; transition: min-height 0s 0.5s;',
    'textarea#message:focus, textarea#message:not(:placeholder-shown)':
        'min-height: calc(7.9em + 2px); transition: none;',
    'textarea#message:placeholder-shown': 'white-space: nowrap;',
    'textarea#message::placeholder': 'overflow: hidden; text-overflow: ellipsis;'}


def test_below_900_px_the_posts_start_as_high_as_the_compose_box_lets_them(client):
    '''The pickers side by side, the text box one line until it has the focus or text, the help after the list. An empty
    text box folds half a second after it lost the focus, not at once: a tap on a picker takes the focus from it first,
    and would miss the picker that had moved.'''
    rules = css_rules(client.get('/static/css/style.css').get_data(as_text=True))
    narrow = css_rules(rules['@media (max-width: 899px)'])
    assert {selector: narrow.get(selector) for selector in ONE_COLUMN} == ONE_COLUMN
    assert 'grid-template-columns: repeat(3, 1fr);' in rules['.uploads']
    phone = css_rules(rules['@media (max-width: 600px)'])
    assert '.uploads' not in phone      # one column of pickers took three rows of a phone's first screen
    assert phone['.container'] == 'padding: 0.75rem 0.9rem 3rem;'
    assert phone['.board-context'] == 'row-gap: 0.35rem;'


def test_no_field_is_smaller_than_16_px(client):
    '''iPhone Safari zooms the page into a field under 16 px that takes the focus. Each field takes its size from around
    it (`font: inherit`), which is the page's 16 px but in a settings row, whose field says its own.'''
    rules = css_rules(client.get('/static/css/style.css').get_data(as_text=True))
    for field in ('textarea#message', '.board-input', '.code-form input', '.field input'):
        assert 'font: inherit;' in rules[field]
    assert 'font-size: 0.88rem;' in rules['.field'] and 'font-size: 1rem;' in rules['.field input']
    for selector in ('textarea#message', '.board-input', '.code-form input', '.compose', '.board-switch', '.code-form',
                     '.modal-card', 'body'):
        assert 'font-size' not in rules[selector], selector
