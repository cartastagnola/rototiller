from src.ELEMENTStiller import parse_filter, filter_match


def match(query, texts):
    return filter_match(parse_filter(query), texts)


def test_words_are_and():
    assert match('warn signage', 'WARN at signage point')
    assert not match('warn signage', 'warn only')


def test_bar_is_or_of_groups():
    assert match('warn | error', 'an ERROR')
    assert match('full_node warn | error', 'full_node WARNING')
    assert not match('full_node warn | error', 'wallet warning')


def test_minus_is_not():
    assert match('error -timeout', 'error here')
    assert not match('error -timeout', 'error: timeout')
    assert not match('-"a b" x', 'x a b')


def test_quotes_are_exact_text():
    assert match('"point 5"', 'signage point 5/64')
    assert not match('"point 5"', 'point 15')
    assert parse_filter('"open') == [[(False, 'open')]]  # an unclosed quote runs to the end


def test_empty_matches_everything():
    assert parse_filter(' - | ') == []
    assert match('', 'anything')


def test_a_word_in_any_of_the_texts():
    assert match('dbx 0xabc', ['DBX', 'dexie bucks', '0xabc'])
