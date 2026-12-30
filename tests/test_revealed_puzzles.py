"""What the solution of a spend says was done (the puzzle a 1-of-n runs, the solution actions): read, counted a block at a time beside
the fingerprint, shown under the puzzle in the all puzzles view and on its spent as page"""
import sqlite3
from types import SimpleNamespace

import pytest
from chia.types.blockchain_format.coin import Coin
from chia.types.blockchain_format.program import Program
from chia.wallet.util.merkle_tree import MerkleTree

from src import CONFtiller as CONF, PUZZLEtiller as PUZ, SCANtiller as SCAN, SCREENStiller as SCREENS

STANDARD = 'e9aaa49f45bad5c889b86ee3341550c155cfdd10c3a6757de618d20612fffd52'
P2_PUZZLE_HASH = '13e29a62b42cd2ef72a79e4bacdc59733ca6310d65af83d349360d36ec622363'
AUGMENTED = PUZ.AUGMENTED_CONDITION_MOD_HASHES[0]


def standard():
    return PUZ.catalog_program(STANDARD).curry(Program.to(b'\x01' * 48))


def timed(opcode, inner):
    return PUZ.catalog_program(AUGMENTED).curry(Program.to([opcode, 100]), inner)


LEAVES = {'clawback return': PUZ.catalog_program(P2_PUZZLE_HASH).curry(Program.to(b'\x02' * 32)),
          'clawback claim': timed(80, standard()), 'timed: after a date': timed(81, standard()),
          'timed: before a date': timed(85, standard()), "owner's direct spend": standard(),
          'partial offer fill': PUZ.catalog_program(PUZ.PARTIAL_OFFER_MOD_HASH).curry(Program.to(7)),
          'quoted conditions': Program.to((1, [[51, b'\x03' * 32, 5]]))}


def spend(name, leaves=None, wrap=lambda solution: solution):
    """A spend of a 1-of-n of these leaves, through the one of this name"""
    leaves = leaves or list(LEAVES.values())
    leaf = LEAVES[name]
    tree = MerkleTree([p.get_tree_hash() for p in leaves])
    puzzle = PUZ.catalog_program(PUZ.P2_1_OF_N_MOD_HASH).curry(tree.calculate_root())
    path, proof = tree.generate_proof(leaf.get_tree_hash())
    solution = wrap(Program.to([(path, proof[0] if proof and isinstance(proof[0], list) else proof), leaf, []]))
    return SimpleNamespace(coin=Coin(b'\x04' * 32, puzzle.get_tree_hash(), 1), puzzle_reveal=puzzle, solution=solution)


@pytest.mark.parametrize('name', LEAVES)
def test_the_revealed_puzzle_is_read_and_named(name):
    for wrap in (lambda s: s, lambda s: Program.to([s, [1, 2], b'\x05' * 32])):  # alone, inside another layer
        s = spend(name, wrap=wrap)
        assert PUZ.revealed_label(SCAN.spend_revealed_puzzle(s)) == name


def test_a_puzzle_that_is_not_of_the_root_is_not_read():
    s = spend('clawback return')
    s.solution = Program.to([(0, [b'\x06' * 32]), standard(), []])
    assert SCAN.spend_revealed_puzzle(s) == PUZ.REVEALED_NOT_READ
    s.solution = Program.to(5)
    assert SCAN.spend_revealed_puzzle(s) == PUZ.REVEALED_NOT_READ


def scanned(heights):
    result, cache = SCAN.ScanResult(), {}
    for height, names in heights.items():
        result.add_block(height, 1000 + height, [spend(n) for n in names], cache)
    return result


def reveals(conn):
    return {(h, PUZ.revealed_label(r)): n for h, r, n in
            conn.execute("SELECT height, revealed, spends FROM puzzle_reveals_blocks")}


@pytest.fixture
def conn():
    conn = sqlite3.connect(':memory:')
    SCAN.create_puzzles_db(conn)
    return conn


def test_a_scan_counts_them_and_a_rollback_takes_them_out(conn):
    SCAN.write_scan_result(conn, scanned({10: ['clawback claim', 'clawback claim', 'clawback return'], 11: ['clawback return']}))
    assert conn.execute("SELECT COUNT(*) FROM puzzles").fetchone() == (1,)  # one fingerprint
    assert reveals(conn) == {(10, 'clawback claim'): 2, (10, 'clawback return'): 1, (11, 'clawback return'): 1}
    (fingerprint, labels), = SCAN.revealed_counts(conn).items()
    assert labels == [('clawback claim', 2), ('clawback return', 2)]
    assert SCAN.revealed_counts(conn, 11) == {fingerprint: [('clawback return', 1)]}
    assert [r[:4] for r in SCAN.revealed_rows(conn, fingerprint)] == [('clawback claim', 2, 10, 10), ('clawback return', 2, 10, 11)]
    SCAN.remove_heights(conn, 11, 12)
    assert reveals(conn) == {(10, 'clawback claim'): 2, (10, 'clawback return'): 1}


def test_the_old_blocks_are_filled_once(conn, monkeypatch):
    blocks = {10: ['clawback claim', 'clawback return'], 11: ['clawback return']}
    SCAN.write_scan_result(conn, scanned(blocks))
    conn.execute("DELETE FROM puzzle_reveals_blocks")
    conn.commit()
    monkeypatch.setattr(SCAN, 'spends_at_height', lambda node, h, refs: dict(enumerate(spend(n) for n in blocks[h])))
    todo = SCAN.missing_reveals(conn)
    assert sorted(todo) == [10, 11]
    assert SCAN.fill_reveals(conn, None, todo, 0) == 0 and len(todo) == 2  # no time: nothing lost
    conn.execute("DELETE FROM puzzle_spends_blocks WHERE height = 11")  # rolled back meanwhile
    assert SCAN.fill_reveals(conn, None, todo, 60) == 2 and todo == {}
    assert reveals(conn) == {(10, 'clawback claim'): 1, (10, 'clawback return'): 1}
    assert SCAN.missing_reveals(conn) == {}


def test_rows_merged_by_refingerprint_keep_them(tmp_path, monkeypatch):
    monkeypatch.setattr(CONF, 'DB_FOLDER', tmp_path)
    conn = sqlite3.connect(tmp_path / 'puzzles.db')
    SCAN.create_puzzles_db(conn)
    SCAN.write_scan_result(conn, scanned({10: ['clawback claim']}))
    conn.execute("INSERT INTO puzzles (id, layered_puzzle_fingerprint, sub_puzzle_hashes, seen_count, first_height, last_height, "
                 "example_puzzle_reveal) SELECT 99, 'stale', '[]', 2, 10, 10, example_puzzle_reveal FROM puzzles")
    conn.execute("INSERT INTO puzzle_spends_blocks VALUES (99, 10, 2)")
    conn.execute("INSERT INTO puzzle_reveals_blocks SELECT 99, height, revealed, 2 FROM puzzle_reveals_blocks")
    conn.commit()
    SCAN.refingerprint(conn, write=True, log=lambda text: None)
    assert conn.execute("SELECT COUNT(DISTINCT puzzle_id), SUM(spends) FROM puzzle_reveals_blocks").fetchone() == (1, 3)


def test_the_rows_of_the_screens():
    rows, keys = SCREENS.revealed_sub_rows('fp', [('clawback claim', 1200), ('clawback return', 3)], 11)
    assert [r[0] for r in rows] == ['├ [clawback claim]', '└ [clawback return]'] and rows[0][8] == '1,200'
    assert all(len(r) == 11 for r in rows) and keys == ['fp' + SCREENS.REVEALED_ROW] * 2
    table = SCREENS.revealed_table([('clawback claim', 3, 10, 12, ['a', 'b'])], 4)
    assert table == [['[clawback claim]', '3', '75.0%', '10', '12', 'a, b'], ['not read', '1', '25.0%', '', '', '']]


# --- the solution actions -----------------------------------------------------------------------

def rules(monkeypatch, swap='07' * 40, generation=[0]):
    """Two solution actions of the standard transaction, each a program of 40 bytes in the solution"""
    entry = lambda name, program: dict(root='Pool', name=name, layers=[[STANDARD]],
                                       solution_puzzles=[[Program.to(bytes.fromhex(program)).get_tree_hash().hex()]])
    monkeypatch.setattr(CONF, 'SPEND_BUNDLE_OVERRIDES',
                        {'solution_actions': {'pool_swap': entry('swap', swap), 'pool_fees': entry('collect fees', '08' * 40)}})
    generation[0] -= 1
    monkeypatch.setattr(PUZ, 'catalog_generation', lambda g=generation[0]: g)


def action_spend(*programs):
    return SimpleNamespace(coin=Coin(b'\x04' * 32, standard().get_tree_hash(), 1), puzzle_reveal=standard(),
                           solution=Program.to([bytes([p]) * 40 for p in programs]))


def test_a_spend_is_counted_once_under_its_actions_together(conn, monkeypatch):
    rules(monkeypatch)
    result = SCAN.ScanResult()
    result.add_block(10, 1010, [action_spend(7), action_spend(7, 7, 8), action_spend(9), action_spend(8, 7)], {})
    SCAN.write_scan_result(conn, result)
    assert SCAN.revealed_counts(conn) == {STANDARD: [('collect fees + swap', 2), ('no known action', 1), ('swap', 1)]}


def test_nothing_to_show_when_no_action_is_known(conn, monkeypatch):
    rules(monkeypatch)
    result = SCAN.ScanResult()
    result.add_block(10, 1010, [action_spend(9)], {})
    SCAN.write_scan_result(conn, result)
    assert SCAN.revealed_counts(conn) == {} and SCAN.missing_reveals(conn) == {}


def test_a_changed_rule_reads_its_puzzle_again(conn, monkeypatch):
    rules(monkeypatch)
    blocks = {10: [action_spend(7), spend('clawback return')], 11: [action_spend(9)]}
    monkeypatch.setattr(SCAN, 'spends_at_height', lambda node, h, refs: dict(enumerate(blocks[h])))
    result = SCAN.ScanResult()
    result.add_block(10, 1010, blocks[10], {})
    SCAN.write_scan_result(conn, result)
    assert SCAN.missing_reveals(conn) == {}
    rules(monkeypatch, swap='09' * 40)
    result = SCAN.ScanResult()
    result.add_block(11, 1011, blocks[11], {})
    SCAN.write_scan_result(conn, result)  # not beside the rows of the old rule
    ids = dict(conn.execute("SELECT layered_puzzle_fingerprint, id FROM puzzles"))
    todo = SCAN.missing_reveals(conn)
    assert todo == {10: [ids[STANDARD]], 11: [ids[STANDARD]]}  # the 1-of-n is not read again
    SCAN.fill_reveals(conn, None, todo, 60)
    assert SCAN.revealed_counts(conn)[STANDARD] == [('no known action', 1), ('swap', 1)]
    monkeypatch.setattr(CONF, 'SPEND_BUNDLE_OVERRIDES', {})
    monkeypatch.setattr(PUZ, 'catalog_generation', lambda: -999)
    assert SCAN.missing_reveals(conn) == {} and STANDARD not in SCAN.revealed_counts(conn)
