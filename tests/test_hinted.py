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
