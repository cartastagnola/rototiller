"""The patterns of the spend bundles (SCAN.bundle_pattern): the puzzle names sorted, a repeated one
with 'xN'; the pattern stored once per bundle (SCAN.pattern_key, classify_saved_bundles), the groups
and the pages the spend bundles view reads from the DB"""
import sqlite3

import src.SCANtiller as SCAN
import src.WDBtiller as WDB


class Catalog:
    """The labels of a few fingerprints, and how many times it was asked"""
    names = {'std': 'standard transaction', 'cat': 'CAT standard transaction', 'offer': 'settlement_payments',
             'std2': 'standard transaction'}  # another build with the same label

    def __init__(self):
        self.asked = 0

    def label(self, fingerprint):
        self.asked += 1
        return self.names.get(fingerprint), '', 'KNOWN'


def test_a_pattern_is_sorted_and_counts_a_repeated_name_as_one_or_more():
    c = Catalog()
    assert SCAN.bundle_pattern(c, ['std']) == 'standard transaction'
    assert SCAN.bundle_pattern(c, ['std', 'cat']) == 'CAT standard transaction & standard transaction'
    assert SCAN.bundle_pattern(c, ['cat', 'std']) == SCAN.bundle_pattern(c, ['std', 'cat'])  # the order
    assert SCAN.bundle_pattern(c, ['std', 'std', 'cat']) == SCAN.bundle_pattern(c, ['std'] * 5 + ['cat'])
    assert SCAN.bundle_pattern(c, ['std', 'std']) == 'standard transaction xN'
    assert SCAN.bundle_pattern(c, ['new', None]) == 'unknown xN'  # not in the catalog, no fingerprint
    assert SCAN.bundle_pattern(c, ['std'] * 12 + ['cat'], counts=True) == 'CAT standard transaction & standard transaction x12'


def test_the_labels_cache_asks_the_catalog_once_per_fingerprint():
    c, labels = Catalog(), {}
    for _ in range(10):
        SCAN.bundle_pattern(c, ['std', 'cat', 'std'], labels)
    assert c.asked == 2


def test_the_stored_key_gives_the_same_pattern_as_the_fingerprints():
    c = Catalog()
    for fingerprints in (['std'], ['std', 'std', 'cat'], ['std'] * 5 + ['cat'], ['new', None], ['std', 'std2'],
                         ['cat', 'offer', 'std', None, None]):
        key = SCAN.pattern_key(fingerprints)
        assert SCAN.pattern_label(c, key) == SCAN.bundle_pattern(c, fingerprints), fingerprints
    assert SCAN.pattern_key(['std', 'cat']) == SCAN.pattern_key(['cat', 'std'])
    assert SCAN.pattern_key(['std', 'std']) == SCAN.pattern_key(['std'] * 3)  # one or more
    assert SCAN.pattern_key(['std', 'std']) != SCAN.pattern_key(['std'])


def make_db(tmp_path, bundles):
    """bundles: (fingerprints, status, fee, first_seen, keep); bundle n has the hash n (32 bytes).
    Returns the connection"""
    conn = sqlite3.connect(tmp_path / 'sb.db')
    WDB.create_spend_bundle_db(conn)
    for n, (fingerprints, status, fee, first_seen, keep) in enumerate(bundles, 1):
        bid = conn.execute("INSERT INTO spend_bundles (spend_bundle_hash, first_seen, status, fee, aggregated_signature, "
                           "keep) VALUES (?, ?, ?, ?, ?, ?);",
                           (n.to_bytes(32, 'big'), first_seen, status, fee, b'\0' * 96, keep)).lastrowid
        for i, fp in enumerate(fingerprints):
            conn.execute("INSERT INTO coin_spends (spend_bundle_id, spend_index, coin_id, parent_id, puzzle_hash, "
                         "amount, fingerprint) VALUES (?, ?, ?, ?, ?, ?, ?);",
                         (bid, i, bytes([n, i]) * 16, b'\1' * 32, b'\2' * 32, b'\0' * 8, fp))
    conn.commit()
    return conn


BUNDLES = [(['std'], 'confirmed', 10, 1, 0), (['std', 'std'], 'confirmed', None, 2, 0), (['std'], 'expired', 30, 5, 1),
           (['std2'], 'confirmed', 20, 3, 0), (['offer', 'cat'], 'replaced', None, 4, 0)]


def test_bundles_are_grouped_by_pattern_biggest_first(tmp_path):
    conn = make_db(tmp_path, BUNDLES)
    assert SCAN.classify_saved_bundles(conn) == 5
    assert SCAN.classify_saved_bundles(conn) == 0  # only the new ones
    groups = SCAN.saved_bundle_groups(conn, Catalog())
    patterns = groups['patterns']
    assert [(p['pattern'], p['bundles']) for p in patterns] == [
        ('standard transaction', 3), ('CAT standard transaction & settlement_payments', 1),
        ('standard transaction xN', 1)]  # std and std2 have one label: one group
    std = patterns[0]
    assert std['share'] == 3 / 5 and std['never_confirmed'] == 1 and std['median_fee'] == 20
    assert (std['first_seen'], std['last_seen']) == (1, 5)
    assert patterns[2]['median_fee'] is None
    assert (groups['bundles'], groups['watched']) == (5, 1)
    assert conn.execute("SELECT spends FROM spend_bundles ORDER BY id;").fetchall() == [(1,), (2,), (1,), (1,), (2,)]


def test_a_page_of_bundles_newest_first(tmp_path):
    conn = make_db(tmp_path, BUNDLES)
    SCAN.classify_saved_bundles(conn)
    pattern_of = SCAN.saved_bundle_groups(conn, Catalog())['pattern_of']
    std = [i for i, p in pattern_of.items() if p == 'standard transaction']
    rows, found = WDB.bundle_page(conn, pattern_ids=std)
    assert [r['first_seen'] for r in rows] == [5, 3, 1] and found == 3
    rows, found = WDB.bundle_page(conn, watched=True)
    assert [r['first_seen'] for r in rows] == [5]
    rows, found = WDB.bundle_page(conn, limit=2)
    assert len(rows) == 2 and found == 5
    rows, found = WDB.bundle_page(conn, match=lambda r: r['status'] != 'confirmed', limit=1)
    assert [r['status'] for r in rows] == ['expired'] and found == 2  # every match counted, the first kept


def test_the_rows_of_the_view():
    import src.ELEMENTStiller as ELEMENTS
    import src.SCREENStiller as SCREENS
    patterns = [{'pattern': 'standard transaction', 'bundles': 2, 'share': .5, 'never_confirmed': 1, 'median_fee': 50,
                 'first_seen': 1, 'last_seen': 2},
                {'pattern': 'CAT standard transaction', 'bundles': 2, 'share': .5, 'never_confirmed': 0,
                 'median_fee': None, 'first_seen': 1, 'last_seen': 2}]
    rows, keys = SCREENS.sb_group_rows(patterns, ELEMENTS.parse_filter('cat'), 'pattern')
    assert keys == ['CAT standard transaction']
    page = [{'hash': 'aa', 'first_seen': 0, 'status': 'expired', 'block_height': None, 'fee': 50, 'cost': None,
             'keep': 0, 'pattern_id': 7, 'spends': 2, 'solution_actions': ['forge_swap']}]
    rows, keys = SCREENS.sb_bundle_rows(page, {7: 'standard transaction xN'}, {'forge_swap': 'Forge swap'})
    assert keys == ['0xaa'] and len(rows[0]) == len(SCREENS.SB_BUNDLES_LEGEND)
    assert rows[0][SCREENS.SB_BUNDLES_LEGEND.index('pattern')] == 'standard transaction xN'
    assert rows[0][SCREENS.SB_BUNDLES_LEGEND.index('solution actions')] == 'Forge swap'


def test_the_fee_of_a_bundle_in_xch_or_mojos():
    """ui rule 18: XCH when it reads, mojos with ω below 0.001 XCH (it was 6 decimals: 50 mojos showed 0.000000)"""
    import src.SCREENStiller as SCREENS
    assert SCREENS._sb_fee(50).strip() == '50 ω'
    assert SCREENS._sb_fee(1_500_000_000_000).strip() == '1.5'
    assert SCREENS._sb_fee(None) == '-'


def test_the_saved_spends_get_the_fingerprints_of_this_catalog(tmp_path, monkeypatch):
    """sb_refingerprint: a full spend from its puzzle, a trimmed one by its puzzle hash (from a full
    spend, or read from its block once), only the bundles that change classified again, the next
    run has nothing to do"""
    from types import SimpleNamespace
    full_puzzle = SCAN.PyProgram.to([2, (1, [4, 1, 5]), 1])
    block_puzzle = SCAN.PyProgram.to([2, (1, [4, 5, 1]), 11])
    full_hash, block_hash = bytes(full_puzzle.get_tree_hash()), bytes(block_puzzle.get_tree_hash())
    new_full, new_block = SCAN.classify_puzzle(full_puzzle)[0], SCAN.classify_puzzle(block_puzzle)[0]
    path = tmp_path / 'sb.db'
    conn = sqlite3.connect(path)
    WDB.create_spend_bundle_db(conn)
    codec = WDB.PuzzleModCodec(conn)

    def bundle(n, height, trimmed, spends):
        bid = conn.execute("INSERT INTO spend_bundles (spend_bundle_hash, first_seen, status, block_height, "
                           "aggregated_signature, trimmed, classified) VALUES (?, ?, 'confirmed', ?, ?, ?, 1);",
                           (n.to_bytes(32, 'big'), n, height, b'\0' * 96, trimmed)).lastrowid
        for i, (puzzle, puzzle_hash, fingerprint) in enumerate(spends):
            tree = None if trimmed else codec.encode(puzzle, puzzle_hash)
            conn.execute("INSERT INTO coin_spends (spend_bundle_id, spend_index, coin_id, parent_id, puzzle_hash, amount, "
                         "puzzle_tree, puzzle_full, fingerprint) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);",
                         (bid, i, bytes([n, i]) * 16, b'\1' * 32, puzzle_hash, b'\0' * 8, tree,
                          bytes(puzzle) if not trimmed and tree is None else None, fingerprint))
        return bid

    full = bundle(1, 100, 0, [(full_puzzle, full_hash, 'old|fingerprint')])
    trimmed_same = bundle(2, 90, WDB.SB_TRIMMED, [(None, full_hash, 'old|fingerprint')])
    trimmed_block = bundle(3, 80, WDB.SB_TRIMMED, [(None, block_hash, 'old2'), (None, block_hash, 'old2')])
    unchanged = bundle(4, 70, WDB.SB_TRIMMED, [(None, full_hash, new_full)])
    conn.commit()

    reads = []

    def spends_at_height(node_conn, height, ref_cache):
        reads.append(height)
        spend = SimpleNamespace(coin=SimpleNamespace(puzzle_hash=block_hash), puzzle_reveal=bytes(block_puzzle))
        return {b'x' * 32: spend} if height == 80 else {}

    monkeypatch.setattr(SCAN, 'node_connection', lambda: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(SCAN, 'spends_at_height', spends_at_height)
    assert SCAN.sb_refingerprint_reason(conn) == 'never made'
    counts = SCAN.sb_refingerprint(str(path), log=lambda text: None)
    assert reads == [80]  # the full spend gave the other puzzle hash: one block read
    assert (counts['changed'], counts['bundles'], counts['missing']) == (4, 3, 0)
    fingerprints = dict(conn.execute("SELECT spend_bundle_id, group_concat(fingerprint) FROM coin_spends GROUP BY 1;"))
    assert fingerprints == {full: new_full, trimmed_same: new_full, trimmed_block: f"{new_block},{new_block}",
                            unchanged: new_full}
    classified = dict(conn.execute("SELECT id, classified FROM spend_bundles;"))
    assert classified == {full: 0, trimmed_same: 0, trimmed_block: 0, unchanged: 1}
    assert SCAN.sb_refingerprint_reason(conn) is None
    assert conn.execute("SELECT COUNT(*) FROM sb_refingerprint_hashes;").fetchone()[0] == 0
