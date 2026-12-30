"""The addresses the coins of an address are hinted to (SCREENS.load_hint_addresses): all of them once,
then only the new coins, one read at a time"""
import sqlite3
import threading
from types import SimpleNamespace

import src.CONFtiller as CONF
import src.SCREENStiller as SCREENS
import src.WDBtiller as WDB

ADDRESS, ONE, TWO, THREE = (bytes([n]) * 32 for n in (1, 2, 3, 4))


def add_coin(conn, name: int, height: int, hint: bytes):
    conn.execute("INSERT INTO coin_record VALUES (?, ?, ?)", (bytes([name]) * 32, height, ADDRESS))
    conn.execute("INSERT INTO hints VALUES (?, ?)", (bytes([name]) * 32, hint))
    conn.commit()


def setup_dbs(tmp_path, monkeypatch):
    node, cache = tmp_path / 'node.db', tmp_path / 'cache.db'
    conn = sqlite3.connect(node)
    conn.executescript("""CREATE TABLE coin_record (coin_name BLOB PRIMARY KEY, confirmed_index INT, puzzle_hash BLOB);
        CREATE INDEX coin_confirmed_index ON coin_record (confirmed_index);
        CREATE TABLE hints (coin_id BLOB, hint BLOB);""")
    cached = sqlite3.connect(cache)
    cached.executescript("""CREATE TABLE cached_hint_addresses (puzzle_hash BLOB PRIMARY KEY, height INT, hints BLOB);
        CREATE TABLE cached_sync_state (height INT); CREATE TABLE cached_followed (puzzle_hash BLOB);
        CREATE TABLE cached_coin_record (coin_name BLOB, puzzle_hash BLOB, confirmed_index INT, spent_index INT, is_self INT);
        CREATE INDEX idx_cache_inbound ON cached_coin_record (puzzle_hash, confirmed_index, spent_index, is_self);""")
    monkeypatch.setattr(CONF, 'DB_BLOCKCHAIN_RO', str(node))
    monkeypatch.setattr(CONF, 'DB_CACHED_BLOCKCHAIN', str(cache))
    monkeypatch.setattr(WDB, 'get_connection', lambda path, *a, **k: sqlite3.connect(path))
    monkeypatch.setattr(SCREENS, 'HINTS_SAVE_FROM', -1)  # saved however fast
    return conn, cached


def test_all_once_then_the_new_coins(tmp_path, monkeypatch):
    node, cached = setup_dbs(tmp_path, monkeypatch)
    state, scope = SimpleNamespace(lock=threading.Lock()), SimpleNamespace(data={'hints': None})
    add_coin(node, 10, 1000, ONE)
    SCREENS.load_hint_addresses(state, scope, ADDRESS)
    assert scope.data['hints']['hashes'] == [ONE] and scope.data['hints']['done']
    assert WDB.load_hint_hashes(cached, ADDRESS) == ([ONE], 1000)

    # another opening, not followed: the saved ones and the coins of the new blocks
    monkeypatch.setattr(SCREENS, 'HINTS_SQL', 'not asked again')
    add_coin(node, 11, 2000, TWO)
    scope.data = {'hints': None}
    SCREENS.load_hint_addresses(state, scope, ADDRESS)
    assert scope.data['hints']['hashes'] == [ONE, TWO] and scope.data['hints']['height'] == 2000

    # followed: the new coins from the cache, up to its height
    monkeypatch.setattr(SCREENS, 'HINTS_SINCE_SQL', 'not asked')
    add_coin(node, 12, 3000, THREE)
    cached.execute("INSERT INTO cached_sync_state VALUES (3000)")
    cached.execute("INSERT INTO cached_followed VALUES (?)", (ADDRESS,))
    cached.execute("INSERT INTO cached_coin_record VALUES (?, ?, 3000, 0, 0)", (bytes([12]) * 32, ADDRESS))
    cached.commit()
    SCREENS.load_hint_addresses(state, scope, ADDRESS)
    assert scope.data['hints']['hashes'] == [ONE, TWO, THREE]
    assert WDB.load_hint_hashes(cached, ADDRESS) == ([ONE, TWO, THREE], 3000)


def test_an_address_without_hints_is_read_once(tmp_path, monkeypatch):
    node, _ = setup_dbs(tmp_path, monkeypatch)
    node.execute("INSERT INTO coin_record VALUES (?, 5, ?)", (bytes([9]) * 32, ADDRESS))
    node.commit()
    state, scope = SimpleNamespace(lock=threading.Lock()), SimpleNamespace(data={'hints': None})
    SCREENS.load_hint_addresses(state, scope, ADDRESS)
    assert scope.data['hints']['addresses'] == [] and scope.data['hints']['done']


def test_one_read_at_a_time(monkeypatch):
    """Blocks that come while it reads: one more read after it, never two together"""
    state, scope = SimpleNamespace(lock=threading.Lock()), SimpleNamespace(data={})
    reads, started, go = [], threading.Event(), threading.Event()

    def read(*args):
        reads.append(1)
        started.set()
        assert go.wait(5)
    monkeypatch.setattr(SCREENS, 'read_hint_addresses', read)
    first = threading.Thread(target=SCREENS.load_hint_addresses, args=(state, scope, ADDRESS))
    first.start()
    assert started.wait(5)
    for _ in range(3):  # three blocks: they do not wait and do not read
        SCREENS.load_hint_addresses(state, scope, ADDRESS)
    assert len(reads) == 1
    go.set()
    first.join(5)
    assert len(reads) == 2 and not scope.data['hints_loading']


def test_the_first_rows_before_the_count(tmp_path):
    """DataChunkLoader(count_later): the rows at once, the count when it is asked, once"""
    db, counts = str(tmp_path / 'rows.db'), []
    rows = [[n] for n in range(1000)]

    def count(conn):
        counts.append(1)
        return len(rows), rows[0], rows[-1]
    make = lambda later: WDB.DataChunkLoader(db, 't', 200, lambda conn, start, n: rows[start:start + n], count,
                                             count_later=later)
    loader = make(True)
    assert not counts and loader.total_row_count == 400 and loader.get_items_hot_chunks()[0][:400] == rows[:400]
    loader.count()
    assert (loader.total_row_count, loader.last_item, len(counts)) == (1000, rows[-1], 1)
    assert make(False).total_row_count == 1000 and len(counts) == 2
