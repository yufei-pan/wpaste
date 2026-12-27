'''What a board's owner turns on or off there, in Settings: the core's features, each off until it is turned on, and the
plugins that put buttons on posts, each on until it is turned off.'''
import base64
import gc
import hashlib
import io
import sys
import threading
import time
import weakref
from urllib.parse import urlencode

import pytest

import app as wpaste
import boards
from conftest import messages, new_board, upload
from test_app import PNG, backdate
from test_compaction import as_a_restart_reads, lines


def switch(client, slug, **form):
    '''A change of the board's switches: on='names', off='options,preview'.'''
    return client.post(f'/b/{slug}/settings', data=form)


def switches(client, slug):
    r = client.get(f'/b/{slug}/settings')
    assert r.status_code == 200 and list(r.get_json()) == ['switches']
    return r.get_json()['switches']


def cell(slug):
    '''The board's switches as its row in the registry holds them; None when the row has no such cell.'''
    row = wpaste.boards.registry[slug]
    return row[7] if len(row) > 7 else None


BUTTONS = '''
{switch}
def buttons(post, ctx):
    return [{{'label': '{label}', 'kind': 'page'}}, {{'label': 'act', 'kind': 'action'}}]
def page(post, ctx):
    return 'its page'
def action(post, ctx):
    ctx.post_text('its action')
'''


@pytest.fixture
def two(plugin_dir):
    '''Two plugins with buttons, `said` with a SWITCH and `plain` with none, and one with a page alone.'''
    plugin_dir.write('said', BUTTONS.format(switch="SWITCH = 'Its own words'", label='said'))
    plugin_dir.write('plain', BUTTONS.format(switch='', label='plain'))
    plugin_dir.write('paged', "def page(post, ctx):\n    return 'a page with no button'\n")
    return plugin_dir


def labels(client, slug):
    return [b['label'] for b in messages(client, f'/b/{slug}')[0]['buttons']]


# --- the switches ------------------------------------------------------------------------------------------------------
def test_settings_names_each_plugin_with_buttons_and_no_other(client, two):
    slug, _ = new_board(client)
    assert [s for s in switches(client, slug) if s['name'] not in boards.FEATURES] == [
        {'name': 'plain', 'label': 'plain', 'on': True}, {'name': 'said', 'label': 'Its own words', 'on': True}]


@pytest.mark.parametrize('said', ['7', "''", "' '", "['a']"])
def test_a_switch_that_is_no_text_leaves_the_plugin_its_name(client, plugin_dir, said):
    plugin_dir.write('odd', BUTTONS.format(switch=f'SWITCH = {said}', label='odd'))
    slug, _ = new_board(client)
    assert {'name': 'odd', 'label': 'odd', 'on': True} in switches(client, slug)


def test_the_three_features_come_first_and_off_and_no_plugin_takes_their_names(client, plugin_dir):
    '''A plugin named as a feature has no switch: its buttons stay whatever the feature is turned to.'''
    plugin_dir.write('names', BUTTONS.format(switch="SWITCH = 'Mine'", label='mine'))
    slug, _ = new_board(client)
    assert switches(client, slug) == [{'name': n, 'label': n.capitalize(), 'on': False} for n in boards.FEATURES]
    assert boards.FEATURES == ('names', 'replies', 'reactions')
    client.post(f'/b/{slug}/message', data={'message': 'a post'})
    for form in ({}, {'on': 'names'}, {'off': 'names'}):
        assert switch(client, slug, **form).status_code == 200 and labels(client, slug) == ['mine', 'act']


def test_a_plugin_whose_name_begins_another_turns_off_alone(client, plugin_dir):
    for name in ('view', 'view-er'):
        plugin_dir.write(name, BUTTONS.format(switch='', label=name))
    slug, _ = new_board(client)
    client.post(f'/b/{slug}/message', data={'message': 'a post'})
    for off, left in (('view-er', 'view'), ('view', 'view-er')):
        assert switch(client, slug, on='view,view-er').status_code == 200
        assert switch(client, slug, off=off).status_code == 200 and labels(client, slug) == [left, 'act']


def test_the_shipped_plugins_switches_say_what_they_do(client):
    slug, _ = new_board(client)
    assert [(s['name'], s['label'], s['on']) for s in switches(client, slug) if s['name'] not in boards.FEATURES] == [
        ('options', 'Answer buttons', True), ('preview', 'Open for PDFs, books, HTML pages, pictures and text', True)]


def test_a_plugin_turned_off_on_a_board_is_not_there_on_that_board_alone(client, two):
    '''No button, no page and no action, and its hooks are not asked; on another board and on the public one it stays.'''
    slug, _ = new_board(client)
    other, _ = new_board(client)
    ids = {}
    for prefix in (f'/b/{slug}', f'/b/{other}', ''):
        client.post(f'{prefix}/message', data={'message': 'a post'})
        ids[prefix] = messages(client, prefix)[0]['id']
    assert labels(client, slug) == ['plain', 'act', 'said', 'act']
    assert switch(client, slug, off='said').status_code == 200
    assert labels(client, slug) == ['plain', 'act'] and labels(client, other) == ['plain', 'act', 'said', 'act']
    for prefix, there in ((f'/b/{slug}', False), (f'/b/{other}', True), ('', True)):
        address = f'{prefix}/p/said/{ids[prefix]}'
        assert client.get(address).status_code == (200 if there else 404)
        assert client.post(address).status_code == (204 if there else 404)
        assert [m['content'] for m in messages(client, prefix)] == ['its action'] * there + ['a post']
    assert client.get(f'/b/{slug}/p/plain/{ids[f"/b/{slug}"]}').status_code == 200
    assert client.get(f'/b/{slug}/p/paged/{ids[f"/b/{slug}"]}').status_code == 200      # it has no switch
    assert switch(client, slug, on='said').status_code == 200
    assert labels(client, slug) == ['plain', 'act', 'said', 'act'] and cell(slug) is None


def test_with_preview_off_no_viewer_gives_open(client):
    slug, _ = new_board(client)
    client.post(f'/b/{slug}/message', data={'message': 'which?\n\n```options\nyes\n```'})
    upload(client, 'image', PNG, 'dot.png', prefix=f'/b/{slug}')
    [picture] = [m for m in messages(client, f'/b/{slug}') if m['type'] == 'image']
    assert labels(client, slug) == ['Open']
    assert switch(client, slug, off='preview').status_code == 200
    assert [[b['label'] for b in m['buttons']] for m in messages(client, f'/b/{slug}')] == [[], ['yes']]
    assert client.get(f'/b/{slug}/p/preview/{picture["id"]}').status_code == 404


def test_another_plugin_does_not_find_one_that_is_off_on_the_board(client, two):
    two.write('asks', "def page(post, ctx):\n    return ' '.join(other.name for other in ctx.plugins())\n")
    slug, _ = new_board(client)
    client.post(f'/b/{slug}/message', data={'message': 'a post'})
    address = f'/b/{slug}/p/asks/{messages(client, f"/b/{slug}")[0]["id"]}'
    assert client.get(address).text == 'asks paged plain said'
    switch(client, slug, off='plain')
    assert client.get(address).text == 'asks paged said'


def test_only_what_is_named_changes_and_the_row_keeps_what_nobody_knows(client, two):
    slug, _ = new_board(client, 'read')
    meta = wpaste.boards.meta(slug)
    assert cell(slug) is None                               # a board that was never switched has a row as before
    wpaste.boards._change(slug, switches='-gone,later')     # a plugin that was removed, and a newer version's feature
    assert switch(client, slug, off=' Said , plain').status_code == 200         # as they are typed
    assert cell(slug) == '-gone,later,-said,-plain'
    assert switch(client, slug, on='said', off='').status_code == 200
    assert cell(slug) == '-gone,later,-plain'
    assert switch(client, slug, off='plain').status_code == 200     # off already
    assert switch(client, slug, perm='append').status_code == 200   # and every other change of the row keeps it
    wpaste.boards.issue_token(slug)
    assert cell(slug) == '-gone,later,-plain'
    assert wpaste.boards.meta(slug) == {**meta, 'perm': 'append', 'switches': '-gone,later,-plain'}
    assert [s['on'] for s in switches(client, slug)[-2:]] == [False, True]


def test_the_switches_outlive_a_restart_under_the_header_of_before(client, two):
    slug, _ = new_board(client)
    switch(client, slug, off='said')
    other, _ = new_board(client)
    header = ['slug', 'secret', 'perm', 'retention', 'tokens', 'created', 'display']
    rows = as_a_restart_reads(wpaste.boards.registry, header)
    assert rows[slug][7:] == ['-said'] and rows[other][7:] == [] and rows[slug] == list(wpaste.boards.registry[slug])
    with open(wpaste.REGISTRY_FILE, encoding='utf-8') as f:
        assert f.readline().rstrip('\n').split('\0') == header == boards.REGISTRY_HEADER


@pytest.mark.parametrize('form, says', [
    ({'on': 'said,sayd'}, 'sayd'), ({'off': 'paged'}, 'paged'), ({'on': 'said', 'off': 'plain,said'}, 'said'),
    ({'off': 'gone'}, 'gone'), ({'on': '-said'}, '-said'), ({'perm': 'public', 'off': 'sayd'}, 'sayd')])
def test_a_switch_nobody_knows_or_one_turned_both_ways_is_refused_whole_and_named(client, two, form, says):
    wpaste.plugins.take()
    slug, _ = new_board(client)
    wpaste.boards._change(slug, switches='-gone')
    clock, before = wpaste.boards.state(slug).last_update, wpaste.boards.meta(slug)
    for asked in ({'dry_run': '1'}, {}):
        r = switch(client, slug, **form, **asked)
        assert r.status_code == 400 and r.get_json()['success'] is False and repr(says) in r.get_json()['message']
    assert wpaste.boards.meta(slug) == before and wpaste.boards.state(slug).last_update == clock


def test_a_field_sent_more_than_once_names_all_it_names(client, two):
    '''As `curl -d on=names -d on=replies` sends it.'''
    slug, _ = new_board(client)
    assert switch(client, slug, on=['names', 'replies,reactions'], off=['said', 'plain']).status_code == 200
    assert [s['on'] for s in switches(client, slug)] == [True, True, True, False, False]
    r = switch(client, slug, on=['said', 'names'], off=['said'])
    assert r.status_code == 400 and repr('said') in r.get_json()['message']


def test_the_switches_are_read_from_a_load_that_is_held(client, two, monkeypatch):
    '''A reload lets the load before it go once nobody holds it, and empties it: whoever walks it holds it.'''
    slug, _ = new_board(client)
    real = wpaste.plugins.take

    def replaced_at_once():
        registry = real()
        two.write('late', '')
        real()                      # the next request finds the change and loads anew
        return registry
    monkeypatch.setattr(wpaste.plugins, 'take', replaced_at_once)
    assert {'plain', 'said'} <= {s['name'] for s in switches(client, slug)}
    assert switch(client, slug, off='said').status_code == 200


def test_dry_run_turns_nothing_off(client, two):
    slug, _ = new_board(client)
    r = switch(client, slug, off='said', dry_run='1')
    assert r.status_code == 200 and r.get_json() == {'success': True, 'deletes': 0} and cell(slug) is None


def test_only_the_owner_sees_and_turns_the_switches(client, two):
    slug, _ = new_board(client, 'public')
    stranger = wpaste.app.test_client()
    assert stranger.get(f'/b/{slug}/settings').status_code == 401
    assert switch(stranger, slug, off='said').status_code == 401 and cell(slug) is None
    for slug in ('no-such-board', 'main'):
        assert client.get(f'/b/{slug}/settings').status_code == 404
    assert client.get('/settings').status_code == 404


def test_two_owners_who_switch_at_the_same_moment_undo_nothing(client, monkeypatch):
    slug, _ = new_board(client)
    real = wpaste.boards.meta
    monkeypatch.setattr(wpaste.boards, 'meta', lambda slug: (real(slug), time.sleep(0.002))[0])
    threads = [threading.Thread(target=wpaste.boards.set_switches, args=(slug, [], [f'p{i}'])) for i in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    assert sorted(cell(slug).split(',')) == sorted(f'-p{i}' for i in range(12))


def test_a_switch_moves_the_clock_and_the_kept_list_follows(client, two):
    slug, _ = new_board(client, 'read')
    client.post(f'/b/{slug}/message', data={'message': 'a post'})
    stranger, state = wpaste.app.test_client(), wpaste.boards.state(slug)
    assert labels(stranger, slug) == ['plain', 'said']
    clock = state.last_update
    switch(client, slug, off='said')
    assert state.last_update != clock
    wpaste.board_lists.run_pending()
    assert state.lists[False].clock == state.last_update and labels(stranger, slug) == ['plain']


def test_a_switch_that_lands_while_a_list_is_built_leaves_that_list_out_of_date(client, monkeypatch):
    '''The switches are read after the list's clock, or the list would be kept as of a change it lacks.'''
    slug = board_with(client, 'names')
    send(client, slug, name='Ann')
    state, real, landed = wpaste.boards.state(slug), wpaste.switches_of, []

    def a_switch_lands(of):
        on = real(of)
        if not landed:
            landed.append(1)
            wpaste.boards.set_switches(of, [], ['names'])
            state.bump()
        return on
    before = state.last_update
    monkeypatch.setattr(wpaste, 'switches_of', a_switch_lands)
    answer = client.get(f'/b/{slug}/messages').get_json()
    assert landed and answer['last_update'] == before != state.last_update


def test_a_replaced_load_is_freed_though_a_board_had_a_plugin_off(client, two):
    '''A board's view of the plugins holds the load it is a view of, and lets it go with the request.'''
    slug, _ = new_board(client)
    switch(client, slug, off='said')
    registry = wpaste.plugins.take()
    view = registry.on_board(slug)
    assert view is not registry and list(view.plugins) == ['paged', 'plain'] and view.logged is registry.logged
    load, prefix = weakref.ref(registry), f'{wpaste.PLUGIN_PACKAGE}{registry.load_id}_'
    del registry
    two.write('late', '')
    wpaste.plugins.take()
    gc.collect()
    assert load() is not None and [name for name in sys.modules if name.startswith(prefix)]
    assert view.plugins['plain'].hooks['page'](None, None) == 'its page'
    del view
    gc.collect()
    assert load() is None and not [name for name in sys.modules if name.startswith(prefix)]


# --- names -------------------------------------------------------------------------------------------------------------
def board_with(client, *features, perm=None):
    slug, _ = new_board(client, perm)
    assert switch(client, slug, on=','.join(features)).status_code == 200
    return slug


def send(client, slug, **form):
    '''A paste, or what else `form` says; the answer's posts.'''
    r = client.post(f'/b/{slug}/message', data={'message': 'words', **form} if 'data' not in form else form['data'])
    assert r.status_code == 200, r.get_json()
    return r.get_json()['posts']


def cells(slug, post):
    '''What the post's row holds after its file's name.'''
    return list(wpaste.boards.state(slug).index[post['id']])[5:]


def test_a_post_carries_the_name_it_was_sent_with_whatever_it_is(client):
    '''A paste and every file of the same form; the answer says what was stored, and the list what to show.'''
    slug = board_with(client, 'names')
    posts = send(client, slug, name='Zoé 李', text=(io.BytesIO(b'# x'), 'a.md'), image=(io.BytesIO(PNG), 'a.png'),
                 video=(io.BytesIO(b'\0\0\0\x18ftypisom'), 'a.mp4'), file=(io.BytesIO(b'x'), 'a.bin'))
    assert [(p['type'], p['name']) for p in posts] == [(t, 'Zoé 李') for t in ('text', 'text', 'image', 'video', 'file')]
    listed = messages(client, f'/b/{slug}')
    assert len(listed) == 5 and {m['name'] for m in listed} == {'Zoé 李'}
    [post] = send(client, slug)
    assert 'name' not in post and 'name' not in messages(client, f'/b/{slug}')[0] and cells(slug, post) == []


@pytest.mark.parametrize('sent, stored', [
    ('  Ben \t\r\n  Smith ', 'Ben Smith'), ('\u202eevil\x1b[31m\u200b', 'evil[31m'), (' \u200b ', ''), ('', ''),
    ('n' * 63 + ' tail', 'n' * 63), ('李' * 200, '李' * 64), ('👩\u200d💻 dev', '👩\u200d💻 dev'), ('a \u200b b', 'a b'),
    ('<b>x</b>', '<b>x</b>'), (r'a\tb', r'a\tb'), ('\N{NO-BREAK SPACE}a\N{IDEOGRAPHIC SPACE}b', 'a b'), ('a\nb', 'a b')])
def test_a_name_is_stored_as_one_short_line_with_nothing_hidden_in_it(client, sent, stored):
    slug = board_with(client, 'names')
    [post] = send(client, slug, name=sent)
    assert post.get('name', '') == stored and cells(slug, post) == ([stored] if stored else [])


@pytest.mark.parametrize('multipart', [True, False])
@pytest.mark.parametrize('fields', [
    [('message', 'hi & 100%\r\nmore'), ('name', 'K & é')], [('name', 'K & é'), ('message', 'hi & 100%\r\nmore')],
    [('name', 'K & é'), ('message', 'hi & 100%\r\nmore'), ('name', 'other'), ('message', 'second')]])
def test_the_name_comes_in_either_kind_of_form_in_any_order_and_the_first_counts(client, multipart, fields):
    slug = board_with(client, 'names')
    kinds = {'data': '--b\r\n' + '\r\n--b\r\n'.join(f'Content-Disposition: form-data; name="{k}"\r\n\r\n{v}' for k, v in fields)
             + '\r\n--b--\r\n', 'content_type': 'multipart/form-data; boundary=b'} if multipart else {
        'data': urlencode(fields), 'content_type': 'application/x-www-form-urlencoded'}
    r = client.post(f'/b/{slug}/message', **kinds)
    [post] = r.get_json()['posts']
    assert post['name'] == 'K & é'
    assert client.get(f'/b/{slug}/text/{post["id"]}').data == b'hi & 100%\r\nmore'


@pytest.mark.parametrize('piece', [1, 2, 3, 7, 64])
@pytest.mark.parametrize('multipart', [True, False])
def test_a_form_in_pieces_of_any_size_gives_the_same_name_and_text(client, monkeypatch, multipart, piece):
    slug, name = board_with(client, 'names'), 'Ann é+ %41'
    fields = {'name': name, 'message': 'the % text + é'}
    monkeypatch.setattr(wpaste, 'BODY_PIECE', piece)
    r = client.post(f'/b/{slug}/message', data=fields,
                    content_type='multipart/form-data' if multipart else 'application/x-www-form-urlencoded')
    [post] = r.get_json()['posts']
    assert post['name'] == name and messages(client, f'/b/{slug}')[0]['content'] == 'the % text + é'


def test_only_the_start_of_a_name_is_read_and_none_of_it_is_kept_on_the_disk(client, monkeypatch):
    slug, forms = board_with(client, 'names'), []
    real = wpaste.PostForm
    monkeypatch.setattr(wpaste, 'PostForm', lambda spool: forms.append(real(spool)) or forms[-1])
    long = 'n' * 300_000
    for kind in ('multipart/form-data', 'application/x-www-form-urlencoded'):
        [post] = client.post(f'/b/{slug}/message', data={'message': 'x', 'name': long}, content_type=kind).get_json()['posts']
        assert post['name'] == 'n' * wpaste.AUTHOR_MAX
        assert len(forms[-1].words['name']) == wpaste.WORD_MAX and forms[-1].files == {}


@pytest.mark.parametrize('kind', ['multipart/form-data', 'application/x-www-form-urlencoded'])
def test_a_paste_that_is_kept_as_a_file_carries_its_name_and_reply_too(client, kind):
    slug = board_with(client, 'names', 'replies')
    [question] = send(client, slug)
    r = client.post(f'/b/{slug}/message', data={'message': 'x' * 70_000, 'name': 'Ben', 'reply': question['id']}, content_type=kind)
    [post] = r.get_json()['posts']
    assert (post['type'], post['name'], post['reply']) == ('file', 'Ben', question['id'])


def test_a_name_alone_posts_nothing(client):
    slug = board_with(client, 'names')
    r = client.post(f'/b/{slug}/message', data={'name': 'Ann', 'message': ' '})
    assert r.status_code == 400 and r.get_json() == {'success': False, 'error': 'nothing to post'}


def test_a_name_is_taken_and_shown_only_while_the_board_has_names(client):
    slug, _ = new_board(client)
    for prefix in (f'/b/{slug}', ''):                       # off: ignored, on the public board always
        r = client.post(f'{prefix}/message', data={'message': 'x', 'name': 'Ann'})
        assert set(r.get_json()['posts'][0]) == {'id', 'type', 'filename'} and 'name' not in messages(client, prefix)[0]
    switch(client, slug, on='names')
    [post] = send(client, slug, name='Ann')
    named = lambda: [m.get('name') for m in messages(client, f'/b/{slug}')]
    assert named() == ['Ann', None]
    switch(client, slug, off='names')
    assert named() == [None, None] and cells(slug, post) == ['Ann']        # it stays in the row, and shows again
    switch(client, slug, on='names')
    assert named() == ['Ann', None]


def test_what_a_plugins_action_posts_carries_the_name_of_who_tapped(client):
    slug = board_with(client, 'names')
    [question] = send(client, slug, message='Ship?\n\n```options\nYes\n```', name='Claude')
    for name in ({'name': ' Ann '}, {}):
        assert client.post(f'/b/{slug}/p/options/{question["id"]}', data={'value': 'Yes', **name}).status_code == 204
    said = [(m['content'], m.get('name')) for m in messages(client, f'/b/{slug}')]
    assert said[:2] == [(f're {question["id"]}: Yes', None), (f're {question["id"]}: Yes', 'Ann')]


def test_the_features_that_are_on_are_told_to_who_may_read_and_to_nobody_else(client):
    '''With none on nothing is told at all: the answer has the keys it always had.'''
    fields = {'messages', 'last_update', 'board', 'perm', 'authed', 'display', 'retention'}
    slug, _ = new_board(client)
    of = lambda who: who.get(f'/b/{slug}/messages').get_json()
    assert set(of(client)) == fields and set(client.get('/messages').get_json()) == fields
    switch(client, slug, on='names')
    assert of(client)['features'] == ['names'] and set(of(client)) == fields | {'features'}
    stranger = wpaste.app.test_client()
    page = lambda: stranger.get(f'/b/{slug}').text
    assert 'features' not in page() and stranger.get(f'/b/{slug}/access').get_json().keys() == {
        'ok', 'slug', 'exists', 'action', 'perm', 'authed', 'display'}
    switch(client, slug, perm='read')
    assert '"features":["names"]' in page().replace(' ', '') and of(stranger)['features'] == ['names']


def test_the_page_draws_the_name_field_where_the_board_has_names(client):
    shown = lambda path: 'style="display: none"' not in client.get(path).text.split('id="yourName"')[1].split('>')[0]
    slug, _ = new_board(client)
    assert not shown(f'/b/{slug}') and not shown('/')
    switch(client, slug, on='names')
    assert shown(f'/b/{slug}') and not shown('/')


def test_the_curl_view_and_a_posts_bytes_say_nothing_of_a_name(client):
    slug = board_with(client, 'names')
    [post] = send(client, slug, name='Ann')
    assert 'Ann' not in client.get(f'/b/{slug}', headers={'User-Agent': 'curl/8'}).text
    assert client.get(f'/b/{slug}/text/{post["id"]}').data == b'words'


# --- replies -----------------------------------------------------------------------------------------------------------
def replies(client, slug, query=''):
    '''Each listed post's reply, by the post's first line; None for a post that answers nothing.'''
    return {m['content'].split('\n')[0]: m.get('reply') for m in client.get(f'/b/{slug}/messages{query}').get_json()['messages']}


def test_a_reply_names_the_post_it_answers_with_who_wrote_it_and_its_first_words(client):
    slug = board_with(client, 'names', 'replies')
    [question] = send(client, slug, message="the new version is up\nand more", name='Ann')
    [picture] = client.post(f'/b/{slug}/message', data={'image': (io.BytesIO(PNG), 'a.png')}).get_json()['posts']
    [post] = send(client, slug, message='to the text', reply=f' {question["id"]}\n')
    assert post['reply'] == question['id'] and cells(slug, post) == ['', question['id']]
    send(client, slug, message='to the picture', reply=picture['id'], name='Ben')
    send(client, slug, message='to nothing', reply='')
    said = replies(client, slug)
    assert said['to the text'] == {'id': question['id'], 'name': 'Ann', 'text': "the new version is up"}
    assert said['to the picture'] == {'id': picture['id'], 'text': 'a.png'} and said['to nothing'] is None
    switch(client, slug, off='names')
    assert replies(client, slug)['to the text'] == {'id': question['id'], 'text': "the new version is up"}


def test_the_words_of_an_answered_post_are_worked_out_once_however_many_answer_it(client, monkeypatch):
    slug = board_with(client, 'replies')
    [question] = send(client, slug, message='a question')
    for i in range(3):
        send(client, slug, message=f'answer {i}', reply=question['id'])
    real, worked = wpaste.quote, []
    monkeypatch.setattr(wpaste, 'quote', lambda message: worked.append(1) or real(message))
    said = replies(client, slug)
    assert [said[f'answer {i}']['text'] for i in range(3)] == ['a question'] * 3 and len(worked) == 1


def test_a_short_list_has_the_words_of_a_post_it_leaves_out(client):
    slug = board_with(client, 'replies')
    [old] = send(client, slug, message='an old one')
    send(client, slug, message='between')
    send(client, slug, message='an answer', reply=old['id'])
    assert replies(client, slug, '?limit=1') == {'an answer': {'id': old['id'], 'text': 'an old one'}}


@pytest.mark.parametrize('text, words', [
    # The line: the first that is not blank, no fence and not made of signs alone.
    ('plain words', 'plain words'), ('\n  \n---\n## **A title** \nmore', 'A title'), ('* * *\n===\n|:--|--:|\nafter', 'after'),
    ('```python\nprint("hi")\n```', 'print("hi")'), ('```\ncode()\n```', 'code()'), ('~~~ log\na line\n~~~', 'a line'),
    ('````md\ninside', 'inside'), ('```options\n- yes\n- no\n```\nShip it?', 'yes'), ('---\ntitle: notes\n---', 'title: notes'),
    ('***', '***'), ('```\n```', '```'), ('\n' * 2000 + 'far down', '…'),
    # Marks at its start go only where a blank follows them.
    ('> quoted\ttwice', 'quoted twice'), ('- [ ] to do', '[ ] to do'), ('> - ## deep', 'deep'), ('+ one more', 'one more'),
    ('> -> *b*', '-> *b*'), ('-5 °C on the roof tonight', '-5 °C on the roof tonight'), ('-1', '-1'),
    ('>100 errors since the restart', '>100 errors since the restart'), ('#1 priority', '#1 priority'), ('*nix only', '*nix only'),
    # A closed pair of ** or of backticks shows without its marks, wherever it stands.
    ('**Done:** the build passed', 'Done: the build passed'), ('`make install` failed again', 'make install failed again'),
    ('**@somebody: see `a.txt`** now', '@somebody: see a.txt now'), ('`src/**/*.py` and `t/**`', 'src/**/*.py and t/**'),
    ('```npm i``` failed', 'npm i failed'), ('run `ls *`', 'run ls *'),
    # All else stays as typed.
    ('def f(**kwargs): return g(**kwargs)',) * 2, ('src/**/*.js and test/**/*.js',) * 2, ('**/node_modules/**',) * 2,
    ('2 ** 8 and 2 ** 3', '2 ** 8 and 2 ** 3'), ('an open `tick and **star', 'an open `tick and **star'),
    ('We moved it to C#', 'We moved it to C#'), ('~/.bashrc has the old PATH', '~/.bashrc has the old PATH'),
    ('__init__.py is missing', '__init__.py is missing'), ('|x| < 1 holds', '|x| < 1 holds'), ('| a | b |', '| a | b |'),
    ('<b>x</b>', '<b>x</b>'), ('w' * 100, 'w' * 100), ('w' * 101, 'w' * 99 + '…'), ('李' * 400, '李' * 99 + '…'),
    ('\u3000全角\u3000空格', '全角 空格')])
def test_the_first_words_of_a_text_are_its_first_line_that_says_something(client, text, words):
    slug = board_with(client, 'replies')
    [post] = send(client, slug, message=text)
    [answer] = send(client, slug, message='an answer', reply=post['id'])
    assert replies(client, slug)['an answer'] == {'id': post['id'], 'text': words}


def test_the_first_words_of_a_text_take_no_longer_the_more_signs_it_has():
    '''The thousand characters that are looked at, full of marks that open and never close: about as long as as many letters.'''
    def took(text):
        start = time.process_time()
        for _ in range(200):
            wpaste.quote({'id': 'Aaaaaaa1', 'type': 'text', 'filename': 'Aaaaaaa1.txt', 'content': text})
        return time.process_time() - start
    for text in ('**a ' * 250, '`a' * 500, '**a`' * 250, '> ' * 500, '*a*' * 333):
        assert took(text) < 0.1, text[:8]       # 0.5 ms each; 0.01 to 0.06 measured on a busy host


@pytest.mark.parametrize('parts, words', [
    ({'text': (io.BytesIO(b'# Title'), 'notes.md')}, 'notes.md'), ({'message': 'x' * 70_000}, '{id}.txt')])
def test_a_post_that_shows_as_a_file_is_quoted_by_its_name(client, parts, words):
    slug = board_with(client, 'replies')
    [post] = client.post(f'/b/{slug}/message', data=parts, content_type='multipart/form-data').get_json()['posts']
    send(client, slug, message='an answer', reply=post['id'])
    assert replies(client, slug)['an answer']['text'] == words.format(id=post['id'])


def test_a_reply_says_when_the_post_it_answers_is_gone(client, monkeypatch):
    '''Deleted, expired (which moves no clock by itself), of another board, or never there: it can be answered all the
    same, as it may go while the answer is typed.'''
    slug, other = board_with(client, 'replies'), board_with(client, 'replies')
    posts = [send(client, slug, message=text)[0]['id'] for text in ('deleted', 'expires')]
    posts += [send(client, other, message='elsewhere')[0]['id'], 'AAAAAAAA']
    for i, post in enumerate(posts):
        send(client, slug, message=f'answer {i}', reply=post)
    assert [replies(client, slug)[f'answer {i}']['text'] for i in range(4)] == ['deleted', 'expires', None, None]
    client.post(f'/b/{slug}/delete/{posts[0]}')
    assert replies(client, slug)['answer 0'] == {'id': posts[0], 'text': None}
    client.post(f'/b/{slug}/settings', data={'retention': '1h'})
    assert replies(client, slug)['answer 1']['text'] == 'expires'
    state = wpaste.boards.state(slug)
    backdate(state, posts[1], 3590)
    assert replies(client, slug)['answer 1']['text'] == 'expires'
    now = time.time
    monkeypatch.setattr(wpaste.time, 'time', lambda: now() + 20)
    assert replies(client, slug)['answer 1'] == {'id': posts[1], 'text': None}


@pytest.mark.parametrize('sent', ['nope', 'AAAAAAA', 'AAAAAAAAA', 'AAAA AAA', 'AAAAAAA0', '../../..', '#message-AAAAAAAA', 'x' * 2000])
def test_a_reply_to_what_is_no_id_is_refused_and_stores_nothing(client, sent):
    slug = board_with(client, 'replies')
    r = client.post(f'/b/{slug}/message', data={'message': 'x', 'reply': sent, 'file': (io.BytesIO(b'x'), 'a.bin')})
    assert r.status_code == 400 and r.get_json()['success'] is False and 'id' in r.get_json()['error']
    assert messages(client, f'/b/{slug}') == []


def test_a_reply_is_taken_and_shown_only_while_the_board_has_replies(client):
    slug, _ = new_board(client)
    [question] = send(client, slug)
    for reply in (question['id'], 'no id at all'):              # off: ignored, whatever it holds
        [post] = send(client, slug, message='an answer', reply=reply)
        assert 'reply' not in post and cells(slug, post) == []
    switch(client, slug, on='replies')
    [post] = send(client, slug, message='a reply', reply=question['id'])
    assert replies(client, slug)['a reply'] == {'id': question['id'], 'text': 'words'}
    switch(client, slug, off='replies')
    assert set(replies(client, slug).values()) == {None} and cells(slug, post) == ['', question['id']]


def test_what_a_plugins_action_posts_answers_the_post_it_was_tapped_on(client):
    slug = board_with(client, 'replies')
    [question] = send(client, slug, message='Ship?\n\n```options\nYes\n```')
    # The field is the page's own to send, never the tap's.
    r = client.post(f'/b/{slug}/p/options/{question["id"]}', data={'value': 'Yes', 'reply': 'AAAAAAAA', 'name': 'Ann'})
    assert r.status_code == 204
    assert replies(client, slug)[f're {question["id"]}: Yes'] == {'id': question['id'], 'text': 'Ship?'}
    assert 'name' not in messages(client, f'/b/{slug}')[0]


# --- reactions ---------------------------------------------------------------------------------------------------------
def who(i):
    return f'visitor-{i}'.ljust(22, '_')


def mark(me):
    '''What the list shows of who gave a reaction: the start of their id's SHA-256, as base64url.'''
    return base64.urlsafe_b64encode(hashlib.sha256(me.encode()).digest()).decode()[:12]


def react(client, slug, post, emoji='👍', me=who(1), on='1'):
    return client.post(f'/b/{slug}/react/{post["id"]}', data={'emoji': emoji, 'me': me, 'on': on})


def given(client, slug, post):
    '''The post's reactions as the list has them: {emoji: how many}.'''
    [listed] = [m for m in messages(client, f'/b/{slug}') if m['id'] == post['id']]
    return {r['emoji']: len(r['by']) for r in listed.get('reactions', [])}


def test_a_reaction_is_given_and_taken_back_by_who_gave_it(client):
    slug = board_with(client, 'names', 'reactions')
    [post] = send(client, slug, name='Ann')
    [other] = send(client, slug, message='another')
    assert 'reactions' not in messages(client, f'/b/{slug}')[0]
    for emoji, me in (('💩', who(1)), ('👍', who(1)), ('👍', who(2))):
        assert react(client, slug, post, emoji, me).get_json() == {'success': True, 'mark': mark(me)}
    listed = messages(client, f'/b/{slug}')
    assert listed[1]['reactions'] == [{'emoji': '👍', 'by': [mark(who(1)), mark(who(2))]},
                                      {'emoji': '💩', 'by': [mark(who(1))]}]
    assert listed[1]['name'] == 'Ann' and 'reactions' not in listed[0]
    assert cells(slug, post) == ['Ann', '', f'💩 {who(1)};👍 {who(1)} {who(2)}']
    # What the list shows of who gave one takes none back, nor does anybody else.
    assert react(client, slug, post, me=mark(who(1)), on='0').status_code == 400
    assert react(client, slug, post, me=who(3), on='0').status_code == 200 and given(client, slug, post)['👍'] == 2
    assert react(client, slug, post, me=who(1), on='0').status_code == 200
    assert given(client, slug, post) == {'👍': 1, '💩': 1}
    react(client, slug, post, me=who(2), on='0'), react(client, slug, post, '💩', on='0')
    assert 'reactions' not in messages(client, f'/b/{slug}')[1] and cells(slug, post) == ['Ann']


def test_what_the_list_shows_of_who_reacted_makes_no_id_that_shows_the_same(client):
    '''It is a hash of the id, so an id made to begin with it is somebody else's. The answer says the caller's own every
    time, as an answer may be lost.'''
    slug = board_with(client, 'reactions')
    [post] = send(client, slug)
    for on in ('1', '1', '0', '0', '1'):        # given, there already, taken back, not there, given
        assert react(client, slug, post, on=on).get_json() == {'success': True, 'mark': mark(who(1))}
    [shown] = messages(client, f'/b/{slug}')[0]['reactions'][0]['by']
    assert shown == mark(who(1)) and shown not in who(1)
    made = (shown + '_' * 22)[:22]
    assert react(client, slug, post, '💩', made).get_json()['mark'] == mark(made) != shown
    assert [r['by'] for r in messages(client, f'/b/{slug}')[0]['reactions']] == [[shown], [mark(made)]]


def test_a_reaction_leaves_what_its_post_carries(client):
    slug = board_with(client, 'names', 'replies', 'reactions')
    [question] = send(client, slug)
    [post] = send(client, slug, name='Ben', reply=question['id'])
    react(client, slug, post), react(client, slug, post, '💩'), react(client, slug, post, on='0')
    assert cells(slug, post) == ['Ben', question['id'], f'💩 {who(1)}']


def test_the_same_reaction_sent_twice_changes_nothing_more(client):
    slug = board_with(client, 'reactions')
    [post] = send(client, slug)
    state = wpaste.boards.state(slug)
    clock = state.last_update
    for on, count in (('1', {'👍': 1}), ('0', {})):
        assert react(client, slug, post, on=on).status_code == 200 and state.last_update != clock
        clock = state.last_update
        assert react(client, slug, post, on=on).status_code == 200 and state.last_update == clock
        assert given(client, slug, post) == count


def test_every_reaction_there_is_is_listed_in_the_pages_order_and_one_that_left_the_set_last(client, monkeypatch):
    slug = board_with(client, 'reactions')
    [post] = send(client, slug)
    for emoji in reversed(wpaste.REACTIONS):
        assert react(client, slug, post, emoji).status_code == 200
    assert list(given(client, slug, post)) == wpaste.REACTIONS == '👍 👎 ❤️ 😂 🤣 😮 😢 😡 🎉 🔥 👏 🙏 👀 ✅ 💯 💩'.split()
    offered = f'data-reactions="{" ".join(wpaste.REACTIONS)}"'
    for path in (f'/b/{slug}', '/b/not-made-yet'):      # one may be set up while its page is open
        assert offered in client.get(path).text
    assert 'data-reactions' not in client.get('/').text
    monkeypatch.setattr(wpaste, 'REACTIONS', [emoji for emoji in wpaste.REACTIONS if emoji != '👍'])
    wpaste.boards.state(slug).bump()
    assert list(given(client, slug, post))[-1] == '👍' and react(client, slug, post, '👍').status_code == 400


@pytest.mark.parametrize('sent, counts_as', [('❤', '❤️'), (' 👍 ', '👍'), ('👍\ufe0f', '👍'), ('👍🏽', None), ('x', None),
                                             ('', None), ('👍👍', None), ('👍;💩', None), ('🦄', None)])
def test_only_what_the_page_offers_can_be_given(client, sent, counts_as):
    slug = board_with(client, 'reactions')
    [post] = send(client, slug)
    r = react(client, slug, post, sent)
    assert r.status_code == (200 if counts_as else 400) and given(client, slug, post) == ({counts_as: 1} if counts_as else {})
    if not counts_as:
        assert '💩' in r.get_json()['error']


@pytest.mark.parametrize('form', [{'on': ''}, {'on': 'yes'}, {'me': ''}, {'me': who(1)[:-1]}, {'me': who(1) + 'x'},
                                  {'me': who(1)[:-1] + ' '}, {'me': who(1)[:-1] + ';'}, {'me': 'é' * 22}])
def test_a_reaction_that_says_not_what_or_not_who_is_refused(client, form):
    slug = board_with(client, 'reactions')
    [post] = send(client, slug)
    r = react(client, slug, post, **form)
    assert r.status_code == 400 and next(iter(form)) in r.get_json()['error'] and cells(slug, post) == []


def test_a_post_takes_a_hundred_reactions_of_all_kinds_together(client):
    slug = board_with(client, 'reactions')
    [post] = send(client, slug)
    for i in range(100):
        assert react(client, slug, post, wpaste.REACTIONS[i % 16], who(i)).status_code == 200
    r = react(client, slug, post, '🎉', who(100))
    assert r.status_code == 400 and '100' in r.get_json()['error'] and sum(given(client, slug, post).values()) == 100
    assert react(client, slug, post, '👍', who(0)).status_code == 200            # there already
    assert react(client, slug, post, '👍', who(0), on='0').status_code == 200    # makes room
    assert react(client, slug, post, '🎉', who(100)).status_code == 200


def test_only_who_may_post_reacts_and_only_where_the_feature_is_on(client):
    slug, _ = new_board(client, 'read')
    [post] = send(client, slug)
    assert react(client, slug, post).status_code == 404                         # off
    switch(client, slug, on='reactions')
    stranger = wpaste.app.test_client()
    assert react(stranger, slug, post).status_code == 401
    assert react(client, slug, post).status_code == 200 and given(stranger, slug, post) == {'👍': 1}
    switch(client, slug, perm='append')
    assert react(stranger, slug, post, me=who(2)).status_code == 200
    assert react(client, slug, {'id': 'AAAAAAAA'}).status_code == 404
    assert client.post(f'/react/{post["id"]}', data={}).status_code == 404      # the public board has none
    form = wpaste.app.test_client(use_cookies=False)
    form.environ_base.pop('HTTP_X_WPASTE')
    r = form.post(f'/b/{slug}/react/{post["id"]}', data={'emoji': '👍', 'me': who(3), 'on': '1'}, headers={'Origin': 'https://x.test'})
    assert r.status_code == 403                                                 # a form of another site
    switch(client, slug, off='reactions')
    assert given(client, slug, post) == {} and react(client, slug, post).status_code == 404
    switch(client, slug, on='reactions')
    assert given(client, slug, post) == {'👍': 2}


def test_an_expired_post_takes_no_reaction(client):
    slug = board_with(client, 'reactions')
    [post] = send(client, slug)
    client.post(f'/b/{slug}/settings', data={'retention': '1h'})
    backdate(wpaste.boards.state(slug), post['id'], 4000, bump=False)
    assert react(client, slug, post).status_code == 404 and messages(client, f'/b/{slug}') == []


def run_together(*work, seconds=20):
    '''Each in a thread of its own; False when one of them has not ended by then.'''
    threads = [threading.Thread(target=one, daemon=True) for one in work]
    for thread in threads:
        thread.start()
    end = time.monotonic() + seconds
    for thread in threads:
        thread.join(max(0, end - time.monotonic()))
    return not any(thread.is_alive() for thread in threads)


def test_reactions_given_at_the_same_moment_are_all_kept(client, monkeypatch):
    slug = board_with(client, 'reactions')
    [post] = send(client, slug)
    real = wpaste.read_reactions
    monkeypatch.setattr(wpaste, 'read_reactions', lambda cell: (real(cell), time.sleep(0.002))[0])
    clients = [wpaste.app.test_client() for _ in range(20)]
    switch(client, slug, perm='append')
    assert run_together(*[lambda c=c, i=i: react(c, slug, post, me=who(i)) for i, c in enumerate(clients)])
    monkeypatch.undo()
    assert given(client, slug, post) == {'👍': 20}


def test_a_reaction_asks_the_registry_nothing_while_it_holds_the_boards_rows(client, monkeypatch):
    '''A deletion of the board holds the registry's lock while it waits for the one that rows are written under: a
    reaction that takes the two the other way round stops every board of the server for good.'''
    slug = board_with(client, 'reactions')
    [post] = send(client, slug)
    state, rows, registry, asked, holds = wpaste.boards.state(slug), threading.Lock(), wpaste.boards._lock, [], []

    class Rows:
        def __enter__(self):
            rows.acquire()
            holds.append(threading.get_ident())

        def __exit__(self, *_):
            holds.clear()
            rows.release()

    class Registry:
        def __enter__(self):
            asked.append(threading.get_ident() in holds)
            return registry.__enter__()

        def __exit__(self, *raised):
            return registry.__exit__(*raised)
    monkeypatch.setattr(state, 'rows', Rows())
    monkeypatch.setattr(wpaste.boards, '_lock', Registry())
    for on in '10':
        assert react(client, slug, post, on=on).status_code == 200
    assert asked and not any(asked)


def test_a_reaction_after_the_deletion_of_its_board_or_its_post_writes_nothing(client, monkeypatch):
    for gone in ('board', 'post'):
        slug = board_with(client, 'reactions')
        [post] = send(client, slug)
        state, real = wpaste.boards.state(slug), wpaste.live_row

        def then_gone(*args):
            row = real(*args)
            wpaste.boards.delete(slug) if gone == 'board' else wpaste._purge(state, post['id'])
            return row
        monkeypatch.setattr(wpaste, 'live_row', then_gone)
        assert react(client, slug, post).status_code == 404
        monkeypatch.undo()
        assert gone == 'board' or post['id'] not in state.index


def test_what_a_post_carries_outlives_a_compaction_and_a_restart(client):
    '''Under the header the index always had, beside a post that carries nothing, and one with a cell in the middle empty.'''
    slug = board_with(client, 'names', 'replies', 'reactions')
    [first] = send(client, slug, name='Ann')
    [bare] = send(client, slug, message='nothing with it')
    [answer] = send(client, slug, message='an answer', reply=first['id'])
    for i in range(30):
        react(client, slug, first, wpaste.REACTIONS[i % 3], who(i)), react(client, slug, answer, me=who(0), on=str((i + 1) % 2))
    react(client, slug, answer, '💩')
    state, listed = wpaste.boards.state(slug), messages(client, f'/b/{slug}')
    before = {mid: list(state.index[mid]) for mid in state.index}
    assert [len(before[post['id']]) for post in (first, bare, answer)] == [8, 5, 8] and before[answer['id']][5] == ''
    grown = len(lines(state.index))
    wpaste.compact(state.index)
    assert grown > 60 and len(lines(state.index)) < 10          # a line or two for each post
    assert messages(client, f'/b/{slug}') == listed
    header = ['id', 'unix_time', 'path', 'type', 'filename']
    with open(state.index._fileName, encoding='utf-8') as f:
        assert f.readline().rstrip('\n').split('\t') == header
    assert as_a_restart_reads(state.index, header) == before


def test_the_public_board_and_a_board_never_switched_store_rows_as_before(client):
    slug, _ = new_board(client)
    for prefix, index in (('', wpaste.default_board.index), (f'/b/{slug}', wpaste.boards.state(slug).index)):
        [post] = client.post(f'{prefix}/message', data={'message': 'x', 'name': 'Ann', 'reply': 'AAAAAAAA'}).get_json()['posts']
        assert len(index[post['id']]) == 5 and set(post) == {'id', 'type', 'filename'}
        assert set(messages(client, prefix)[0]) == {'id', 'content', 'timestamp', 'type', 'filename', 'buttons'}
    assert len(wpaste.boards.registry[slug]) == 7
