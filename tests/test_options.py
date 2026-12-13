'''The options plugin: a text post's options blocks become action buttons, one per option, and a tap by a visitor who
may post on the board posts the reply `re <id>: <option>` there. The tests load a copy of the shipped plugin into a
plugin folder of their own (plugin_dir); one test loads the checkout's own folder, as the app does.'''
import codecs

import pytest

import app as wpaste
from conftest import messages, new_board, upload

QUESTION = 'Deploy the build?\n\n```options\nDeploy now\nWait until tomorrow\n中文 ✓ 😀\n```\n'
BUTTONS = [{'plugin': 'options', 'label': o, 'kind': 'action', 'value': o}
           for o in ('Deploy now', 'Wait until tomorrow', '中文 ✓ 😀')]


@pytest.fixture
def shipped(plugin_dir, capsys):
    plugin_dir.copy_shipped('options')
    assert set(wpaste.plugins.take().plugins) == {'options'}
    assert 'plugins: loaded options' in capsys.readouterr().out
    return plugin_dir


@pytest.fixture
def module(shipped):
    return wpaste.plugins.take().plugins['options'].module


def paste(client, text, prefix=''):
    '''Post `text` as a paste and give the newest post of the board.'''
    assert client.post(f'{prefix}/message', data={'message': text}).status_code == 200
    return messages(client, prefix)[0]


def tap(client, mid, value=None, prefix=''):
    '''POST an option button's action for post `mid`, as the page does (no `value` field when `value` is None).'''
    return client.post(f'{prefix}/p/options/{mid}', data={} if value is None else {'value': value})


RULE = [
    ('basic', '```options\nDeploy now\nWait until tomorrow\n```\n', ['Deploy now', 'Wait until tomorrow']),
    ('prose around it', 'Deploy?\n\n```options\nA\nB\n```\nThe rest.\n', ['A', 'B']),
    ('it interrupts a paragraph', 'Deploy?\n```options\nA\n```', ['A']),
    ('blanks after either fence', '```options \t \nA\n```\t \nB\n', ['A']),
    ('left open, it runs to the end', 'Q\n```options\nA\n\nB', ['A', 'B']),
    ('a start line alone', '```options', []),
    ('an empty block', '```options\n```\n', []),
    ('two blocks, in order', '```options\nA\n```\ntext\n```options\nB\n```\n', ['A', 'B']),
    ('one button per option', '```options\nA\nB\nA\n A \n```\n```options\nB\nC\n```\n', ['A', 'B', 'C']),
    ('ends stripped', '```options\n  Deploy now  \n\tWait\t\n```\n', ['Deploy now', 'Wait']),
    ('blank lines give none', '```options\n\nA\n   \n\t\n\u00a0\u3000\nB\n```\n', ['A', 'B']),
    ('split at LF only', '```options\nA\u2028B\nC\x0cD\nE\x85F\n```\n', ['A\u2028B', 'C\x0cD', 'E\x85F']),
    ('a start inside a block is an option', '```options\nA\n```options\n``` Options\nB\n```\n',
     ['A', '```options', '``` Options', 'B']),
    ('only an exact close ends it', '```options\nA\n````\n  ```\n```x\nB\n```\nC\n', ['A', '````', '```', '```x', 'B']),
    ('inside another fence it still counts', '````\n```options\nA\n```\n````\n', ['A']),
    ('a python fence is no block', '```python\nprint(1)\n```\n', []),
    # R1: `options` in any case, with any run of spaces and tabs before and after it
    ('a space before the word', '``` options\nA\n```\n', ['A']),
    ('spaces and tabs around the word', '```\t  options \t\nA\n```\n', ['A']),
    ('any case', '```Options\nA\n```\n```OPTIONS\nB\n```\n``` oPtIoNs\nC\n```\n', ['A', 'B', 'C']),
    ('only on a code fence', 'Options\nA\n```\n', []),
    ('letters that only fold to the word',
     '```option\u017f\nA\n```\n```OPT\u0130ONS\nB\n```\n```opt\u0131ons\nC\n```\n', []),
    ('a second word', '```options foo\nA\n```\n', []),
    ('a second word after a space', '``` options foo\nA\n```\n', []),
    ('a space inside the word', '```opt ions\nA\n```\n', []),
    ('four backticks', '````options\nA\n````\n', []),
    ('four backticks and a space', '```` options\nA\n````\n', []),
    ('tildes', '~~~options\nA\n~~~\n', []),
    ('a space before the backticks', ' ```options\nA\n```\n', []),
    ('indented by spaces', '   ```options\nA\n   ```\n', []),
    ('indented by a tab', '\t```options\nA\n```\n', []),
    ('in a list', '- ```options\n  A\n  ```\n', []),
    ('in a quote', '> ```options\n> A\n> ```\n', []),
    ('a mark before the fence', 'x\n\ufeff```options\nA\n```\n', []),
    ('mid-line', 'see ```options\nA\n```\n', []),
    ('mid-line, any case', 'see ``` Options\nA\n```\n', []),
    ('no block', 'Deploy now or wait?\n', []),
]


@pytest.mark.parametrize('text, expected', [c[1:] for c in RULE], ids=[c[0] for c in RULE])
def test_the_rule(module, text, expected):
    assert module.read_options(text) == expected


@pytest.mark.parametrize('text, expected', [c[1:] for c in RULE], ids=[c[0] for c in RULE])
def test_the_rule_holds_after_a_block(module, text, expected):
    # A real block first, so the first search finds a start whatever the case's own text: the line rule alone decides
    # (a text with no start in it at all never gets past that search).
    assert module.read_options('```options\nZ\n```\n' + text) == ['Z'] + expected


def test_a_post_gets_buttons_for_its_first_32_options(module):
    assert module.OPTIONS_MAX == 32
    first = [f'Option {i}' for i in range(1, 21)]
    rest = [f'Option {i}' for i in range(21, 41)]
    text = '```options\n' + '\n'.join(first + ['Option 1'] * 5) + '\n```\n```options\n' + '\n'.join(rest) + '\n```\n'
    assert module.read_options(text) == first + rest[:12]


def test_a_paste_with_an_options_block_gets_one_action_button_per_option(shipped, client):
    m = paste(client, QUESTION)
    assert m['type'] == 'text' and m['content'] == QUESTION and m['buttons'] == BUTTONS


def test_text_files_get_buttons_and_file_posts_none(shipped, client):
    for name in ('q.md', 'q.txt'):
        assert upload(client, 'text', QUESTION.encode(), name).status_code == 200
        m = messages(client)[0]
        assert m['type'] == 'text' and m['filename'] == name and m['buttons'] == BUTTONS, name
    assert upload(client, 'file', QUESTION.encode(), 'q.md').status_code == 200
    m = messages(client)[0]
    assert m['type'] == 'file' and m['buttons'] == []
    # The 64 KiB edge: exactly TEXT_POST_MAX bytes is a text post with its buttons, one byte more a file post with none.
    edge = QUESTION + 'x' * (wpaste.TEXT_POST_MAX - len(QUESTION.encode()))
    assert len(edge.encode()) == wpaste.TEXT_POST_MAX
    m = paste(client, edge)
    assert m['type'] == 'text' and m['buttons'] == BUTTONS
    m = paste(client, edge + 'x')
    assert m['type'] == 'file' and m['buttons'] == []


def test_crlf_a_lone_cr_and_a_leading_mark_read_as_the_page_reads_them(shipped, client):
    for text in (QUESTION.replace('\n', '\r\n'), QUESTION.replace('\n', '\r')):
        assert paste(client, text)['buttons'] == BUTTONS, repr(text)
    assert upload(client, 'text', codecs.BOM_UTF8 + b'```options\nA\n```\n', 'q.md').status_code == 200
    assert [b['label'] for b in messages(client)[0]['buttons']] == ['A']


def test_a_tap_posts_the_reply_on_the_posts_board_and_answers_204(shipped, client):
    slug, _ = new_board(client, 'append')
    for prefix in ('', f'/b/{slug}'):
        mid = paste(client, QUESTION, prefix)['id']
        clock = client.get(f'{prefix}/last-update').get_json()['last_update']
        visitor = wpaste.app.test_client()          # no login: the public board and an append board let anyone post
        for option in ('Deploy now', '中文 ✓ 😀'):
            r = tap(visitor, mid, option, prefix)
            assert r.status_code == 204 and r.data == b''
            reply = messages(client, prefix)[0]
            assert reply['content'] == f're {mid}: {option}' and reply['type'] == 'text'
            assert reply['filename'] == f'{reply["id"]}.txt' and reply['buttons'] == []
        assert client.get(f'{prefix}/last-update').get_json()['last_update'] != clock   # moved, as the page compares
        assert len(messages(client, prefix)) == 3     # the question and its two replies: the boards' posts never mix


@pytest.mark.parametrize('form', [None, '', ' \t\n'], ids=['missing', 'empty', 'blank'])
def test_a_blank_or_missing_value_answers_400_and_stores_nothing(shipped, client, form):
    mid = paste(client, QUESTION)['id']
    r = tap(client, mid, form)
    assert r.status_code == 400 and r.get_json() == {'success': False, 'error': 'nothing to post'}
    assert [m['id'] for m in messages(client)] == [mid]


def test_any_value_is_posted_as_sent_on_any_post(shipped, client):
    mid = paste(client, QUESTION)['id']
    for value in ('none of these', '  as sent, spaces too \n'):
        assert tap(client, mid, value).status_code == 204
        assert messages(client)[0]['content'] == f're {mid}: {value}'
    assert upload(client, 'file', b'data', 'f.bin').status_code == 200
    fid = messages(client)[0]['id']
    assert tap(client, fid, 'x').status_code == 204
    assert messages(client)[0]['content'] == f're {fid}: x'


def test_a_reply_to_an_option_that_looks_like_a_fence_makes_no_buttons(shipped, client):
    m = paste(client, '```options\n```options\n```\n')
    assert [b['value'] for b in m['buttons']] == ['```options']
    assert tap(client, m['id'], '```options').status_code == 204
    reply = messages(client)[0]
    assert reply['content'] == f're {m["id"]}: ```options' and reply['buttons'] == []


def test_options_has_no_page(shipped, client):
    mid = paste(client, QUESTION)['id']
    r = client.get(f'/p/options/{mid}')
    assert r.status_code == 405 and r.headers['Allow'] == 'POST'


def test_a_tap_on_a_deleted_question_404s_and_stores_nothing(shipped, client):
    mid = paste(client, QUESTION)['id']
    assert client.post(f'/delete/{mid}').status_code == 200
    assert tap(client, mid, 'Deploy now').status_code == 404
    assert messages(client) == []


@pytest.mark.parametrize('perm, anon_list, anon_post', [
    ('private', 401, 401), ('read', [], 401), ('append', BUTTONS, 204), ('public', BUTTONS, 204)])
def test_the_door_on_each_board_level(shipped, client, perm, anon_list, anon_post):
    slug, _ = new_board(client, perm)
    prefix = f'/b/{slug}'
    mid = paste(client, QUESTION, prefix)['id']
    assert messages(client, prefix)[0]['buttons'] == BUTTONS
    anon = wpaste.app.test_client()
    r = anon.get(f'{prefix}/messages')
    if anon_list == 401:
        assert r.status_code == 401
    else:
        assert r.status_code == 200 and r.get_json()['messages'][0]['buttons'] == anon_list
    assert tap(anon, mid, 'Deploy now', prefix).status_code == anon_post
    assert tap(client, mid, 'Wait until tomorrow', prefix).status_code == 204
    contents = [m['content'] for m in messages(client, prefix)]
    assert contents.count(f're {mid}: Deploy now') == (1 if anon_post == 204 else 0)
    assert contents.count(f're {mid}: Wait until tomorrow') == 1


def test_a_board_made_read_only_hides_the_buttons_and_refuses_the_tap(shipped, client):
    slug, _ = new_board(client, 'append')
    prefix = f'/b/{slug}'
    mid = paste(client, QUESTION, prefix)['id']
    anon = wpaste.app.test_client()
    assert messages(anon, prefix)[0]['buttons'] == BUTTONS
    assert client.post(f'{prefix}/settings', data={'perm': 'read'}).status_code == 200
    assert messages(anon, prefix)[0]['buttons'] == []
    assert tap(anon, mid, 'Deploy now', prefix).status_code == 401
    assert [m['id'] for m in messages(client, prefix)] == [mid]


def test_the_kept_lists_carry_the_buttons_for_each_kind_of_visitor(shipped, client):
    slug, _ = new_board(client, 'read')
    state = wpaste.boards.state(slug)
    prefix = f'/b/{slug}'
    mid = paste(client, QUESTION, prefix)['id']
    wpaste.board_lists.run_pending()
    assert state.lists[True].answer['messages'][0]['buttons'] == BUTTONS
    assert state.lists[False].answer['messages'][0]['buttons'] == []
    clock = state.last_update
    assert tap(client, mid, 'Deploy now', prefix).status_code == 204
    assert state.last_update != clock
    wpaste.board_lists.run_pending()
    for authed, buttons in ((True, BUTTONS), (False, [])):
        kept = state.lists[authed]
        assert kept.clock == state.last_update
        reply, question = kept.answer['messages']
        assert reply['content'] == f're {mid}: Deploy now' and reply['buttons'] == []
        assert question['id'] == mid and question['buttons'] == buttons


def test_the_app_loads_options_from_its_own_folder(client):
    assert 'options' in wpaste.plugins.take().plugins
    assert paste(client, QUESTION)['buttons'] == BUTTONS       # the other shipped plugins give a text post nothing
