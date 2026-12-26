"""The shared helpers of the screens: open_child_screen (a child screen with its data),
reload_in_thread (a screen's data read again in a thread), widths_between, tabs_width"""
import threading
from types import SimpleNamespace

import src.SCREENStiller as SCREENS
from src.TYPEStiller import Scope


def state():
    return SimpleNamespace(scopes={}, activeScope=None, lock=threading.Lock(), running_threads=[])


def test_open_child_screen():
    s = state()
    parent = Scope('parent', None, s)
    child = SCREENS.open_child_screen(parent, s, 'child', 'the screen', a=1)
    assert s.activeScope is child and child.parent_scope is parent
    assert child.screen == 'the screen' and child.data == {'a': 1} and s.scopes['child'] is child


def test_open_child_screen_data_named_like_the_arguments():
    """a key of data can be called name (the CAT price screen keeps the CAT's name)"""
    s = state()
    child = SCREENS.open_child_screen(Scope('parent', None, s), s, 'child', None, name='MoJo', screen='x')
    assert child.data == {'name': 'MoJo', 'screen': 'x'}


def test_open_cat_price_and_block_puzzle_coins():
    """the two scope actions that give the child a name"""
    s = state()
    cats = Scope('cats', None, s)
    cats.data['cat_of'] = {'ab': {'ticker': 'MJO', 'name': 'MoJo'}}
    table = Scope('cats_table', None, s)
    table.parent_scope = cats
    price = SCREENS.scopeAction_open_cat_price(table, s, 'ab')
    assert price.data == {'asset': 'ab', 'ticker': 'MJO', 'name': 'MoJo'} and price.parent_scope is table
    coins = SCREENS.open_block_puzzle_coins(table, s, 'CAT', 7, [])
    assert coins.data == {'name': 'CAT', 'height': 7, 'coins': []}


KEYS = ('loading', 'time', 'error')


def reload(data, fn, **kwargs):
    """reload_in_thread, waiting for its thread"""
    s = state()
    started = SCREENS.reload_in_thread(s, data, 'test read', fn, 10, kwargs.pop('keys', KEYS), **kwargs)
    for thread in s.running_threads:
        thread.join()
    return started


def test_reload_in_thread_reads_then_waits():
    data = {}
    assert reload(data, lambda: {'rows': [1]})
    assert data['rows'] == [1] and data['error'] is None and not data['loading']
    assert not reload(data, lambda: {'rows': [2]})  # read less than 10 s ago
    assert reload(data, lambda: {'rows': [2]}, due=True) and data['rows'] == [2]  # due: now


def test_reload_in_thread_not_twice():
    data = {'loading': True}
    assert not reload(data, lambda: {'rows': [1]}, due=True) and 'rows' not in data


def test_reload_in_thread_error(monkeypatch):
    monkeypatch.setattr(SCREENS, 'logging', lambda *args: None)  # not in the real debug log
    monkeypatch.setattr(SCREENS.UTILS, 'logging_traceback', lambda name: None)

    def fail():
        raise ValueError('no DB')
    data = {}
    assert reload(data, fail, error="not read: {e}", keep={'rows': []})
    assert data['error'] == 'not read: no DB' and data['rows'] == [] and not data['loading']
    data = {'rows': [1], 'time': 0}
    reload(data, fail, keys=('loading', 'time', None), keep={'rows': []})
    assert data['rows'] == [1] and 'error' not in data  # the rows read before stay; no error key


def test_reload_in_thread_logs_an_error_once(monkeypatch):
    """the same error at every read is logged once; again after a read that worked, or a new error"""
    logged = []
    monkeypatch.setattr(SCREENS, 'logging', lambda logger, level, text: logged.append(text))
    monkeypatch.setattr(SCREENS.UTILS, 'logging_traceback', lambda name: None)

    def fail(text):
        raise ValueError(text)
    data = {}
    for text in ('a', 'a', 'b', None, 'b'):
        reload(data, (lambda: {}) if text is None else (lambda: fail(text)), due=True)
        assert data['error'] == text
    assert logged == [f'test read ERROR {t}' for t in 'abb']


def test_widths_between():
    assert SCREENS.widths_between([10, None], [20, None], 180, 80) == [10, None]
    assert SCREENS.widths_between([10, None], [20, None], 180, 130) == [15, None]
    assert SCREENS.widths_between([10, None], [20, None], 180, 400) == [20, None]


def test_tabs_width():
    assert SCREENS.tabs_width([' A ', ' BB ']) == 3 + 2 + 4 + 2
