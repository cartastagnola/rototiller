"""The hinted puzzle hashes of the address viewer: the cache keeps the puzzle read from the chain
(WDB.HintedPuzzle), the type and label are computed when shown, so they follow the catalog"""
import sqlite3

import src.PUZZLEtiller as PUZ
import src.SCANtiller as SCAN
import src.SCREENStiller as SCREENS
import src.WDBtiller as WDB
from chia.types.blockchain_format.program import Program as PyProgram

STANDARD = 'e9aaa49f45bad5c889b86ee3341550c155cfdd10c3a6757de618d20612fffd52'


def standard_reveal() -> bytes:
    return bytes(PUZ.catalog_program(STANDARD).curry(PyProgram.to(b'\x01' * 48)))


def test_an_old_cache_gets_the_columns_and_its_old_rows_are_read_again(tmp_path):
    conn = sqlite3.connect(tmp_path / 'cache.db')
    conn.execute("CREATE TABLE cached_hinted_puzzle_type (puzzle_hash BLOB PRIMARY KEY, puzzle_type TEXT, "
                 "metadata BLOB, layered_name TEXT, verified INT)")  # as before 2026-12-04
    conn.execute("INSERT INTO cached_hinted_puzzle_type VALUES (?, 'CAT', ?, 'old label', 1)", (b'a' * 32, b't' * 32))
    WDB.create_cache_blockchain_db(conn)
    assert WDB.load_hinted_puzzle_types(conn) == {}  # no reveal: read again from the node
    hinted = WDB.HintedPuzzle(standard_reveal(), False, None, False)
    WDB.save_hinted_puzzle_type(conn, b'a' * 32, hinted)
    assert WDB.load_hinted_puzzle_types(conn) == {b'a' * 32: hinted}
    # an older roto reads the type and label as classified when saved
    old = conn.execute("SELECT puzzle_type, layered_name FROM cached_hinted_puzzle_type").fetchone()
    assert old == tuple(WDB.classify_hinted_reveal(hinted).values())


def test_the_label_from_its_own_puzzle_only_the_type_from_its_parent():
    reveal = standard_reveal()
    fingerprint, _ = SCAN.classify_puzzle(PyProgram.from_bytes(reveal))
    own = WDB.classify_hinted_reveal(WDB.HintedPuzzle(reveal, False, None, False))
    assert own['label'] == SCAN.catalog_classification(fingerprint, reveal)['label']
    parent = WDB.classify_hinted_reveal(WDB.HintedPuzzle(reveal, True, None, False))
    assert parent['puzzle_type'] == own['puzzle_type']
    assert parent['label'] == (PUZ.value_label('puzzle_type', own['puzzle_type']) if own['puzzle_type'] else None)


def test_a_puzzle_read_from_a_parent_is_read_again_once_a_coin_is_spent():
    own, parent = (WDB.HintedPuzzle(b'r', of_parent, None, False) for of_parent in (False, True))
    group = lambda h, spent: {'puzzle_hash': h, 'spent_coin': (b'c', 5) if spent else None}
    groups = [group(b'new', False), group(b'own', True), group(b'parent', False), group(b'parent spent', True)]
    types = {b'own': own, b'parent': parent, b'parent spent': parent}
    assert [g['puzzle_hash'] for g in SCREENS.hinted_to_read(groups, types)] == [b'new', b'parent spent']


def test_only_the_hinted_groups_shown_are_read_and_labelled(monkeypatch):
    groups = [{'puzzle_hash': h, 'unspent': n, 'spent_coin': (b'c', 5)} for h, n in ((b'now', 1), (b'old', 0))]
    read = []

    class Conn:
        def close(self):
            pass
    monkeypatch.setattr(WDB, 'get_connection', lambda path: Conn())
    monkeypatch.setattr(WDB.FetchMaker, 'get_hinted_groups', lambda path, hint: groups)
    monkeypatch.setattr(WDB, 'load_hinted_puzzle_types', lambda conn: {})
    monkeypatch.setattr(WDB, 'save_hinted_puzzle_type', lambda *args: None)
    monkeypatch.setattr(WDB, 'classify_hinted_group',
                        lambda hint, g: read.append(g['puzzle_hash']) or WDB.HintedPuzzle(b'r', False, None, False))
    monkeypatch.setattr(WDB, 'classify_hinted_reveal', lambda hinted: {'puzzle_type': None, 'label': 'x'})
    loaders = SCREENS.AddressLoaders()
    loaders.puzzle_hash = b'a' * 32
    SCREENS.load_hinted_groups(loaders)
    assert read == [b'now'] and loaders.hinted_progress is None
    loaders.hinted_show_spent = True  # s
    monkeypatch.setattr(WDB, 'load_hinted_puzzle_types', lambda conn: {b'now': WDB.HintedPuzzle(b'r', False, None, False)})
    SCREENS.load_hinted_groups(loaders)
    assert read == [b'now', b'old']


def test_a_label_is_computed_again_only_when_the_catalog_or_the_puzzle_changed(monkeypatch):
    calls = []
    monkeypatch.setattr(WDB, 'classify_hinted_reveal',
                        lambda hinted: calls.append(hinted) or {'puzzle_type': None, 'label': 'x'})
    loaders = SCREENS.AddressLoaders()
    hinted, changed = WDB.HintedPuzzle(b'r', True, None, False), WDB.HintedPuzzle(b'r', False, None, False)
    for h in (hinted, hinted, changed):
        SCREENS.hinted_class(loaders, b'p', h)
    assert calls == [hinted, changed]
    PUZ.bump_catalog_generation()
    SCREENS.hinted_class(loaders, b'p', changed)
    assert calls == [hinted, changed, changed]


def test_a_spent_coin_not_hinted_here_shows_the_puzzle_of_its_puzzle_hash(tmp_path):
    path = tmp_path / 'node.db'
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE coin_record (coin_name BLOB PRIMARY KEY, confirmed_index INT, spent_index INT, "
                 "puzzle_hash BLOB, coin_parent BLOB, amount BLOB)")
    conn.execute("CREATE TABLE hints (coin_id BLOB, hint BLOB)")
    one = (1).to_bytes(8, 'big')
    conn.executemany("INSERT INTO coin_record VALUES (?, ?, ?, ?, ?, ?)",
                     [(b'mine', 10, 0, b'mirror', b'p1', one), (b'other', 5, 8, b'mirror', b'p2', one)])
    conn.execute("INSERT INTO hints VALUES (?, ?)", (b'mine', b'store'))
    conn.commit()
    conn.close()
    [group] = WDB.FetchMaker.get_hinted_groups(f"file:{path}?mode=ro", b'store')
    assert group['spent_coin'] == (b'other', 8)
    assert (group['coins'], group['unspent']) == (1, 1)  # the counts: only the coins hinted here


def test_a_datalayer_store_is_in_other_not_in_nft():
    assert SCREENS.hinted_tab_of('DATALAYER') == SCREENS.hinted_tab_of('DATALAYER_MIRROR') == 'OTHER'


def test_an_unspent_reward_coin_does_not_ask_the_node_for_its_parent(monkeypatch):
    """its parent is not a coin: the node call failed and the coin record showed its error"""
    from types import SimpleNamespace
    import src.PUZZLEtiller as PUZ

    def no_call(*args, **kwargs):
        raise AssertionError('called the node')
    monkeypatch.setattr(PUZ.RPC, 'call_rpc_node', no_call)
    coin = SimpleNamespace(spent_block_index=0, coinbase=True, coin=SimpleNamespace(puzzle_hash=bytes(32)))
    assert PUZ.coin_puzzle_data(coin)[1:] == ([], 'parent')
