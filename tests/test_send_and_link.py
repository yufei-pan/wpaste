'''The new posts a POST answers, the page opened at one of them (`#message-<id>`), the page's one-column layout, and what
the page sends (the form, a paste, a drop). No test runs the page: what it does in a browser is checked by hand, and most
of these statements and rules are pinned here, whole (not the drop's handler).'''
import io
import re

import pytest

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
    frame out, just before the observer runs, which would pull the page back) or the visitor sends something (upload) or
    scrolls, the scroll then not where this left it (not the pull up to the page's end that a list that got shorter
    makes). A send or a scroll also takes the post out of the address, or every reload of the tab would jump back to it
    (letLinkedGo; the post alone: a `#` followed in the same frame stays, and so does the one a hashchange names, so that
    A, another place and A again goes to A). The browser's own keeping of the scroll is off meanwhile: opened
    at a card among the first drawn, Chromium followed the help box to the page's end as the list grew, which looked like
    the visitor's scroll.'''
    scripts = page_code(client)
    assert 'messageElement.id = `message-${message.id}`;' in scripts
    assert [line for line in scripts if 'showLinked(' in line or 'location.hash' in line] == [
        LINKED_LINE,
        "if (location.hash.startsWith('#message-')) history.replaceState(history.state, '', location.pathname + location.search);",
        'function showLinked(card) {', "const named = () => location.hash === '#' + card.id;",
        "const entry = renderedMessages.get(location.hash.replace('#message-', ''));", 'if (entry) showLinked(entry.el);']
    at = scripts.index(LINKED_LINE)
    assert scripts[at - 2:at] == ['} else {', 'messagesDiv.insertBefore(entry.el, state.next);']
    assert [line for line in scripts if 'letLinkedGo()' in line] == [
        'letLinkedGo();', 'function letLinkedGo() {', 'if (named()) letLinkedGo(); else leaveLinked();']
    assert block(scripts, 'let leaveLinked = () => {};', 42) == [
        'let leaveLinked = () => {};',
        'function letLinkedGo() {',
        'leaveLinked();',
        "if (location.hash.startsWith('#message-')) history.replaceState(history.state, '', location.pathname + location.search);",
        '}',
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
        "page.style.minHeight = '';",
        'card.scrollIntoView();',
        'at = scrollY;',
        "page.style.minHeight = at + innerHeight + 'px';",
        '});',
        'const moved = () => {',
        'if (at === null || Math.abs(scrollY - at) <= 1) return;',
        'if (named()) letLinkedGo(); else leaveLinked();',
        '};',
        'leaveLinked = () => {',
        'hold.disconnect();',
        "window.removeEventListener('scroll', moved);",
        "page.style.overflowAnchor = page.style.minHeight = '';",
        '};',
        "card.classList.remove('linked');",
        "afterNextFrame().then(() => card.classList.add('linked'));",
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
    '''A login to the board the page shows draws that page logged in and leaves its address and its form as they are,
    then does what waited for the code; one to another board goes to that board. A dialog closed while the code was on
    its way (Escape) sends nothing, and the page is drawn logged in all the same.'''
    scripts = page_code(client)
    at = scripts.index('announceLogin(slug);')
    assert scripts[at - 1:at + 8] == [
        'if (r.ok) {', 'announceLogin(slug);', 'if (slug === BOARD) drawLoggedIn();', 'if (!node.isConnected) return;',
        'closeModal();', "if (slug !== BOARD) { window.location = '/b/' + slug; return; }",
        'node.waiting.forEach((send) => send());', 'return;', '}']


def test_what_waits_for_a_code_is_the_open_dialogs_and_each_401_adds_to_it(client):
    '''Two sends can meet the same ended login (two pastes, a Send and then a paste), and each must go once the code is
    right: each 401 adds to the list of the dialog that is open, which stays, with the digits typed in it. The list is
    the dialog's own, so closing it drops it.'''
    scripts = page_code(client)
    assert block(scripts, 'function openLoginModal(slug, display, again = () => {}) {', 6) == [
        'function openLoginModal(slug, display, again = () => {}) {',
        "const shown = document.getElementById('modalBody').firstElementChild;",
        'if (shown?.loginTo === slug) { shown.waiting.push(again); return; }',
        "const node = document.createElement('div');",
        'node.loginTo = slug;',
        'node.waiting = [again];',
    ]
    assert [line for line in scripts if 'waiting' in line] == [
        'if (shown?.loginTo === slug) { shown.waiting.push(again); return; }', 'node.waiting = [again];',
        'node.waiting.forEach((send) => send());']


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


def contrast(one, other):
    """WCAG 2's contrast of two `#rrggbb` colours."""
    def luminance(colour):
        parts = (int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
        r, g, b = (p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    light, dark = sorted((luminance(one), luminance(other)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def test_text_can_be_read_in_both_themes(client):
    rules = css_rules(client.get('/static/css/style.css').get_data(as_text=True))
    light, dark = (dict(re.findall(r'--([\w-]+): (#[0-9a-f]{6});', rules[selector]))
                   for selector in (':root, .own-colours', ':root[data-theme="dark"]'))
    for theme in (light, {**light, **dark}):
        for text in ('ink', 'muted', 'accent', 'accent-ink', 'danger', 'danger-ink', 'warn-ink'):
            for ground in ('bg', 'surface', 'surface-sunken'):
                assert contrast(theme[text], theme[ground]) >= 4.5, (text, ground)
        for fill in ('ink', 'accent', 'accent-ink', 'danger'):
            assert contrast(theme['on-fill'], theme[fill]) >= 4.5, fill


ONE_COLUMN = {
    '.container': 'padding-top: 0.75rem;',
    '.topbar, .board-context': 'margin-bottom: 0.75rem;',
    '.layout': 'display: flex; flex-direction: column;',
    '.sidebar': 'display: contents;',
    '.help': 'order: 1; margin-bottom: 0; overflow-anchor: none;',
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
    and would miss the picker that had moved. The help is first in the page's source, so a browser would keep it in place
    as the list grows, and move the compose box off the screen: it is no scroll anchor.'''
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


# --- sending from the page ---------------------------------------------------------------------------------------------
def test_everything_the_page_sends_goes_through_one_upload_that_says_how_it_ended(client):
    '''`upload` is the only code that posts a message (the form and `postTransfer`, a paste's and a drop's way, call it): one
    bar with its progress, then how it ended. The last byte of each file is read before anything goes, and has to be
    there (readLastByte; an empty file is read whole): with a file that can't be read (a folder, one of 0 bytes too; in
    Chromium and WebKit a file changed since it was picked) or one that has become shorter (Firefox) nothing is sent, and
    the page says so.
    A Stop while the files are read ends the wait, and no request is made; after that it aborts the request.
    onloadend comes however it ended (a connection that broke: status 0). "Sent" goes after 1.5 s, unless another upload
    has the bar by then; a failure stays, in place of the bar, and shows as a toast too. An answer that doesn't come, a
    proxy's 502 to 504 too, says nothing sure about the post (in Firefox a connection that breaks at once leaves no sign
    that a small post went): the page says that it may have arrived (NO_ANSWER), or "Stopped" when it was stopped while it
    was still going, and looks at the list afresh either way (lookAfresh, pinned below).'''
    scripts = page_code(client)
    assert [line for line in scripts if "'/message'" in line] == ["xhr.open('POST', api('/message'));"]
    assert [line for line in scripts if 'upload(' in line] == [
        'async function upload(formData, stop = new AbortController(), again = () => upload(formData)) {',
        'const sent = await upload(formData, sending.stop, () => {', 'upload(formData);']
    assert block(scripts, 'function showUpload(state, said, percent) {', 57) == [
        'function showUpload(state, said, percent) {',
        "document.getElementById('progress').className = 'progress active ' + state;",
        "document.getElementById('uploadProgress').textContent = said;",
        "document.getElementById('progressBar').style.width = percent + '%';",
        '}',
        'async function readLastByte(file) {',
        'const end = await (file.size ? file.slice(-1) : file).arrayBuffer();',
        "if (end.byteLength !== Math.min(file.size, 1)) throw new Error('not as picked');",
        '}',
        'async function upload(formData, stop = new AbortController(), again = () => upload(formData)) {',
        'letLinkedGo();',
        "showUpload('uploading', '0%', 0);",
        "const fail = (said) => { showUpload('upload-failed', said, 0); showToast(said); };",
        'try {',
        "const read = Promise.all(Array.from(formData, ([, part]) => typeof part === 'string' || readLastByte(part)));",
        'await Promise.race([read, new Promise((_, reject) => { stop.signal.onabort = reject; })]);',
        '} catch (e) {',
        'fail(stop.signal.aborted ? \'Stopped\' : "Nothing was sent: a file can\'t be read. Pick it again (a folder can\'t be sent).");',
        'return false;',
        '}',
        'return new Promise((resolve) => {',
        'const xhr = new XMLHttpRequest();',
        'let gone = false;',
        'xhr.upload.onprogress = xhr.upload.onload = (e) => {',
        'gone = e.loaded === e.total;',
        'const percent = Math.round(100 * e.loaded / e.total);',
        "showUpload('uploading', gone ? 'Saving…' : percent + '%', percent);",
        '};',
        'stop.signal.onabort = () => xhr.abort();',
        'xhr.onloadend = () => {',
        'if (xhr.status === 200) {',
        "showUpload('upload-complete', 'Sent', 100);",
        'setTimeout(() => {',
        "if (document.getElementById('uploadProgress').textContent === 'Sent') {",
        "document.getElementById('progress').classList.remove('active');",
        '}',
        '}, 1500);',
        'checkForUpdates();',
        '} else {',
        "fail(stop.signal.aborted && !gone ? 'Stopped' : unanswered(xhr.status) ? NO_ANSWER : {",
        "400: 'Nothing to send. If you picked a file, pick it again.', 401: 'Login required',",
        '413: \'Too large, or too many files at once\', 507: "The server\'s disk is full",',
        "}[xhr.status] || 'Upload failed');",
        'if (xhr.status === 401) openLoginModal(BOARD, BOARD_DISPLAY, again);',
        'if (unanswered(xhr.status)) lookAfresh();',
        '}',
        'resolve(xhr.status === 200);',
        '};',
        "xhr.open('POST', api('/message'));",
        "xhr.setRequestHeader('X-Wpaste', OURS['X-Wpaste']);",
        'xhr.send(formData);',
        '});',
        '}',
        "function uploadField(file, picker = 'file') {",
        "if (MARKDOWN_NAME.test(file.name)) return 'text';",
        "return ['image', 'video'].find((kind) => file.type.startsWith(kind + '/')) || picker;",
        '}',
    ]
    rules = css_rules(client.get('/static/css/style.css').get_data(as_text=True))
    assert rules['.upload-failed #progressContainer'] == 'display: none;'
    assert rules['.upload-failed #uploadProgress'] == 'position: static; transform: none; padding: 0;'


def test_the_form_sends_its_text_once_and_each_file_as_what_it_is_and_keeps_both_until_they_are_sent(client):
    '''The form's fields go into the upload by hand: the text once (the form's own data held it already, and it was added
    again), each picked file under the field for what it is. While it goes the pickers and Clear are inert and Send is
    Stop, which ends it wherever it is (upload's `stop`); a tap on it within a double tap's time does nothing, so a double tap posts once and stops
    nothing. The form is freed that long after the upload ended, however it ended, so a tap meant for Stop that comes
    just too late, or a second one, sends nothing; while a dialog is over the page no tap can reach it, and the form is
    free at once, so the send a 401's login makes is not taken for a tap on Stop. That send is of what Send was pressed
    with, though the box holds newer text by then, which stays. Only a 200 empties the form, and leaves text typed
    since.'''
    scripts = page_code(client)
    assert "const PICKERS = ['image', 'video', 'file'];" in scripts
    assert block(scripts, 'let sending = null;', 37) == [
        'let sending = null;',
        "document.getElementById('messageForm').addEventListener('submit', async function(e) {",
        'e.preventDefault();',
        'if (sending) {',
        'if (performance.now() - sending.at > ACTION_HOLD_MS) sending.stop.abort();',
        'return;',
        '}',
        "const text = document.getElementById('message');",
        'const message = text.value;',
        'const formData = new FormData();',
        "formData.append('message', message);",
        'for (const id of PICKERS) {',
        'for (const file of document.getElementById(id).files) formData.append(uploadField(file, id), file);',
        '}',
        "const send = this.querySelector('[type=submit]');",
        "const others = this.querySelectorAll('.uploads, [type=reset]');",
        'for (const part of others) part.inert = true;',
        'sending = { stop: new AbortController(), at: performance.now() };',
        "const showStop = setTimeout(() => { send.textContent = 'Stop'; }, ACTION_HOLD_MS);",
        'const sent = await upload(formData, sending.stop, () => {',
        'const typed = text.value;',
        'text.value = message;',
        'this.requestSubmit();',
        'text.value = typed;',
        '});',
        'clearTimeout(showStop);',
        'if (sent) {',
        'const typed = text.value;',
        'this.reset();',
        'if (typed !== message) text.value = typed;',
        '}',
        'if (!modalOpen()) await new Promise((resolve) => setTimeout(resolve, ACTION_HOLD_MS));',
        'sending = null;',
        "send.textContent = 'Send message';",
        'for (const part of others) part.inert = false;',
        '});',
        'for (const id of PICKERS) {',
    ]
    assert not [line for line in scripts if 'new FormData(' in line and 'new FormData()' not in line]
    page = client.get('/').get_data(as_text=True)
    form = page[page.index('<form id="messageForm"'):page.index('</form>', page.index('<form id="messageForm"'))]
    assert form.count('class="uploads"') == form.count('type="reset"') == form.count('type="submit"') == 1
    assert '<button type="submit" class="btn btn-primary">Send message</button>' in form
    rules = css_rules(client.get('/static/css/style.css').get_data(as_text=True))
    assert rules['.compose [inert]'] == 'opacity: 0.6;'


def test_the_names_of_the_picked_files_go_with_the_files(client):
    '''Clear is the form's own reset button, and a form that was sent is reset: either takes the names away. They are
    written as the page shows too: Firefox keeps picked files across a reload, and with no name to see they went with the
    next message.'''
    scripts = page_code(client)
    assert block(scripts, "const picker = document.getElementById(id), names = document.getElementById(id + '-name');", 7) == [
        "const picker = document.getElementById(id), names = document.getElementById(id + '-name');",
        "const showNames = () => { names.textContent = Array.from(picker.files, (file) => file.name).join('; '); };",
        "picker.addEventListener('change', showNames);",
        "window.addEventListener('pageshow', showNames);",
        "document.getElementById('messageForm').addEventListener('reset', () => { names.textContent = ''; });",
        'showNames();',
        '}',
    ]
    assert '<button type="reset" class="btn">Clear</button>' in client.get('/').get_data(as_text=True)


def test_a_paste_into_the_text_box_is_the_boxs_own_unless_it_is_files_alone(client):
    '''Files pasted into the text box are sent when the paste holds no text, or only their names, which a file manager
    copies beside them. Any other text goes into the box, though a picture of it came along (Word, Excel). A paste in
    another field is that field's, and one outside every field is sent: its text when its HTML holds text too (Word,
    Excel), else its files.'''
    scripts = page_code(client)
    assert block(scripts, 'function postTransfer(transfer, files = transfer.files) {', 30) == [
        'function postTransfer(transfer, files = transfer.files) {',
        'const formData = new FormData();',
        'if (files.length) {',
        'for (const file of files) formData.append(uploadField(file), file);',
        '} else {',
        "const text = transfer.getData('text/plain') || transfer.getData('text/html');",
        'if (!text.trim()) return;',
        "formData.append('message', text);",
        '}',
        'upload(formData);',
        '}',
        'function pastesFiles(transfer) {',
        'const files = Array.from(transfer.files);',
        "const lines = transfer.getData('text/plain').split(/[\\r\\n]+/).filter((line) => line.trim());",
        'return files.length > 0 && lines.every((line) => files.some((file) => line.trim().endsWith(file.name)));',
        '}',
        'function pastesText(transfer) {',
        "const html = new DOMParser().parseFromString(transfer.getData('text/html'), 'text/html');",
        "return !!transfer.getData('text/plain').trim() && !!html.body.textContent.trim();",
        '}',
        "document.body.addEventListener('paste', function(e) {",
        "const inTextBox = document.activeElement === document.getElementById('message');",
        'if (modalOpen() || (inEditableField() && !(inTextBox && pastesFiles(e.clipboardData)))) {',
        'return;',
        '}',
        'if (!canPost()) return;',
        'e.preventDefault();',
        'postTransfer(e.clipboardData, pastesText(e.clipboardData) ? [] : e.clipboardData.files);',
        '});',
        "document.body.addEventListener('dragover', function(e) {"]


def test_a_markdown_file_sent_as_the_page_sends_it_is_a_text_post_up_to_64_kib(client):
    '''The `text` field is what makes a `.md` file show rendered (test_text_posts has the field's rules).'''
    client.post('/message', data={'text': [(io.BytesIO(b'# hi\n'), 'a.md'), (io.BytesIO(b'x' * 65537), 'b.markdown')]})
    assert sorted((m['filename'], m['type']) for m in messages(client)) == [('a.md', 'text'), ('b.markdown', 'file')]


# An MPEG transport stream: a sync byte `G` every 188 bytes.
STREAM = (b'G' + bytes(187)) * 4


@pytest.mark.parametrize('field', ['video', 'file', 'image'])
def test_a_ts_file_is_a_video_only_when_its_bytes_are(client, field):
    '''Browsers call a `.ts` a video (video/mp2t), and it is most often TypeScript. The page sends it as what it is called,
    or, known by no type, under the picker it came from; the server keeps as a video only what starts as one.'''
    client.post('/message', data={field: [(io.BytesIO(b'export const a = 1;\n' * 40), 'a.ts'), (io.BytesIO(STREAM), 'b.ts')]})
    assert sorted((m['filename'], m['type']) for m in messages(client)) == [
        ('a.ts', 'file'), ('b.ts', 'video' if field == 'video' else 'file')]


# --- Copy on a picture ---------------------------------------------------------------------------------------------------
def test_a_picture_is_copied_in_the_tap_itself(client):
    '''Safari lets a page write to the clipboard only in the tap (webkit.org/blog/10855), and the write used to come after
    the picture's fetch. copyMessage runs up to its first `await` in the tap, so the write is asked for at once and the picture
    follows as a promise. A refusal names the button that copies the link: a copy made then would be refused too. A text
    post copies its text; a picture the browser can't draw, an SVG file's card, any other file and a page without the
    clipboard (plain HTTP) copy the link. The Ctrl+C that copies the newest post does as its Copy button would. pngOf
    draws the card's own picture, one not fetched yet too.'''
    scripts = page_code(client)
    assert [line for line in scripts if 'clipboard.write' in line or 'ClipboardItem(' in line] == [
        "await navigator.clipboard.write([new ClipboardItem({ 'image/png': pngOf(view.el) })]);"]
    assert block(scripts, 'function copiesPicture(view) {', 26) == [
        'function copiesPicture(view) {',
        "return view.el instanceof HTMLImageElement && typeof ClipboardItem !== 'undefined' && !!navigator.clipboard;",
        '}',
        'async function copyMessage(message, view) {',
        'if (!copiesPicture(view)) {',
        "showToast(copyFormats(messageFormats(message, view)) ? copiedLabel(message) : 'Copy failed');",
        'return;',
        '}',
        'try {',
        "await navigator.clipboard.write([new ClipboardItem({ 'image/png': pngOf(view.el) })]);",
        "showToast('Image copied to clipboard!');",
        '} catch (e) {',
        "console.error('A picture could not be copied:', e);",
        "showToast('The picture could not be copied. Copy Links copies its link.');",
        '}',
        '}',
        'async function pngOf(img) {',
        "img.loading = 'eager';",
        'await img.decode();',
        "const canvas = document.createElement('canvas');",
        'canvas.width = img.naturalWidth;',
        'canvas.height = img.naturalHeight;',
        "canvas.getContext('2d').drawImage(img, 0, 0);",
        "return new Promise((resolve, reject) => canvas.toBlob((png) => png ? resolve(png) : reject(new Error('no PNG')), 'image/png'));",
        '}',
        'function absoluteUrl(pathOrUrl) {',
    ]
    at = scripts.index('copyMessage(entry.message, entry.view);')
    assert scripts[at - 2:at + 3] == [
        'e.preventDefault();', 'if (copiesPicture(entry.view)) {', 'copyMessage(entry.message, entry.view);', 'return;', '}']


def test_a_picture_the_browser_cannot_draw_is_its_files_link(client):
    '''A HEIC or a TIFF on most browsers, a camera's raw file on all: the server knows them as pictures, and the card
    showed a broken one, with no way to save it.'''
    scripts = page_code(client)
    at = scripts.index('img.src = message.content;')
    assert scripts[at - 1] == 'img.onerror = () => { view.el = fileLink(message); contentContainer.replaceChildren(view.el); };'
    assert block(scripts, 'function fileLink(message) {', 7) == [
        'function fileLink(message) {',
        "const a = document.createElement('a');",
        'a.href = message.content;',
        "a.textContent = message.filename || 'Download File';",
        "a.download = '';",
        'return a;',
        '}',
    ]
    assert [line for line in scripts if 'fileLink(' in line] == [
        'function fileLink(message) {', scripts[at - 1],
        "video.addEventListener('error', () => contentContainer.appendChild(fileLink(message)), { once: true });",
        'view.el = fileLink(message);']


# --- a request that gets no answer --------------------------------------------------------------------------------------
def test_a_post_that_gets_no_answer_may_have_arrived_and_the_page_looks_at_once(client):
    '''No answer (a connection that broke, or a proxy's 502 to 504) leaves open whether the server did what was asked. An
    upload and a plugin's button say so in the same words, and every kind of POST has the page look at once: the held poll,
    which may sit on the connection that broke, ends, and the dot, no longer "live", has the next poll go plainly. Not
    once a 401 has stopped polling.'''
    scripts = page_code(client)
    said = "const NO_ANSWER = 'No answer. It may have arrived: check the list before you try again.';"
    assert block(scripts, said, 8) == [
        said,
        'function unanswered(status) { return !status || (status >= 502 && status <= 504); }',
        'function lookAfresh() {',
        'if (!pollTimer) return;',
        "setConnState('connecting');",
        'endWait();',
        'checkForUpdates();',
        '}',
    ]
    # An upload, a plugin's button (test_app pins the rest of it), and `post`.
    assert [line for line in scripts if 'lookAfresh()' in line] == [
        'function lookAfresh() {', 'if (unanswered(xhr.status)) lookAfresh();',
        ".catch(error => { console.error('Error:', error); showToast(NO_ANSWER); lookAfresh(); })", 'lookAfresh();']


def test_delete_board_tried_again_after_a_lost_answer_goes_on_as_after_a_success(client):
    '''The first try may have deleted the board and lost its answer: the next one finds no such board, a 404, and the page
    leaves for the public board.'''
    slug, _ = new_board(client)
    assert client.post(f'/b/{slug}/delete_board').status_code == 200
    assert client.post(f'/b/{slug}/delete_board').status_code == 404
    assert "if (r.ok || r.status === 404) { window.location = '/'; return; }" in page_code(client)


def test_a_button_whose_request_gets_no_answer_says_so(client):
    '''Log in, Create, Save, Delete, Delete all, Delete board and Log out said nothing when the request itself failed. They
    all go through `post`, which says it, a proxy's 502 to 504 too (that is no answer either), in the open dialog when that
    has a line for it, else as a toast, looks at the list afresh, and ends its caller. The only other requests of the page say how they ended themselves.'''
    scripts = page_code(client)
    assert block(scripts, 'async function post(url, body) {', 14) == [
        'async function post(url, body) {',
        'try {',
        "const response = await fetch(url, { method: 'POST', headers: OURS, body: body });",
        "if (unanswered(response.status)) throw new Error('HTTP ' + response.status);",
        'return response;',
        '} catch (e) {',
        "const said = 'No answer from the server. Try again.';",
        "const line = document.getElementById('modalErr');",
        'if (line) line.textContent = said; else showToast(said);',
        'lookAfresh();',
        'throw e;',
        '}',
        '}',
        'async function deleteMessage(messageIndex) {',
    ]
    assert [line for line in scripts if re.search(r'\bpost\(', line)] == [
        'async function post(url, body) {',
        'const r = await post(api(`/delete/${messageIndex}`));',
        "const r = await post(api('/delete_all'));",
        "const r = await post('/b/' + slug + '/setup', fd);",
        "const r = await post('/b/' + slug + '/login', fd);",
        "let r = await post(api('/settings'), fd);",
        "r = await post(api('/settings'), fd);",
        "const r = await post(api('/delete_board'));",
        "await post(api('/logout'));",
    ]
    assert [line for line in scripts if re.search(r'\bfetch\(', line)] == [
        "const response = await fetch(url, { signal: ctrl.signal, cache: 'no-store' });",
        "setInterval(function() { if (BOARD_AUTHED) fetch(api(''), { cache: 'no-store' }).catch(() => {}); }, "
        '24 * 60 * 60 * 1000);',
        "const hold = fetch(pluginUrl(button, id), { method: 'POST', headers: OURS, body: body, signal: ctrl.signal })",
        "const response = await fetch(url, { method: 'POST', headers: OURS, body: body });",
        "r = await fetch('/b/' + slug + '/access');",
    ]
