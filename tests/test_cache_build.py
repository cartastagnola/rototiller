"""The address cache on a small fake node DB: the two-phase build, the new blocks, a reorg"""
import sqlite3

import pytest

from src import CONFtiller as CONF
from src import TYPEStiller as TYPES
from src import WDBtiller as W

A = b'\xaa' * 32  # the address followed
OTHER = b'\x0b' * 32


def coin_id(n):
    return bytes([n]) * 32


def amount(n):
    return n.to_bytes(8, 'big')


class FakeNode:
    """A node DB with what the cache reads: coin_record, hints, full_blocks (main chain or not)"""

    def __init__(self, path):
        self.path = path
        conn = sqlite3.connect(path)
        conn.execute("PRAGMA journal_mode=WAL")  # as the node's: the read-only connections expect it
        conn.executescript("""
            CREATE TABLE coin_record(coin_name blob PRIMARY KEY, confirmed_index bigint, spent_index bigint,
                                     coinbase int, puzzle_hash blob, coin_parent blob, amount blob, timestamp bigint);
            CREATE INDEX coin_confirmed_index on coin_record(confirmed_index);
            CREATE INDEX coin_spent_index on coin_record(spent_index);
            CREATE INDEX coin_puzzle_hash on coin_record(puzzle_hash);
            CREATE INDEX coin_parent_index on coin_record(coin_parent);
            CREATE TABLE hints(coin_id blob, hint blob, UNIQUE (coin_id, hint));
            CREATE INDEX hint_index on hints(hint);
            CREATE TABLE full_blocks(header_hash blob PRIMARY KEY, height bigint, in_main_chain tinyint,
                                     block_record blob);
        """)
        conn.commit()
        conn.close()
        self.reward = 100  # ids of the reward coins: one per block, it gives the block its time

    def run(self, sql, args=()):
        conn = sqlite3.connect(self.path)
        conn.execute(sql, args)
        conn.commit()
        conn.close()

    def block(self, height, fork=b'm'):
        self.run("INSERT INTO full_blocks VALUES (?, ?, 1, NULL)", (fork + bytes([height]) * 31, height))
        self.reward += 1
        self.coin(self.reward, height, OTHER, b'\x00' * 32, 1, coinbase=1)

    def coin(self, n, height, puzzle_hash, parent, value, coinbase=0, hint=None):
        self.run("INSERT INTO coin_record VALUES (?, ?, 0, ?, ?, ?, ?, ?)",
                 (coin_id(n), height, coinbase, puzzle_hash, parent, amount(value), 1000 + height * 10))
        if hint:
            self.run("INSERT INTO hints VALUES (?, ?)", (coin_id(n), hint))

    def spend(self, n, height):
        self.run("UPDATE coin_record SET spent_index = ? WHERE coin_name = ?", (height, coin_id(n)))


@pytest.fixture
def node(tmp_path, monkeypatch):
    fake = FakeNode(tmp_path / 'node.sqlite')
    monkeypatch.setattr(CONF, 'DB_BLOCKCHAIN_RO', f"file:{fake.path}?mode=ro")
    monkeypatch.setattr(CONF, 'DB_CACHED_BLOCKCHAIN', tmp_path / 'cache.db')
    monkeypatch.setattr(CONF, 'DB_FOLDER', tmp_path)  # the build locks (db/cache_build_*.lock)
    monkeypatch.setattr(W.CacheUpdater, 'fetch_memos', lambda self, puzzle_hashes: None)  # no node RPC here
    cache = W.get_connection(CONF.DB_CACHED_BLOCKCHAIN)
    W.create_cache_blockchain_db(cache)
    cache.close()
    return fake


def rows_of(cache_path, puzzle_hash=A):
    conn = sqlite3.connect(cache_path)
    rows = sorted(conn.execute("SELECT coin_name, confirmed_index, spent_index, puzzle_hash, coin_parent, amount, "
                               "timestamp, record_type, parent_puzzle_hash, child_count, hint FROM cached_coin_record "
                               "WHERE puzzle_hash = ? OR parent_puzzle_hash = ?", (puzzle_hash, puzzle_hash)))
    info = conn.execute("SELECT balance, total_coin_count, unspent_coin_count FROM cached_address_info "
                        "WHERE puzzle_hash = ?", (puzzle_hash,)).fetchone()
    conn.close()
    return rows, info


def fresh_build(node, tmp_path):
    """The cache of A built from scratch on the node as it is now"""
    path = tmp_path / 'fresh.db'
    if path.exists():
        path.unlink()
    db = W.get_connection(CONF.DB_BLOCKCHAIN_RO)
    cache = sqlite3.connect(path)
    W.create_cache_blockchain_db(cache)
    W.FetchMaker.cache_fetcher(db, cache, A)
    W.refresh_cache_address_info(cache, A)
    cache.close()
    return rows_of(path)


def history(path):
    conn = sqlite3.connect(path)
    heights = [h for (h,) in conn.execute("SELECT height FROM cached_sync_history ORDER BY height")]
    conn.close()
    return heights


def test_two_phases_and_new_blocks_give_the_same_cache_as_a_fresh_build(node, tmp_path):
    for h in range(1, 6):
        node.block(h)
    node.coin(1, 1, OTHER, coin_id(200), 50)            # a coin of another address
    node.coin(2, 2, A, coin_id(1), 30, hint=A)          # A gets 30 from it (hinted)
    node.spend(1, 2)
    node.coin(3, 3, A, coin_id(200), 20)
    updater = W.CacheUpdater()
    progress = []
    updater.build_address(A, callback=lambda *p: progress.append(p))
    assert progress[0][2] == 'coins' and progress[-1][2] == 'details'
    W.refresh_cache_address_info(sqlite3.connect(CONF.DB_CACHED_BLOCKCHAIN), A)

    # new blocks: coin 2 spent with a child to OTHER, coin 3 spent with no child (a phantom)
    for h in (6, 7):
        node.block(h)
    node.spend(2, 6)
    node.coin(4, 6, OTHER, coin_id(2), 30)
    node.spend(3, 7)
    updater.sync()

    rows, info = rows_of(CONF.DB_CACHED_BLOCKCHAIN)
    assert (rows, info) == fresh_build(node, tmp_path)
    kinds = {r[0]: r[7] for r in rows}
    assert kinds[coin_id(4)] == TYPES.CacheCoinRecordType.CHILD
    phantom = [r for r in rows if r[7] == TYPES.CacheCoinRecordType.PHANTOM_SPENT]
    assert len(phantom) == 1 and phantom[0][6] == 1000 + 7 * 10  # the time of the block where it was spent
    assert info == (0, 2, 0)
    assert history(CONF.DB_CACHED_BLOCKCHAIN) == [7]


def test_a_reorg_rolls_back_to_the_fork_and_reads_the_new_chain(node, tmp_path):
    for h in range(1, 4):
        node.block(h)
    node.coin(1, 2, A, coin_id(200), 40)
    updater = W.CacheUpdater()
    updater.build_address(A)
    W.refresh_cache_address_info(sqlite3.connect(CONF.DB_CACHED_BLOCKCHAIN), A)
    for h in range(4, 8):  # one block a pass: each one in the history
        node.block(h)
        if h == 6:
            node.coin(5, 6, A, coin_id(200), 7)  # on the chain that will be orphaned
            node.spend(1, 6)
        updater.sync()
    assert history(CONF.DB_CACHED_BLOCKCHAIN) == [4, 5, 6, 7]

    # reorg at 6: blocks 6 and 7 orphaned, the new chain spends coin 1 at 7 instead and has coin 6
    node.run("UPDATE full_blocks SET in_main_chain = 0 WHERE height >= 6")
    node.run("DELETE FROM coin_record WHERE confirmed_index >= 6")
    node.run("UPDATE coin_record SET spent_index = 0 WHERE spent_index >= 6")
    for h in (6, 7, 8):
        node.block(h, fork=b'n')
    node.coin(6, 8, A, coin_id(200), 9)
    node.spend(1, 7)
    updater.sync()

    rows, info = rows_of(CONF.DB_CACHED_BLOCKCHAIN)
    assert (rows, info) == fresh_build(node, tmp_path)
    assert coin_id(5) not in {r[0] for r in rows}  # the coin of the orphaned chain is gone
    assert history(CONF.DB_CACHED_BLOCKCHAIN) == [4, 5, 8]  # the fork was found at 5, not 32 blocks back


def test_the_phantoms_at_an_orphan_height_get_the_main_chain_time(node, tmp_path):
    node.block(1)
    node.block(2)
    node.run("INSERT INTO full_blocks VALUES (?, 2, 0, NULL)", (b'o' * 32,))  # an orphan at height 2
    cache = sqlite3.connect(CONF.DB_CACHED_BLOCKCHAIN)
    cache.execute("INSERT INTO cached_coin_record (coin_name, confirmed_index, spent_index, puzzle_hash, "
                  "timestamp, record_type, parent_puzzle_hash) VALUES (?, 2, 2, ?, 999, ?, ?)",
                  (coin_id(9), bytes(32), TYPES.CacheCoinRecordType.PHANTOM_SPENT, A))
    cache.commit()
    db = W.get_connection(CONF.DB_BLOCKCHAIN_RO)
    assert W.fix_orphan_phantom_timestamps(db, cache) == 1
    assert cache.execute("SELECT timestamp FROM cached_coin_record").fetchone()[0] == 1000 + 2 * 10
