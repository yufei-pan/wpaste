'''The new posts a POST answers, and what the server makes of what the page sends.'''
import io

import pytest

import app as wpaste
from conftest import messages, new_board


# The start of an MP4: its first box, `ftyp`.
MP4 = b'\0\0\0\x18ftypisom\0\0\0\0isommp42'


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


# --- what the page sends -----------------------------------------------------------------------------------------------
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


def test_delete_board_tried_again_after_a_lost_answer_is_a_404(client):
    '''The first try may have deleted the board and lost its answer: the next one finds no such board, a 404, by which
    the page knows that it is gone.'''
    slug, _ = new_board(client)
    assert client.post(f'/b/{slug}/delete_board').status_code == 200
    assert client.post(f'/b/{slug}/delete_board').status_code == 404
