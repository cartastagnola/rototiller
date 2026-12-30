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
    monkeypatch.setattr(CONF, 'DB_FOLDER', tmp_path)  # the queue lock (db/cache_queue.lock)
    # no memos here: no block in the fake DB, no node RPC
    monkeypatch.setattr(W, 'block_spends', lambda db_conn, height: {})
    monkeypatch.setattr(W.FetchMaker, 'memos_of_children', staticmethod(lambda parent, height, children: None))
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


def owner(updater):
    """The test runs the queue: it takes the owner lock (in the test folder) and loads the table"""
    assert updater.owner_lock.take()
    updater.owner = True
    updater.become_owner([])
    return updater


def run(updater, served=None):
    """The queue until it has nothing to do; served: the (address, stage) of each chunk"""
    while True:
        job = None if updater.sync_pending else updater.next_job()
        stage = job.stage if job else None
        if not updater.step():
            return
        if served is not None and job is not None:
            served.append((job.puzzle_hash, stage))


def new_block(updater):
    updater.on_new_block({'data': {'transaction_block': True}})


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
    updater = owner(W.CacheUpdater())
    updater.request(A)
    run(updater)
    assert updater.job_state(A) is None and updater.is_followed(A)

    # new blocks: coin 2 spent with a child to OTHER, coin 3 spent with no child (a phantom)
    for h in (6, 7):
        node.block(h)
    node.spend(2, 6)
    node.coin(4, 6, OTHER, coin_id(2), 30)
    node.spend(3, 7)
    new_block(updater)
    run(updater)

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
    updater = owner(W.CacheUpdater())
    updater.request(A)
    run(updater)
    for h in range(4, 8):  # one block a pass: each one in the history
        node.block(h)
        if h == 6:
            node.coin(5, 6, A, coin_id(200), 7)  # on the chain that will be orphaned
            node.spend(1, 6)
        new_block(updater)
        run(updater)
    assert history(CONF.DB_CACHED_BLOCKCHAIN) == [4, 5, 6, 7]

    # reorg at 6: blocks 6 and 7 orphaned, the new chain spends coin 1 at 7 instead and has coin 6
    node.run("UPDATE full_blocks SET in_main_chain = 0 WHERE height >= 6")
    node.run("DELETE FROM coin_record WHERE confirmed_index >= 6")
    node.run("UPDATE coin_record SET spent_index = 0 WHERE spent_index >= 6")
    for h in (6, 7, 8):
        node.block(h, fork=b'n')
    node.coin(6, 8, A, coin_id(200), 9)
    node.spend(1, 7)
    new_block(updater)
    run(updater)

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


def test_the_queue_gives_every_address_its_coins_first_then_turns_and_the_one_on_screen_first(node, monkeypatch):
    monkeypatch.setattr(W.FetchMaker, 'COINS_CHUNK', 1)  # a chunk a coin: the turns show
    monkeypatch.setattr(W.FetchMaker, 'DETAILS_CHUNK', 1)
    B = b'\xbb' * 32
    for h in range(1, 4):
        node.block(h)
    for n in range(1, 5):
        node.coin(n, 2, A, coin_id(200), n)  # A: 4 coins
    node.coin(10, 2, B, coin_id(200), 1)     # B: 1 coin
    updater = owner(W.CacheUpdater())
    updater.request(A)
    updater.request(B)
    run(updater, served := [])
    stages = [stage for _, stage in served]
    # every coin of both before any details, then the details
    assert stages.index(W.CacheStage.DETAILS) > max(i for i, st in enumerate(stages) if st == W.CacheStage.COINS)
    coins_of = [ph for ph, st in served if st == W.CacheStage.COINS]
    assert coins_of[:2] == [A, B]  # in turns: B does not wait for the 4 coins of A
    assert updater.job_state(A) is None and updater.job_state(B) is None

    # the address on screen goes first, whatever its stage
    C = b'\xcc' * 32
    node.coin(11, 3, C, coin_id(200), 1)
    for n in range(20, 24):
        node.coin(n, 3, A, coin_id(200), n)
    updater.remove(A)
    updater.request(A)
    updater.request(C)
    updater.focus_on(C)
    run(updater, served := [])
    assert [ph for ph, _ in served][:3] == [C, C, C]  # its coins, details, memos


def test_an_address_whose_build_failed_is_built_again_when_asked(node, monkeypatch):
    node.block(1)
    node.coin(1, 1, A, coin_id(200), 5)
    updater = owner(W.CacheUpdater())
    chunk = W.FetchMaker.coins_chunk

    def locked(*args):
        raise sqlite3.OperationalError('database is locked')
    monkeypatch.setattr(W.FetchMaker, 'coins_chunk', staticmethod(locked))
    updater.request(A)
    run(updater)
    assert updater.jobs[A].error == 'database is locked' and not updater.is_followed(A)

    monkeypatch.setattr(W.FetchMaker, 'coins_chunk', staticmethod(chunk))
    run(updater)
    assert not updater.is_followed(A)  # not by itself
    updater.request(A)
    run(updater)
    assert updater.is_followed(A) and rows_of(CONF.DB_CACHED_BLOCKCHAIN)[1][0] == 5


def test_a_link_is_built_again_each_time_it_is_opened(node, tmp_path):
    for h in (1, 2, 3):
        node.block(h)
    node.coin(1, 1, A, coin_id(200), 5)
    updater = owner(W.CacheUpdater())
    updater.request(A, follow=False)
    run(updater)
    assert not updater.is_followed(A)

    node.spend(1, 2)  # as many coins as before, one spent
    updater.request(A, follow=False)
    run(updater)
    assert rows_of(CONF.DB_CACHED_BLOCKCHAIN) == fresh_build(node, tmp_path)

    node.coin(2, 3, A, coin_id(200), 7)
    updater.request(A, follow=False)
    run(updater)
    assert rows_of(CONF.DB_CACHED_BLOCKCHAIN) == fresh_build(node, tmp_path)
    assert not updater.is_followed(A)


def test_a_request_written_while_the_others_are_read_is_kept(node, monkeypatch):
    B = b'\xbb' * 32
    updater = owner(W.CacheUpdater())
    other = W.CacheUpdater()  # another process: not the owner
    other.request(A)
    connect = W.get_connection

    class Racing:
        """the other process asks for B just after the read"""
        def __init__(self, conn):
            self.conn = conn

        def execute(self, sql, *args):
            result = self.conn.execute(sql, *args)
            if sql.startswith("SELECT puzzle_hash, follow"):
                rows = result.fetchall()
                monkeypatch.setattr(W, 'get_connection', connect)
                other.request(B)
                return type('Rows', (), {'fetchall': lambda self: rows})()
            return result

        def __getattr__(self, name):
            return getattr(self.conn, name)
    monkeypatch.setattr(W, 'get_connection', lambda path: Racing(connect(path)))
    updater.take_requests()
    assert set(updater.jobs) == {A}
    updater.take_requests()
    assert set(updater.jobs) == {A, B}


def test_the_queue_starts_again_after_an_error_of_its_start(node, monkeypatch):
    class Stop(BaseException):
        """ends the endless loop"""
    updater = W.CacheUpdater()
    become_owner, tries = updater.become_owner, []

    def locked_once(watchlist):
        tries.append(1)
        if len(tries) == 1:
            raise sqlite3.OperationalError('database is locked')
        become_owner(watchlist)

    def step():
        raise Stop
    monkeypatch.setattr(updater, 'become_owner', locked_once)
    monkeypatch.setattr(updater, 'step', step)
    monkeypatch.setattr(updater.wake, 'wait', lambda seconds: None)
    with pytest.raises(Stop):
        updater.start([A])
    assert len(tries) == 2 and A in updater.jobs


def test_the_node_is_read_in_parts_with_the_same_result(node, tmp_path, monkeypatch):
    node.block(1)
    node.block(2)
    node.coin(1, 1, OTHER, b'\x00' * 32, 900)
    for n in range(2, 42):  # 40 coins of the address, a child each second one
        node.coin(n, 1, A, coin_id(1), n, hint=A if n % 3 == 0 else None)
        if n % 2 == 0:
            node.spend(n, 2)
            node.coin(n + 150, 2, OTHER, coin_id(n), n)
    in_turn = fresh_build(node, tmp_path)
    total = W.FetchMaker.get_total_amount_and_count_from_puzzle_hash(CONF.DB_BLOCKCHAIN_RO, A)
    assert total[:3] == (sum(range(3, 42, 2)), 20, 40)
    readers = []
    real = W.FetchMaker.read_details
    monkeypatch.setattr(W.FetchMaker, 'read_details', staticmethod(lambda conn, rows: readers.append(len(rows)) or real(conn, rows)))
    monkeypatch.setattr(W, 'NODE_READERS_FROM', 1)
    monkeypatch.setattr(W.FetchMaker, 'FIRST_CHUNK', 7)
    assert fresh_build(node, tmp_path) == in_turn
    assert readers == [5] * 8  # 40 coins in 8 parts, none twice


def test_an_address_without_coins_has_no_balance(node):
    node.block(1)
    assert W.FetchMaker.get_total_amount_and_count_from_puzzle_hash(CONF.DB_BLOCKCHAIN_RO, A) == (0, 0, 0, 1)


def test_a_new_cache_does_not_look_for_the_orphan_blocks():
    cache = sqlite3.connect(':memory:')
    cache.execute("CREATE TABLE cached_coin_record (record_type INTEGER)")
    assert W.fix_orphan_phantom_timestamps(None, cache) == 0  # the node DB is not read
