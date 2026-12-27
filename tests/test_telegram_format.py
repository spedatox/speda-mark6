"""Agents write Markdown; Telegram gets clean text with entities."""
from app.services.telegram_format import chunks, telegram_message, units


def shown(text):
    message = telegram_message(text)
    wide = message['text'].encode('utf-16-le')
    return message['text'], [(e['type'], wide[e['offset'] * 2:(e['offset'] + e['length']) * 2].decode('utf-16-le'), e.get('url'))
                             for e in message.get('entities', [])]


def test_markdown_becomes_entities_at_the_right_place_even_after_emoji():
    text, marks = shown('## Bitti 🎉\n- **PR `13`** hazır: [aç](https://github.com/a/b/pull/13)\n```py\na ** b\n```')
    assert text == 'Bitti 🎉\n• PR 13 hazır: aç\na ** b'
    assert set(marks) == {('bold', 'Bitti 🎉', None), ('code', '13', None), ('bold', 'PR 13', None),
                          ('text_link', 'aç', 'https://github.com/a/b/pull/13'), ('pre', 'a ** b', None)}


def test_ordinary_text_is_left_alone():
    for text in ('2 * 3 * 4 = 24, snake_case_name, *sic*', '** open', 'https://github.com/a/b/pull/13', '-5 °C', '#13 merged', '``'):
        assert telegram_message(text) == {'text': text}


def test_long_text_is_cut_between_words_and_loses_nothing():
    text = ('Both pull requests are open. 🎉 ' * 40 + '\n\n') * 6
    pieces = chunks(text, 1000)
    assert ''.join(pieces) == text and all(units(p) <= 1000 for p in pieces)
    assert all(p[-1].isspace() for p in pieces)
    assert ''.join(chunks('x' * 2500, 1000)) == 'x' * 2500
