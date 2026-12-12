"""The solution actions of the spend bundles (SCAN.spend_solution_actions, bundle_solution_actions): rules on the layers
and on the programs a solution reveals; the solutions a trimmed bundle keeps (WDB.sb_keeps_solution);
the override file of the rules"""
import json
import sqlite3
import time

from chia.types.blockchain_format.program import Program

import src.CONFtiller as CONF
import src.PUZZLEtiller as PUZ
import src.SCANtiller as SCAN
import src.WDBtiller as WDB

STD = WDB.SB_PLAIN_XCH_FINGERPRINT
CAT_STD = 'ca7' * 21 + 'c|' + STD
ACTION = Program.to([2, (1, [3, [9, 2, 5], 11, 23]), [4, 1, [4, 5, []]]])  # a program a solution reveals
OTHER = Program.to([2, (1, [3, [9, 2, 7], 13, 29]), [4, 1, [4, 7, []]]])
LAYER, OTHER_LAYER = 'aa' * 32, 'bb' * 32


def _std_solution(delegated_puzzle, public_key=None):
    return bytes(Program.to([public_key or [], delegated_puzzle, []]))


QUOTED = _std_solution((1, [[51, b'\1' * 32, 1000]]))


def test_a_trimmed_spend_drops_only_the_quoted_conditions_of_plain_xch():
    assert WDB.SB_PLAIN_XCH_FINGERPRINT.startswith('e9aaa49f')
    assert not WDB.sb_keeps_solution(STD, QUOTED)
    assert WDB.sb_keeps_solution(STD, _std_solution(ACTION))  # plain XCH that runs a program
    assert WDB.sb_keeps_solution(STD, _std_solution(ACTION, public_key=b'\2' * 48))  # the hidden puzzle
    assert WDB.sb_keeps_solution(CAT_STD, QUOTED)  # a CAT held by a key keeps it
    assert WDB.sb_keeps_solution(LAYER, bytes(Program.to([ACTION])))
    assert not WDB.sb_keeps_solution(LAYER, None)


def _db(tmp_path, bundles):
    """bundles: [(status, [(fingerprint, solution)])]; returns the connection and the bundle ids"""
    conn = sqlite3.connect(tmp_path / 'sb.db')
    WDB.create_spend_bundle_db(conn)
    ids = []
    for n, (status, spends) in enumerate(bundles, 1):
        bid = conn.execute("INSERT INTO spend_bundles (spend_bundle_hash, first_seen, status, aggregated_signature) "
                           "VALUES (?, ?, ?, ?);", (n.to_bytes(32, 'big'), time.time() - n, status, b'\0' * 96)).lastrowid
        for i, (fp, solution) in enumerate(spends):
            conn.execute("INSERT INTO coin_spends (spend_bundle_id, spend_index, coin_id, parent_id, puzzle_hash, "
                         "amount, puzzle_full, solution, fingerprint) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);",
                         (bid, i, bytes([n, i]) * 16, b'\1' * 32, b'\2' * 32, b'\0' * 8, b'\x80', solution, fp))
        ids.append(bid)
    conn.commit()
    return conn, ids


def test_the_trim_keeps_the_solutions_the_rule_keeps(tmp_path):
    action = bytes(Program.to([ACTION]))
    conn, (bid,) = _db(tmp_path, [('confirmed', [(STD, QUOTED), (LAYER, action), (CAT_STD, QUOTED)])])
    WDB.trim_spend_bundle(conn, bid)
    rows = conn.execute("SELECT puzzle_full, solution FROM coin_spends ORDER BY spend_index;").fetchall()
    assert [r[0] for r in rows] == [None, None, None]  # the node has the puzzles
    assert [r[1] for r in rows] == [None, action, QUOTED]
    assert conn.execute("SELECT trimmed FROM spend_bundles;").fetchone()[0] == WDB.SB_TRIMMED


def test_a_bundle_trimmed_before_gets_its_solutions_back(tmp_path):
    action = bytes(Program.to([ACTION]))
    conn, (bid,) = _db(tmp_path, [('confirmed', [(STD, None), (LAYER, None)])])
    conn.execute("UPDATE spend_bundles SET trimmed = ?;", (WDB.SB_TRIMMED_ALL,))
    WDB.fill_trimmed_solutions(conn, bid, [QUOTED, action])  # read from the block, in order
    assert [r[0] for r in conn.execute("SELECT solution FROM coin_spends ORDER BY spend_index;")] == [None, action]
    # trimmed the new way, and to classify again: its solution actions can change with its solutions
    assert conn.execute("SELECT trimmed, classified FROM spend_bundles;").fetchone() == (WDB.SB_TRIMMED, 0)


def _subtree_hashes(p, out):
    out.add(bytes(p.get_tree_hash()))
    if p.pair:
        _subtree_hashes(p.first(), out)
        _subtree_hashes(p.rest(), out)
    return out


def test_the_node_hashes_are_the_tree_hashes_of_every_subtree():
    for program in (ACTION, Program.to([ACTION, b'x' * 70, [b'y' * 300, 0, -1]]), Program.to(0)):
        assert SCAN.program_node_hashes(bytes(program)) == _subtree_hashes(program, set())


def _rules():
    """a rule on the layer and the program, one on another program, one on a layer only"""
    return [('swap', [{LAYER}], [{bytes(ACTION.get_tree_hash())}]),
            ('add', [{LAYER}], [{bytes(OTHER.get_tree_hash())}]),
            ('lock', [{OTHER_LAYER}], [])]


def test_a_spend_performs_the_rules_its_layers_and_its_solution_match():
    rules = _rules()
    solution = bytes(Program.to([[], [ACTION, 5]]))
    assert SCAN.spend_solution_actions(f'{LAYER}|{STD}', solution, rules) == ['swap']
    assert SCAN.spend_solution_actions(STD, solution, rules) == []  # the program, not the layer
    assert SCAN.spend_solution_actions(f'{LAYER}', None, rules) == []  # no solution: no rule that needs it
    assert SCAN.spend_solution_actions(f'+|{OTHER_LAYER}', None, rules) == ['lock']  # a rule on the layers only
    assert SCAN.spend_solution_actions(None, None, rules) == []


def test_the_operations_of_a_bundle_are_those_of_its_spends(tmp_path, monkeypatch):
    monkeypatch.setattr(SCAN, '_solution_action_rules', (PUZ.catalog_generation(), _rules()))
    swap = bytes(Program.to([[], [ACTION]]))
    conn, ids = _db(tmp_path, [('confirmed', [(LAYER, swap), (OTHER_LAYER, None), (STD, QUOTED)]),  # mixed
                               ('expired', [(LAYER, swap)]),
                               ('confirmed', [(STD, QUOTED)])])
    assert SCAN.classify_saved_bundles(conn) == 3
    stored = conn.execute("SELECT solution_actions, spends FROM spend_bundles ORDER BY id;").fetchall()
    assert stored == [('lock swap', 3), ('swap', 1), (None, 1)]
    groups = WDB.solution_action_stats(conn)
    assert {k: (g['bundles'], g['never_confirmed']) for k, g in groups.items()} == {'swap': (2, 1), 'lock': (1, 0)}
    rows, found = WDB.bundle_page(conn, solution_actions=['swap'])
    assert [r['solution_actions'] for r in rows] == [['lock', 'swap'], ['swap']] and found == 2

    # the rules change: every bundle is classified again
    monkeypatch.setattr(SCAN, '_solution_action_rules', (PUZ.catalog_generation(), _rules()[2:]))
    monkeypatch.setattr(SCAN, 'solution_action_rules_stamp', lambda: 'other rules')
    assert SCAN.classify_saved_bundles(conn) == 3
    assert [r[0] for r in conn.execute("SELECT solution_actions FROM spend_bundles ORDER BY id;")] == ['lock', None, None]
    assert set(WDB.solution_action_stats(conn)) == {'lock'}

    # a deleted bundle takes its solution actions with it
    conn.execute("UPDATE spend_bundles SET status = 'expired', first_seen = 0;")
    WDB.delete_spend_bundles(conn, 'never_confirmed_old', keep_days=1)
    assert conn.execute("SELECT COUNT(*) FROM bundle_solution_actions;").fetchone()[0] == 0
    assert WDB.solution_action_stats(conn) == {}  # the kept counts too


def test_the_override_file_of_the_solution_actions():
    """every hash is a catalog puzzle, every solution puzzle at least SOLUTION_PUZZLE_MIN bytes, the
    readable copies as long as the hashes, an AI's entry not checked"""
    with open(CONF.SPEND_BUNDLE_OVERRIDES_PATH) as f:
        solution_actions = json.load(f)['solution_actions']
    assert solution_actions
    for action_id, e in solution_actions.items():
        assert e['name'] and e.get('layers'), action_id
        for groups, names in ((e.get('layers', []), e.get('layer_names', [])),
                              (e.get('solution_puzzles', []), e.get('solution_puzzle_names', []))):
            assert [len(g) for g in groups] == [len(n) for n in names], action_id
            for h in (h for g in groups for h in g):
                assert h in CONF.KNOWN_PUZZLES, (action_id, h)
        for h in (h for g in e.get('solution_puzzles', []) for h in g):
            assert (len(CONF.KNOWN_PUZZLES[h]['bytecode']) - 2) // 2 >= SCAN.SOLUTION_PUZZLE_MIN, (action_id, h)
        if e.get('by', '').startswith('claude'):
            assert 'checked' not in e, action_id
