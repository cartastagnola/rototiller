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


def test_cat_checked_says_2_sources_and_detail_opens():
    cat = {'ticker': 'A', 'name': 'A', 'denom': None, 'checked': True, 'shared_ticker': False,
           'sources': {'dexie': ('A', 'A'), 'spacescan': ('A', 'A')}}
    rows, keys, checked = SCREENS.known_cat_rows({'ab': cat}, '')
    assert rows[0][7] == '2 sources' and checked == [True]
    one = dict(cat, checked=False, sources={'dexie': ('A', 'A')})
    assert SCREENS.known_cat_rows({'ab': one}, '')[0][0][7] == 'only dexie'
    s = state()
    cats = Scope('cats', None, s)
    cats.data['cat_of'] = {'ab': {'ticker': 'A', 'name': 'A'}}
    table = Scope('cats_table', None, s)
    table.parent_scope = cats
    detail = SCREENS.scopeAction_open_cat_detail(table, s, 'ab')
    assert detail.data == {'asset': 'ab', 'ticker': 'A', 'name': 'A'} and detail.parent_scope is table
    assert SCREENS.scopeAction_open_cat_detail(table, s, '-') is table


def test_cat_pairs_rows_and_pair_price_screen():
    xch, b = 'xch', 'bb' * 32
    pairs = [dict(quote=xch, price=0.5, venue='offer', volume_24h=3.0, volume_30d=0.0, volume_1y=0.0, trades_24h=2, trades=9, last_timestamp=None,
                  venues=['offer', 'tibet']),
             dict(quote=b, price=None, venue=None, volume_24h=0.0, volume_30d=0.0, volume_1y=0.0, trades_24h=0, trades=2, last_timestamp=None,
                  venues=[])]
    rows, keys = SCREENS.cat_detail_pair_rows('aa' * 32, 'AAA', pairs, {b: {'ticker': 'BBB', 'name': 'B coin'}})
    assert keys == [xch, b]
    assert rows[0][:2] == ['AAA / XCH', 'XCH'] and rows[0][-1] == '-' and rows[0][6] == '9' and rows[0][4] == rows[0][5] == '-'
    assert rows[1][:3] == ['AAA / BBB', 'B coin', '-'] and rows[1][-1] == b
    s = state()
    detail = Scope('detail', None, s)
    detail.data.update(asset='aa' * 32, ticker='AAA', name=None, cats={b: {'ticker': 'BBB'}})
    table = Scope('pairs', None, s)
    table.parent_scope = detail
    price = SCREENS.scopeAction_open_cat_pair_price(table, s, b)
    assert price.data['quote'] == b and price.data['quote_ticker'] == 'BBB' and price.data['ticker'] == 'AAA'
    rows = SCREENS.cat_detail_rows('aa' * 32, {'ticker': 'AAA', 'sources': {}}, [], pairs, [])
    assert ['sources', 'not in the name sources'] in rows and ['pairs found', '2'] in rows


def test_tab_from_arrows_switches_tabs_on_a_one_element_row():
    s = state()
    main = Scope('main', None, s)
    table = Scope('main_table', None, s)
    table.base_point = SCREENS.UIgraph.Point(0, 3)
    table.visible = True
    main.sub_scopes['table'] = table
    data = {}
    assert SCREENS.tab_from_arrows(main, data, 2) == 0
    main.update_2d()
    data['cursor_x'] = main.cursor_x
    main.cursor_x += 1  # →
    assert SCREENS.tab_from_arrows(main, data, 2) == 1
    main.update_2d()
    data['cursor_x'] = main.cursor_x
    main.cursor_x -= 1  # ←
    assert SCREENS.tab_from_arrows(main, data, 2) == 0


def test_cat_detail_pair_sort_keys_matches_legend():
    xch, b = 'xch', 'bb' * 32
    pairs = [dict(quote=xch, price=0.5, venue='offer', volume_24h=3.0, volume_30d=12.0, volume_1y=50.0,
                  trades=9, last_timestamp=100, venues=['offer', 'tibet']),
             dict(quote=b, price=None, venue=None, volume_24h=0.0, volume_30d=0.0, volume_1y=0.0,
                  trades=2, last_timestamp=None, venues=[])]
    sort_keys = SCREENS.cat_detail_pair_sort_keys('AAA', pairs, {b: {'ticker': 'BBB', 'name': 'B coin'}})
    assert len(sort_keys) == 2 and all(len(k) == len(SCREENS.CAT_PAIRS_LEGEND) for k in sort_keys)
    assert sort_keys[0][2:8] == (0.5, 3.0, 12.0, 50.0, 9, 100) and sort_keys[0][-1] is None
    assert sort_keys[1][2:8] == (None, None, None, None, 2, None) and sort_keys[1][-1] == b
