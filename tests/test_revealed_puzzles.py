"""What the solution of a spend says was done (the puzzle a 1-of-n runs, the solution actions): read, counted a block at a time beside
the fingerprint, shown under the puzzle in the all puzzles view and on its spend paths page"""
import sqlite3
from types import SimpleNamespace

import pytest
from chia.types.blockchain_format.coin import Coin
from chia.types.blockchain_format.program import Program
from chia.wallet.util.merkle_tree import MerkleTree

from src import CONFtiller as CONF, PUZZLEtiller as PUZ, SCANtiller as SCAN, SCREENStiller as SCREENS

STANDARD = 'e9aaa49f45bad5c889b86ee3341550c155cfdd10c3a6757de618d20612fffd52'
P2_PUZZLE_HASH = '13e29a62b42cd2ef72a79e4bacdc59733ca6310d65af83d349360d36ec622363'
AUGMENTED = CONF.SOLUTION_ACTION_OVERRIDES['revealed_puzzles']['augmented_conditions'][0]
CLAWBACK_1_OF_N = '07961b36c3dc53f472e06034a391704dff2c0f3088d3b1600f822e834280bfdc'
MIPS_M_OF_N = 'de27deb2ebc7f1e1b77e1d38cc2f9d90fbd54d4b13dd4e6fa1f659177e36ed4f'
REVOCATION = '00848115554ea674131f89f311707a959ad3f4647482648f3fe91ba289131f51'
BLS_MEMBER = '21a3ae8b3ce64d41ca98d6d8df8f465c9e1bfb19ab40284a5da8479ba7fade78'
SECP_MEMBER = '2b05daf134c9163acc8f2ac05b61f7d8328fca3dcc963154a28e89bcfc4dbfca'
SINGLESIG = 'afff1fd5e7a0e0d36831c61c41063584816adbf40f0ebda91b47e33a360c9ece'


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
    assert PUZ.revealed_label(PUZ.REVEALED_NOT_READ) == 'unreadable'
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
    table = SCREENS.revealed_table([('clawback claim', 3, 10, 12, ['a', 'b']), ('unreadable', 1, 13, 13, ['?'])], 6)
    assert table == [['[clawback claim]', '3', '50.0%', '10', '12', 'a, b'],
                     ['[unreadable]', '1', '16.7%', '13', '13', '?'],
                     ['not yet scanned', '2', '33.3%', '', '', '']]


def test_unknown_revealed_puzzles_keep_separate_short_hashes():
    h1, h2 = '11' * 32, '22' * 32
    assert PUZ.revealed_label(h1) == f'?{h1[:8]}'
    assert PUZ.revealed_label(h2) == f'?{h2[:8]}'
    assert PUZ.revealed_label(h1) != PUZ.revealed_label(h2)
    assert PUZ.revealed_label(f'revoked|{h1}') == f'revoked: ?{h1[:8]}'
    assert PUZ.revealed_label(f'normal|{h1}') == f'normal: ?{h1[:8]}'


def test_1_of_n_reversed_arg_order():
    leaf = LEAVES['clawback return']
    other = standard()
    tree = MerkleTree([leaf.get_tree_hash(), other.get_tree_hash()])
    puzzle = PUZ.catalog_program(CLAWBACK_1_OF_N).curry(tree.calculate_root())
    path, proof = tree.generate_proof(leaf.get_tree_hash())
    # clawback_primitive p2_1_of_n takes (puzzle, proof, inner_solution)
    sol = Program.to([leaf, (path, proof[0] if proof and isinstance(proof[0], list) else proof), []])
    assert PUZ.revealed_puzzles(CLAWBACK_1_OF_N, bytes(puzzle), bytes(sol)) == [P2_PUZZLE_HASH]
    assert PUZ.revealed_label(PUZ.revealed_puzzle(bytes(puzzle), bytes(sol))) == 'clawback return'


def test_m_of_n_extractor_reveals_all_used_members():
    m1 = PUZ.catalog_program(BLS_MEMBER).curry(Program.to(b'\x01' * 48))
    m2 = PUZ.catalog_program(SECP_MEMBER).curry(Program.to(b'\x02' * 33))
    m3 = standard()
    from chia.wallet.util.merkle_utils import sha256
    h1, h2, h3 = (sha256(b'\x01', p.get_tree_hash()) for p in (m1, m2, m3))
    left_branch = sha256(b'\x02', h1, h2)
    root = sha256(b'\x02', left_branch, h3)
    puzzle = PUZ.catalog_program(MIPS_M_OF_N).curry(2, root)
    # partially revealed merkle tree: reveal m1 and m2, keep h3 as hash
    leaf1 = Program.to((b'', [m1, []]))
    leaf2 = Program.to((b'', [m2, []]))
    member_proof = Program.to(((leaf1, leaf2), h3))
    sol = Program.to([b'\x09' * 32, member_proof])
    keys = PUZ.revealed_puzzles(MIPS_M_OF_N, bytes(puzzle), bytes(sol))
    assert sorted(keys) == sorted([BLS_MEMBER, SECP_MEMBER])
    assert SCAN.split_label('+'.join(sorted(keys))) == 'bls_member + secp256k1_member'
    # wrong M (or bad proof) yields unreadable
    bad_sol = Program.to([b'\x09' * 32, (leaf1, h3)])
    assert PUZ.revealed_puzzles(MIPS_M_OF_N, bytes(puzzle), bytes(bad_sol)) == [PUZ.REVEALED_NOT_READ]


def test_revocation_extractor_normal_and_revoked():
    hidden = PUZ.catalog_program(P2_PUZZLE_HASH).curry(Program.to(b'\x02' * 32))
    inner = standard()
    puzzle = PUZ.catalog_program(REVOCATION).curry(
        bytes.fromhex(REVOCATION), hidden.get_tree_hash(), inner.get_tree_hash())
    sol_revoked = Program.to([1, hidden, []])
    sol_normal = Program.to([0, inner, []])
    assert PUZ.revealed_puzzles(REVOCATION, bytes(puzzle), bytes(sol_revoked)) == [f'revoked|{P2_PUZZLE_HASH}']
    assert PUZ.revealed_label(f'revoked|{P2_PUZZLE_HASH}') == 'revoked: clawback return'
    assert PUZ.revealed_puzzles(REVOCATION, bytes(puzzle), bytes(sol_normal)) == [f'normal|{STANDARD}']
    assert PUZ.revealed_label(f'normal|{STANDARD}') == "normal: owner's direct spend"
    # wrong puzzle hash is unreadable
    sol_bad = Program.to([1, inner, []])
    assert PUZ.revealed_puzzles(REVOCATION, bytes(puzzle), bytes(sol_bad)) == [PUZ.REVEALED_NOT_READ]


def test_revealed_and_solution_actions_compose_without_duplicating_covered_rules(monkeypatch):
    # 1. clawback_return on p2_1_of_n must NOT be emitted twice
    s_ret = spend('clawback return')
    key_ret = SCAN.spend_split_key(PUZ.P2_1_OF_N_MOD_HASH, s_ret)
    assert key_ret == P2_PUZZLE_HASH
    assert SCAN.split_label(key_ret) == 'clawback return'

    # 2. A 1_of_n spend whose solution also triggers an unrelated solution_action emits both
    extra_bytes = b'\x11' * 40
    extra_hash = Program.to(extra_bytes).get_tree_hash().hex()
    monkeypatch.setattr(CONF, 'SOLUTION_ACTION_OVERRIDES', {
        **CONF.SOLUTION_ACTION_OVERRIDES,
        'solution_actions': {
            **CONF.SOLUTION_ACTION_OVERRIDES['solution_actions'],
            'extra_act': dict(root='Extra', name='action', layers=[[PUZ.P2_1_OF_N_MOD_HASH]],
                              solution_puzzles=[[extra_hash]])
        }
    })
    monkeypatch.setattr(PUZ, 'catalog_generation', lambda: -101)
    s_combo = spend('clawback return', wrap=lambda sol: Program.to([sol, extra_bytes]))
    key_combo = SCAN.spend_split_key(PUZ.P2_1_OF_N_MOD_HASH, s_combo)
    assert key_combo == f'{P2_PUZZLE_HASH}+{SCAN.ACTIONS_KEY}extra_act'
    assert SCAN.split_label(key_combo) == 'action + clawback return'


def test_auto_fallback_and_ignored_solution_puzzles(monkeypatch):
    monkeypatch.setattr(CONF, 'SOLUTION_ACTION_OVERRIDES', {
        'solution_actions': {
            'pool_swap': dict(root='Pool', name='swap', layers=[[STANDARD]],
                              solution_puzzles=[[Program.to(b'\x07' * 40).get_tree_hash().hex()]])
        },
        'ignored_solution_puzzles': {'hashes': [STANDARD, SINGLESIG]}
    })
    monkeypatch.setattr(PUZ, 'catalog_generation', lambda: -102)
    # known non-ignored catalog puzzle (>= 32 bytes) in solution -> (auto)
    bls = PUZ.catalog_program(BLS_MEMBER)
    s_auto = SimpleNamespace(coin=Coin(b'\x04' * 32, standard().get_tree_hash(), 1), puzzle_reveal=standard(),
                             solution=Program.to([bls]))
    key_auto = SCAN.spend_split_key(STANDARD, s_auto)
    assert key_auto == f'{SCAN.ACTIONS_KEY}{SCAN.AUTO_PUZZLE_PREFIX}{BLS_MEMBER}'
    assert SCAN.split_label(key_auto) == 'bls_member (auto)'

    # ignored helper/auth mod only -> no known action (no false (auto))
    singlesig = PUZ.catalog_program(SINGLESIG)
    s_ignored = SimpleNamespace(coin=Coin(b'\x04' * 32, standard().get_tree_hash(), 1), puzzle_reveal=standard(),
                                solution=Program.to([singlesig]))
    key_ignored = SCAN.spend_split_key(STANDARD, s_ignored)
    assert key_ignored == SCAN.ACTIONS_KEY
    assert SCAN.split_label(key_ignored) == SCAN.NO_ACTION_LABEL


def test_name_filter_matches_revealed_labels_case_insensitively():
    entry = SimpleNamespace(layered_puzzle_fingerprint='fp')
    cls = {'status': 'recognized', 'label': 'Vault', 'project': ('chia',), 'project_dependencies': ([],)}
    revealed = 'Partial Offer Fill | Clawback Return'.lower()
    assert SCREENS.puzzle_matches(entry, cls, 'layers', [('name', 'partial')], revealed)
    assert SCREENS.puzzle_matches(entry, cls, 'layers', [('name', 'clawback')], revealed)
    assert not SCREENS.puzzle_matches(entry, cls, 'layers', [('name', 'missing')], revealed)


# --- the solution actions -----------------------------------------------------------------------

def rules(monkeypatch, swap='07' * 40, generation=[0]):
    """Two solution actions of the standard transaction, each a program of 40 bytes in the solution"""
    entry = lambda name, program: dict(root='Pool', name=name, layers=[[STANDARD]],
                                       solution_puzzles=[[Program.to(bytes.fromhex(program)).get_tree_hash().hex()]])
    monkeypatch.setattr(CONF, 'SOLUTION_ACTION_OVERRIDES',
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
    monkeypatch.setattr(CONF, 'SOLUTION_ACTION_OVERRIDES', {})
    monkeypatch.setattr(PUZ, 'catalog_generation', lambda: -999)
    assert SCAN.missing_reveals(conn) == {} and STANDARD not in SCAN.revealed_counts(conn)


# --- the unknown actions (name the unknown, actions) ----------------------------------------------

def test_which_keys_are_unknown_actions():
    unknown = '11' * 32
    assert SCAN.unknown_action_key(SCAN.ACTIONS_KEY) and SCAN.unknown_action_key(unknown)
    assert SCAN.unknown_action_key(f'normal|{unknown}') and SCAN.unknown_action_key(PUZ.REVEALED_NOT_READ)
    assert not SCAN.unknown_action_key(P2_PUZZLE_HASH) and not SCAN.unknown_action_key(f'normal|{STANDARD}')
    assert not SCAN.unknown_action_key(f'{SCAN.ACTIONS_KEY}{SCAN.AUTO_PUZZLE_PREFIX}{BLS_MEMBER}')


def conditions_spend(n, *conditions):
    """A spend that outputs these conditions, whatever its solution"""
    puzzle = Program.to((1, [list(c) for c in conditions]))
    return SimpleNamespace(coin=Coin(bytes([n]) * 32, puzzle.get_tree_hash(), 1), puzzle_reveal=puzzle, solution=Program.to([]))


def test_the_unknown_actions_are_grouped_by_what_they_output(monkeypatch):
    create, remark, message, mine = (51, b'\x05' * 32, 1), (1, b'x'), (66, 0, b'm'), (73, 1)
    blocks = {10: [conditions_spend(1, create), conditions_spend(2, message, create)],
              11: [conditions_spend(3, create, create, remark, mine)],  # the count, a note, a check of itself: no matter
              12: [conditions_spend(4, create)]}
    monkeypatch.setattr(SCAN, 'node_connection', lambda: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(SCAN, 'spends_at_height', lambda conn, h, refs: {bytes(s.coin.name()): s for s in blocks[h]})
    monkeypatch.setattr(SCAN, 'classify_puzzle', lambda program: ('fp', None))
    monkeypatch.setattr(SCAN, 'spend_split_key', lambda fp, s: 'other' if s is blocks[12][0] else SCAN.ACTIONS_KEY)
    groups = SCAN.group_unknown_actions('fp', SCAN.ACTIONS_KEY, [10, 11, 12])
    assert [(g['conditions'], g['spends'], g['last']) for g in groups] == [
        (('CREATE_COIN',), 2, 11), (('CREATE_COIN', 'SEND_MESSAGE'), 1, 10)]
    assert groups[0]['coin'] == blocks[11][0].coin.name().hex()
    broken = SimpleNamespace(puzzle_reveal=Program.to([8]), solution=Program.to([]))  # (x)
    assert SCAN.output_conditions(broken) == ('it does not run',)

    monkeypatch.setattr(SCAN.CATALOG, 'label', lambda fp: ('A puzzle', 'known'))
    rows, links = SCREENS.unknown_actions_rows([('fp', SCAN.ACTIONS_KEY, 3, 11), ('fp2', SCAN.ACTIONS_KEY, 1, 9)],
                                               {('fp', SCAN.ACTIONS_KEY): groups})
    assert rows[0] == ['A puzzle', '[no known action]', '3', '2 of 3', '11', 'CREATE_COIN']
    assert links[0] == ('block', 11, 'block_coins_removed', groups[0]['coin']) and rows[2][-1] == 'reading...' and links[2] is None


def test_the_blocks_looked_at_for_an_unknown_action(monkeypatch):
    conn = sqlite3.connect(':memory:')
    conn.execute("CREATE TABLE puzzles (id INTEGER, layered_puzzle_fingerprint TEXT, seen_count INTEGER)")
    conn.execute("CREATE TABLE puzzle_reveals_blocks (puzzle_id INTEGER, height INTEGER, revealed TEXT, spends INTEGER)")
    conn.execute("INSERT INTO puzzles VALUES (1, ?, 5000)", (PUZ.P2_1_OF_N_MOD_HASH,))
    conn.executemany("INSERT INTO puzzle_reveals_blocks VALUES (1, ?, ?, 2)",
                     [(h, '11' * 32) for h in range(1000)] + [(5000, P2_PUZZLE_HASH)])
    rows, read, total = SCAN.unknown_action_spends(conn)
    assert rows == [(PUZ.P2_1_OF_N_MOD_HASH, '11' * 32, 2000, 999)] and (read, total) == (2002, 5000)
    heights = SCAN.unknown_action_heights(conn, PUZ.P2_1_OF_N_MOD_HASH, '11' * 32)
    assert len(heights) == len(set(heights)) == SCAN.UNKNOWN_ACTION_BLOCKS and heights[:20] == list(range(999, 979, -1))
    assert min(heights) < 60  # the old ones too


def test_a_key_is_read_again_only_when_its_spends_grew(monkeypatch):
    import concurrent.futures
    read, spends = [], [('fp', 'a', 100, 9), ('fp', 'b', 10, 9)]

    class Here(concurrent.futures.ThreadPoolExecutor):  # no process: the functions are replaced here
        def __init__(self, workers, **kw):
            super().__init__(1)
    monkeypatch.setattr(concurrent.futures, 'ProcessPoolExecutor', Here)
    monkeypatch.setattr(SCAN.CATALOG, 'connection', lambda: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(SCAN, 'unknown_action_spends', lambda conn: (list(spends), 110, 200))
    monkeypatch.setattr(SCAN, 'unknown_action_heights', lambda conn, f, key: [1])
    monkeypatch.setattr(SCAN, 'group_unknown_actions', lambda f, key, heights: read.append(key) or [])
    job = SCAN.UnknownActions()
    job.load()
    job.load()
    assert sorted(read) == ['a', 'b'] and set(job.groups) == {('fp', 'a'), ('fp', 'b')} and job.left == 0
    spends[1] = ('fp', 'b', 13, 9)
    job.load()
    assert sorted(read) == ['a', 'b', 'b']
    job.load(again=True)
    assert len(read) == 5
