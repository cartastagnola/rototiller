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
    assert rows[0][10] == '2 sources' and checked == [True]
    one = dict(cat, checked=False, sources={'dexie': ('A', 'A')})
    assert SCREENS.known_cat_rows({'ab': one}, '')[0][0][10] == 'only dexie'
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


def test_cat_supplies_and_supply_columns(tmp_path):
    import src.SCANtiller as SCAN
    db = tmp_path / 'tails.db'
    a, b = 'aa' * 32, 'bb' * 32
    conn = SCAN.tail_connect(db)
    conn.executemany("INSERT INTO tail_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
        (1, 2, a, 'c1', 100_000, 0, 1, None),       # eve mint: +100
        (2, 2, a, 'c2', 1, 49_999, 1, None),        # eve mint with extra_delta: +50
        (3, 2, a, 'c3', 100_000, -30_000, 0, None), # melt: -30
        (4, 1, a, 'c4', 25_000, 0, 1, None),        # CAT1 eve: +25
        (5, 2, b, 'c5', 2_000_000_000, 0, 1, None), # 2M
    ])
    conn.commit()
    conn.close()
    supplies = SCAN.cat_supplies(db)
    assert supplies[a]['cat_version'] == 2
    assert supplies[a]['supply'] == 120.0 and supplies[a]['minted'] == 150.0 and supplies[a]['melted'] == 30.0
    assert supplies[a]['by_version'][1]['supply'] == 25.0
    assert SCAN.cat_tail_supply('0x' + b, db)['supply'] == 2_000_000.0
    assert SCAN.cat_tail_supply('cc' * 32, db) is None

    cats = {a: {'ticker': 'AAA', 'name': 'A', 'denom': 1000, 'checked': True, 'shared_ticker': False,
                'sources': {'dexie': ('AAA', 'A'), 'spacescan': ('AAA', 'A')}}}
    prices = {a: {'price': 0.5, 'volume': 10.0, 'volume_30d_xch': 12.0, 'volume_30d_cat': 50.0,
                  'volume_30d_cat_asset': b, 'cat_trades': 0, 'partners': {}}}
    cats[b] = {'ticker': 'BBB', 'name': 'B', 'denom': 1000, 'checked': True, 'shared_ticker': False,
               'sources': {'dexie': ('BBB', 'B'), 'spacescan': ('BBB', 'B')}}
    rows, keys, _ = SCREENS.known_cat_rows(cats, '', prices, supplies)
    row_a = rows[keys.index(a)]
    assert row_a[3] == '12.00' and row_a[4] == '50.00 BBB' and row_a[5] == '120' and row_a[6] == '60.00'
    sk = SCREENS.known_cat_sort_keys(rows, keys, cats, prices, supplies)
    sk_a = sk[keys.index(a)]
    assert len(sk_a) == len(SCREENS.KNOWN_CATS_LEGEND) and sk_a[3:7] == (12.0, 50.0, 120.0, 60.0)

    pair = dict(quote='xch', price=0.5, venue='offer', volume_24h=10.0, volume_30d=12.0, volume_1y=12.0,
                trades=1, last_timestamp=None, venues=['offer'])
    detail = SCREENS.cat_detail_rows(a, cats[a], [], [pair], [], supply=supplies[a])
    assert ['total supply', '120'] in detail
    assert ['minted', '150'] in detail and ['melted', '30'] in detail
    assert ['CAT1 supply', '25'] in detail
    assert ['market cap XCH', '60.00'] in detail

    # no trade in XCH in the last 30 days: the price and the supply, no market cap
    prices[a]['volume_30d_xch'] = 0.0
    rows, keys, _ = SCREENS.known_cat_rows(cats, '', prices, supplies)
    assert rows[keys.index(a)][2] != '-' and rows[keys.index(a)][5:7] == ['120', '-']
    assert SCREENS.known_cat_sort_keys(rows, keys, cats, prices, supplies)[keys.index(a)][5:7] == (120.0, None)
    tail_cat = dict(asset_id=a, versions='CAT2', tail='t', issuance=None, revocable=False, runs=1, mints=1, melts=0,
                    first=1, last=1)
    rows, keys = SCREENS.unknown_cat_rows([tail_cat], {}, '', prices, supplies)
    assert rows[0][7:9] == ['120', '-']
    assert SCREENS.unknown_cat_sort_keys(rows, keys, [tail_cat], prices, supplies)[0][7:9] == (120.0, None)
    detail = SCREENS.cat_detail_rows(a, cats[a], [], [{**pair, 'volume_24h': 0.0, 'volume_30d': 0.0}], [], supply=supplies[a])
    assert ['market cap XCH', '- (no trade in XCH in the last 30 days)'] in detail
    assert ['last price XCH', SCREENS.price_text(0.5)] in detail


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


def test_puzzles_all_row_colors_marks_sub_puzzle_variants_white():
    keys = ['fp1', 'fp1' + SCREENS.REVEALED_ROW, 'fp2']
    assert SCREENS.puzzles_all_row_colors(keys, 3, 15) == [
        [None, None, None],
        [15, 15, 15],
        [None, None, None],
    ]


def test_classification_spend_path_rows():
    rows = SCREENS.CLASSIFICATION_SPEND_PATHS
    assert rows and all(len(r) == 3 for r in rows)
    topics = {r[0] for r in rows if isinstance(r[0], str)}
    assert {'definition', 'vs puzzle / subtype', '1. reveals layer', '2. spend path rules', '[no known action]'} <= topics
    # no leftover "solution action" jargon in classification reference tables
    for table in (SCREENS.CLASSIFICATION_FLOW, SCREENS.CLASSIFICATION_SPEND_PATHS):
        for row in table:
            for cell in row:
                if isinstance(cell, str):
                    assert 'solution action' not in cell.lower()
    # section header at index 0 skips to the first real row ('definition')
    assert SCREENS.selected_classification_row(rows, 0)[0] == 'definition'
    assert SCREENS.selected_classification_row(rows, 1)[0] == 'definition'


def test_reorg_scanner_start_and_eager_load(tmp_path, monkeypatch):
    import sqlite3
    import src.CONFtiller as CONF
    import src.WDBtiller as WDB

    node_db = tmp_path / 'blockchain.sqlite'
    save_db = tmp_path / 'full_node.db'

    b1 = (1).to_bytes(32, 'big')
    b2 = (2).to_bytes(32, 'big')
    orphan1 = (101).to_bytes(32, 'big')
    orphan2 = (102).to_bytes(32, 'big')

    conn = sqlite3.connect(node_db)
    conn.execute("CREATE TABLE full_blocks (header_hash BLOB, prev_hash BLOB, height INTEGER, "
                 "in_main_chain INTEGER, block_record BLOB)")
    conn.executemany("INSERT INTO full_blocks VALUES (?, ?, ?, ?, ?)", [
        (b1, b'\0' * 32, 1, 1, b''),
        (b2, b1, 2, 1, b''),
        (orphan1, b1, 2, 0, b''),
        (orphan2, orphan1, 3, 0, b''),
    ])
    conn.commit()
    conn.close()

    monkeypatch.setattr(CONF, 'DB_BLOCKCHAIN_RO', str(node_db))
    monkeypatch.setattr(WDB.ReorgScanner, '_timestamp_at', staticmethod(lambda _conn, _h: 1700000000))

    scanner = WDB.ReorgScanner(db_path=save_db)
    assert not scanner.is_running()
    assert scanner.start() is True
    scanner._thread.join(timeout=5)
    assert not scanner.is_running()
    assert scanner.error is None
    assert scanner.scanned_height == 2
    assert scanner.last_scan > 0
    assert len(scanner.orphans) == 2
    assert len(scanner.forks) == 1
    assert scanner.forks[0].tip_hash == orphan2
    assert scanner.forks[0].depth == 2
    assert scanner.forks[0].timestamp == 1700000000

    # while lock is held, is_running() is True and start() does not spawn a second thread
    scanner.lock.acquire()
    try:
        assert scanner.is_running() is True
        assert scanner.start() is False
    finally:
        scanner.lock.release()
    assert scanner.is_running() is False

    # a fresh scanner calling _load() gets forks immediately alongside scanned_height
    fresh = WDB.ReorgScanner(db_path=save_db)
    db_conn = WDB.get_connection(str(node_db))
    save_conn = WDB.get_connection(str(save_db))
    try:
        WDB.create_full_node_db(save_conn)
        fresh._load(db_conn, save_conn)
    finally:
        db_conn.close()
        save_conn.close()
    assert fresh.scanned_height == 2
    assert len(fresh.forks) == 1
    assert fresh.forks[0].tip_hash == orphan2
    assert fresh.forks[0].depth == 2
    assert fresh.forks[0].timestamp == 1700000000


def test_create_button_disabled_hides_from_focus_and_restores(monkeypatch):
    import curses
    import src.ELEMENTStiller as ELEMENTS
    import src.UIgraph as UIgraph

    class FakeScr:
        def addstr(self, *_args):
            pass

    monkeypatch.setattr(curses, 'color_pair', lambda p: p)
    monkeypatch.setattr(UIgraph, 'customColors_findByValue', lambda _c, v: (10, 20, 30))
    monkeypatch.setattr(UIgraph, 'customColorsPairs_findByValue', lambda _c, _p: ((200, 200, 200), (20, 120, 20)))
    monkeypatch.setattr(UIgraph, 'addCustomColor', lambda _rgb, _c: 1)
    monkeypatch.setattr(UIgraph, 'addCustomColorTuple', lambda _tup, _c: 1)

    ss = SimpleNamespace(
        scopes={}, activeScope=None, lock=threading.Lock(), running_threads=[],
        colors={'tab_soft': 1, 'mid_gray': 2, 'background': 3, 'gray': 4},
        colorPairs={'xch': 5}, cursesColors={}, scope_exec_args=[],
    )
    parent = Scope('parent', None, ss)
    action = lambda *_a: None
    scr = FakeScr()

    # active initially
    btn = ELEMENTS.create_button(scr, ss, parent, 'resume', UIgraph.Point(0, 0),
                                 custom_scope_function=action, button_type='execution', disabled=False)
    assert btn.visible is True
    assert btn.exec is action
    ss.activeScope = btn
    btn.data['pressed_enter'] = True

    # disabling drops focus, clears pressed_enter, hides from navigation, clears exec
    btn = ELEMENTS.create_button(scr, ss, parent, 'resume', UIgraph.Point(0, 0),
                                 custom_scope_function=action, button_type='execution', disabled=True)
    assert btn.visible is False
    assert btn.exec is None
    assert 'pressed_enter' not in btn.data
    assert ss.activeScope is parent

    # re-enabling restores visibility and exec
    btn = ELEMENTS.create_button(scr, ss, parent, 'resume', UIgraph.Point(0, 0),
                                 custom_scope_function=action, button_type='execution', disabled=False)
    assert btn.visible is True
    assert btn.exec is action


def test_loading_banner_state_delay_and_min_show():
    import src.UItiller as UI

    banner = UI.LoadingBannerState(show_after=0.5, min_show=1.0)
    fast = SimpleNamespace(name='fast query', _started_at=10.0)
    assert banner.update([fast], 10.0) == []
    assert banner.update([fast], 10.49) == []
    # finished before 0.5 s: never shown
    assert banner.update([], 10.50) == []

    # runs past 0.5 s then finishes at 0.6 s: shown at 0.55 s and held until 1.55 s
    slow = SimpleNamespace(name='splash offers', _started_at=20.0)
    assert banner.update([slow], 20.4) == []
    assert banner.update([slow], 20.55) == ['splash offers']
    assert banner.update([], 20.6) == ['splash offers']
    assert banner.update([], 21.54) == ['splash offers']
    assert banner.update([], 21.55) == []

    # long-running thread hides immediately once finished after >1 s shown
    long_t = SimpleNamespace(name='long scan', _started_at=30.0)
    assert banner.update([long_t], 30.5) == ['long scan']
    assert banner.update([long_t], 33.0) == ['long scan']
    assert banner.update([], 33.1) == []

    # fallback when thread lacks _started_at uses first-seen time
    no_ts = SimpleNamespace(name='other thread')
    assert banner.update([no_ts], 40.0) == []
    assert banner.update([no_ts], 40.49) == []
    assert banner.update([no_ts], 40.5) == ['other thread']
