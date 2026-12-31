"""The patterns of the spend bundles (SCAN.bundle_pattern): the puzzle names sorted, a repeated one
with 'xN'; the pattern stored once per bundle (SCAN.pattern_key, classify_saved_bundles), the groups
and the pages the spend bundles view reads from the DB"""
import json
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


def test_a_named_pattern_is_shown_by_its_name(monkeypatch):
    c = Catalog()
    monkeypatch.setitem(SCAN.CONF.SPEND_BUNDLE_OVERRIDES, 'patterns', {
        'sends': {'name': 'CAT sends', 'keys': [json.loads(SCAN.pattern_key(['cat', 'std', 'std']))]}})
    assert SCAN.bundle_pattern(c, ['cat', 'std', 'std']) == 'CAT sends'
    assert SCAN.bundle_pattern(c, ['cat'] + ['std'] * 12, counts=True) == 'CAT sends'  # the mempool table too
    assert SCAN.bundle_pattern(c, ['cat', 'std']) == 'CAT standard transaction & standard transaction'  # not xN
    assert SCAN.bundle_pattern(c, ['cat', 'std2', 'std2']) == 'CAT standard transaction & standard transaction xN'  # another build
    assert SCAN.pattern_label(c, SCAN.pattern_key(['cat', 'std', 'std'])) == 'CAT sends'


def test_the_one_standard_transaction_of_a_bundle_with_a_fee_and_other_puzzles_is_its_fee_spend():
    c, plain = Catalog(), SCAN.WDB.SB_PLAIN_XCH_FINGERPRINT
    Catalog.names[plain] = 'standard transaction'
    try:
        marked = SCAN.mark_fee_spend(['cat', plain], 500)
        assert SCAN.bundle_pattern(c, marked) == 'CAT standard transaction & standard transaction / fee'
        assert SCAN.mark_fee_spend(['cat', plain], 0) == ['cat', plain]  # no fee
        assert SCAN.mark_fee_spend(['cat', plain], None) == ['cat', plain]  # fee not known
        assert SCAN.mark_fee_spend([plain], 500) == [plain]  # nothing else: a plain send
        assert SCAN.mark_fee_spend(['cat', plain, plain], 500) == ['cat', plain, plain]  # which one pays it?
        assert SCAN.pattern_label(c, SCAN.pattern_key(marked)) == SCAN.bundle_pattern(c, marked)
        assert SCAN.pattern_key(marked) != SCAN.pattern_key(['cat', plain])
    finally:
        del Catalog.names[plain]


def test_a_name_is_given_once_and_the_code_adds_the_fee(monkeypatch):
    c, fee = Catalog(), SCAN.WDB.SB_PLAIN_XCH_FINGERPRINT + SCAN.FEE_SPEND_MARK
    key = lambda fps: json.loads(SCAN.pattern_key(fps))
    monkeypatch.setitem(Catalog.names, SCAN.WDB.SB_PLAIN_XCH_FINGERPRINT, 'standard transaction')
    monkeypatch.setitem(SCAN.CONF.SPEND_BUNDLE_OVERRIDES, 'patterns', {
        'cat': {'name': 'CAT transaction', 'keys': [key(['cat'])]},
        'miner': {'name': 'miner', 'keys': [key(['offer', fee])]}})
    assert SCAN.bundle_pattern(c, ['cat']) == 'CAT transaction'
    assert SCAN.bundle_pattern(c, ['cat', fee]) == 'CAT transaction + fee'
    assert SCAN.pattern_label(c, SCAN.pattern_key(['cat', fee])) == 'CAT transaction + fee'
    assert SCAN.bundle_pattern(c, ['offer', fee]) == 'miner'  # named with its fee spend: as it is
    assert SCAN.bundle_pattern(c, ['offer']) == 'settlement_payments'  # and only with it
    assert SCAN.bundle_pattern(c, ['cat', 'cat', fee]) == 'CAT standard transaction xN & standard transaction / fee'


def test_a_name_with_xn_shows_the_real_count_of_one_bundle(monkeypatch):
    c, fee = Catalog(), SCAN.WDB.SB_PLAIN_XCH_FINGERPRINT + SCAN.FEE_SPEND_MARK
    monkeypatch.setitem(SCAN.CONF.SPEND_BUNDLE_OVERRIDES, 'patterns', {
        'claims': {'name': 'claim xN', 'keys': [json.loads(SCAN.pattern_key(['cat', 'cat', 'offer', 'offer']))]}})
    three = ['cat', 'offer'] * 3
    assert SCAN.bundle_pattern(c, three) == 'claim xN'  # to group
    assert SCAN.pattern_label(c, SCAN.pattern_key(three + [fee])) == 'claim xN + fee'
    assert SCAN.bundle_pattern(c, three, counts=True) == 'claim x3'
    assert SCAN.bundle_pattern(c, three + [fee], counts=True) == 'claim x3 + fee'
    assert SCAN.bundle_pattern(c, three + ['cat'], counts=True) == 'claim xN'  # 4 and 3: no one number


def test_the_solution_actions_of_a_bundle_follow_its_pattern(monkeypatch):
    c = Catalog()
    monkeypatch.setitem(SCAN.CONF.SOLUTION_ACTION_OVERRIDES, 'solution_actions', {'swap': {'name': 'Forge swap'}, 'add': {}})
    key = SCAN.pattern_key(['cat', 'std'], {'swap', 'add'})  # no root: the name alone
    assert SCAN.pattern_label(c, key) == 'CAT standard transaction & standard transaction · Forge swap, add'
    assert key == SCAN.pattern_key(['std', 'cat'], ['add', 'swap', 'swap'])  # the order, a repeat
    assert key != SCAN.pattern_key(['cat', 'std'], {'swap'}) != SCAN.pattern_key(['cat', 'std'])
    assert SCAN.pattern_key(['cat', 'std'], set()) == SCAN.pattern_key(['cat', 'std'])  # none: the old key


def test_an_action_is_shown_without_its_root_when_the_pattern_holds_it(monkeypatch):
    c = Catalog()
    monkeypatch.setitem(SCAN.CONF.SOLUTION_ACTION_OVERRIDES, 'solution_actions', {
        'swap': {'root': 'CAT standard', 'name': 'swap'}, 'bid': {'root': 'Circuit surplus auction', 'name': 'bid'}})
    assert SCAN.pattern_label(c, SCAN.pattern_key(['cat', 'std'], {'swap', 'bid'})) == \
        'CAT standard transaction & standard transaction · Circuit surplus auction bid, swap'
    assert SCAN.solution_action_names() == {'swap': 'CAT standard swap', 'bid': 'Circuit surplus auction bid'}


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


def test_the_column_filters_are_done_by_the_database(tmp_path):
    conn = make_db(tmp_path, BUNDLES)
    SCAN.classify_saved_bundles(conn)
    conn.executemany("UPDATE spend_bundles SET block_height = ? WHERE first_seen = ?;", [(9_679_001, 1), (9_680_002, 3)])
    pattern_of = SCAN.saved_bundle_groups(conn, Catalog())['pattern_of']
    std = [i for i, p in pattern_of.items() if p == 'standard transaction']
    seen = lambda **kw: ([r['first_seen'] for r in WDB.bundle_page(conn, **kw)[0]], WDB.bundle_page(conn, **kw)[1])
    assert seen(statuses=['confirmed']) == ([3, 2, 1], 3)
    assert seen(statuses=['expired', 'replaced']) == ([5, 4], 2)  # one field: any of its values
    assert seen(statuses=['confirmed'], pattern_ids=std) == ([3, 1], 2)  # the fields: all of them
    assert seen(heights=['9679']) == ([1], 1)  # a part of the height
    assert seen(heights=['001', '002']) == ([3, 1], 2)
    assert seen(heights=[]) == ([], 0)
    assert seen(hashes=['0x' + '00' * 31 + '04']) == ([3], 1)  # bundle 4 has the hash 4: first_seen 3
    assert seen(hashes=['05', '01']) == ([4, 1], 2)
    assert seen(hashes=['0X' + '00' * 31 + '05']) == ([4], 1)  # 0X, upper case: bundle 5
    assert seen(hashes=['0x' + 'ab']) == seen(hashes=['AB']) == ([], 0)  # any case
    assert seen(hashes=['00'], limit=2) == ([5, 4], 5)  # more than a page: the newest, all counted
    assert seen(statuses=['confirmed'], match=lambda r: r['first_seen'] > 1) == ([3, 2], 2)  # and the filter: prompt


def make_node_db(tmp_path, coins, hints=()):
    """A node DB with its coin_record (coin_name, coin_parent, puzzle_hash) and hints (coin_id, hint)"""
    conn = sqlite3.connect(tmp_path / 'node.db')
    conn.execute("CREATE TABLE coin_record (coin_name BLOB PRIMARY KEY, coin_parent BLOB, puzzle_hash BLOB);")
    conn.execute("CREATE TABLE hints (coin_id BLOB, hint BLOB);")
    conn.executemany("INSERT INTO coin_record VALUES (?, ?, ?);", coins)
    conn.executemany("INSERT INTO hints VALUES (?, ?);", hints)
    return conn


def test_a_search_finds_the_bundles_of_a_hash_a_coin_or_an_address(tmp_path):
    conn = make_db(tmp_path, BUNDLES)  # bundle n has the hash n and spends the coins bytes([n, i]) * 16
    alice, bob = b'\xaa' * 32, b'\xbb' * 32
    created, child, cat = b'\x07' * 32, b'\x08' * 32, b'\x0c' * 32
    conn.execute("INSERT INTO created_coins VALUES (3, ?, ?, ?);", (created, alice, b'\0' * 8))  # kept, pending
    conn.execute("UPDATE coin_spends SET puzzle_hash = ? WHERE spend_bundle_id = 5;", (bob,))  # a coin not on chain
    conn.execute("UPDATE spend_bundles SET trimmed = 2 WHERE id IN (2, 4);")  # their created coins dropped
    node = make_node_db(tmp_path, [(child, bytes([4, 0]) * 16, alice),  # created by the trimmed bundle 4
                                   (bytes([1, 0]) * 16, b'\1' * 32, alice),  # spent by bundle 1
                                   (cat, bytes([2, 1]) * 16, b'\xcc' * 32)],  # a CAT of alice, created by 2
                        hints=[(cat, alice)])
    search = lambda **kw: WDB.bundles_of_search(conn, node, **kw)
    assert search(bundle_hash=(4).to_bytes(32, 'big')) == {4}
    assert search(coin_id=bytes([2, 1]) * 16) == {2}  # spent
    assert search(coin_id=created) == {3}  # created, kept by the bundle (not on chain yet)
    assert search(coin_id=child) == {4}  # created by a trimmed bundle: by its parent in the node DB
    assert WDB.bundles_of_search(conn, None, coin_id=child) == set()  # without the node DB
    assert search(coin_id=b'\x09' * 32) == set()
    assert search(puzzle_hash=alice) == {1, 2, 3, 4}  # spent, created, and the CAT hinted to it
    assert search(puzzle_hash=bob) == {5}  # spent by a pending bundle: the coin is not on chain
    steps = []
    search(puzzle_hash=alice, progress=lambda done, total, found: steps.append((done, total)))
    assert steps == [(0, 3)]  # one batch of its 3 coins


def test_a_page_of_the_bundles_a_search_found(tmp_path):
    conn = make_db(tmp_path, BUNDLES)
    seen = lambda **kw: ([r['id'] for r in WDB.bundle_page(conn, **kw)[0]], WDB.bundle_page(conn, **kw)[1])
    assert seen(ids={1, 3, 4}) == ([3, 4, 1], 3)  # newest first: first_seen 5, 3, 1
    assert seen(ids={1, 3, 4}, statuses=['confirmed']) == ([4, 1], 2)  # with the column filters: all of them
    assert seen(ids=set()) == ([], 0)
    assert seen(ids=set(range(1, 40_000))) == ([3, 5, 4, 2, 1], 5)  # more ids than the ? a query can have


def test_the_text_search_reports_its_progress_and_can_be_stopped(tmp_path):
    conn = make_db(tmp_path, BUNDLES)
    steps = []
    rows, found = WDB.bundle_page(conn, match=lambda r: r['status'] == 'confirmed',
                                  progress=lambda done, total, n: steps.append((done, total, n)))
    assert found == 3 and steps == [(0, 5, 0)]  # a step every 2,000 rows, of the 5 of the selection

    def stop(done, total, n):
        raise RuntimeError('stopped')
    try:
        WDB.bundle_page(conn, match=lambda r: True, progress=stop)
        assert False
    except RuntimeError:
        pass


def test_what_the_filter_text_searches():
    import src.SCREENStiller as SCREENS
    hex64 = '2deb324008e7fb2f2a523b3d3ca41bc9a3d324ab414b8274db926a280c489a91'
    assert SCREENS.sb_search_target(hex64) == ('hex', bytes.fromhex(hex64))
    assert SCREENS.sb_search_target(' 0X' + hex64.upper() + ' ') == ('hex', bytes.fromhex(hex64))
    assert SCREENS.sb_search_target(hex64[:-1]) is None  # a part of one: text
    address = 'xch1qyqszqgpqyqszqgpqyqszqgpqyqszqgpqyqszqgpqyqszqgpqyqs0wg4qq'  # b'\1' * 32
    assert SCREENS.sb_search_target(address) == ('address', b'\1' * 32)
    assert SCREENS.sb_search_target(address[:-1]) is None  # not a valid address: text
    assert SCREENS.sb_search_target('xch1 confirmed') is None
    assert SCREENS.sb_search_target('confirmed') is None


def test_a_bundle_in_watch_later_has_the_name_it_was_saved_with(tmp_path):
    conn = make_db(tmp_path, BUNDLES)
    assert WDB.add_spend_bundles_to_watch_later(conn, (2).to_bytes(32, 'big').hex(), 'my swap')
    rows, found = WDB.bundle_page(conn, watched=True)
    assert [(r['first_seen'], r['name']) for r in rows] == [(5, None), (2, 'my swap')] and found == 2
    assert 'name' not in WDB.bundle_page(conn)[0][0]  # only the watch later list reads it
    WDB.create_spend_bundle_db(conn)  # the column is added once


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
    assert rows[0][SCREENS.SB_BUNDLES_LEGEND.index('spend paths')] == 'Forge swap'
    assert SCREENS.SB_BUNDLES_LEGEND[-4:] == ['spends', 'fee', 'fee/cost', 'cost']
    assert rows[0][-4:] == [2, SCREENS._sb_fee(50), '-', '-']
    rows2, _ = SCREENS.sb_bundle_rows([dict(page[0], cost=25)], {7: 'standard transaction xN'}, {'forge_swap': 'Forge swap'})
    assert rows2[0][-4:] == [2, SCREENS._sb_fee(50), '2.00', '25']
    rows, _ = SCREENS.sb_bundle_rows([dict(page[0], name='my swap')], {}, {}, with_name=True)
    assert len(rows[0]) == len(SCREENS.SB_WATCH_LATER_LEGEND) and rows[0][0] == 'my swap'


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


def _spend(puzzle, parent=b'\0' * 32, amount=1):
    from chia.types.blockchain_format.program import Program
    return {'coin': {'parent_coin_info': '0x' + parent.hex(), 'puzzle_hash': '0x' + puzzle.get_tree_hash().hex(),
                     'amount': amount},
            'puzzle_reveal': bytes(puzzle).hex(), 'solution': bytes(Program.to(0)).hex()}


def test_the_opcodes_of_a_bundle_counted_by_spend():
    from chia.types.blockchain_format.program import Program
    import src.PUZZLEtiller as PUZ
    import src.SCREENStiller as SCREENS
    pays_twice = Program.to((1, [[51, b'\1' * 32, 1], [51, b'\2' * 32, 2], [52, 10]]))  # (q . conditions)
    spends = PUZ.bundle_conditions([_spend(pays_twice), _spend(pays_twice, b'\1' * 32), _spend(Program.to([8]))])
    counts, failed = PUZ.condition_counts(spends)
    assert counts == {'CREATE_COIN': [4, 2], 'RESERVE_FEE': [2, 2]} and failed == 1  # (x) raises
    rows = SCREENS.sb_opcode_rows(counts, failed, 3)
    assert rows[0] == ['CREATE_COIN', '4', '2 of 3'] and rows[-1] == ['did not run', '', '1 of 3']
    rows, keys = SCREENS.sb_condition_rows(spends, ['a', 'b', 'c'])
    assert rows[1] == ['CREATE_COIN', f"0x{'01' * 32}  1"] and keys[1] == '0x' + spends[0]['coin_id']


def test_who_creates_and_who_asserts_an_announcement():
    import hashlib
    from chia.types.blockchain_format.program import Program
    import src.PUZZLEtiller as PUZ
    import src.SCREENStiller as SCREENS
    creator = _spend(Program.to((1, [[60, b'hi'], [62, b'\7' * 40]])))
    coin_id = PUZ.bundle_conditions([creator])[0]['coin_id']
    coin_ann = hashlib.sha256(bytes.fromhex(coin_id) + b'hi').digest()
    asserter = _spend(Program.to((1, [[61, coin_ann], [63, b'\x09' * 32]])), b'\1' * 32)
    announcements = PUZ.bundle_announcements(PUZ.bundle_conditions([creator, asserter]))
    assert [(a['kind'], a['created_by'], a['asserted_by']) for a in announcements] == [
        ('coin', 0, [1]), ('puzzle', 0, []), ('puzzle', None, [1])]  # the last one: created elsewhere
    rows, _ = SCREENS.sb_announcement_rows(announcements, ['offer', 'cat'])
    assert [r[1] for r in rows if r[1]] == ['cat', 'nobody in the bundle', 'cat']
    assert rows[1][2] == '"hi"' and rows[-2][0].title == 'not created in the bundle'


def test_the_assets_of_a_bundle_in_and_out():
    import src.SCREENStiller as SCREENS
    coin = lambda action, mojos, asset=None: {'action': action, 'mojos': mojos, 'asset_id': asset,
                                              'ticker': 'MJO' if asset else None}
    rows = SCREENS.sb_asset_rows([coin('remove', 1000), coin('add', 900), coin('remove', 5000, '0xab'),
                                  coin('add', 3000, '0xab')], 100)
    assert [r[0] for r in rows] == ['XCH', 'MJO'] and rows[0][5] == 'the fee' and rows[1][5] == 'melted'
    assert rows[1][3] == '2.000 MJO' and rows[1][4] == '1 / 1'


def _flow():
    import src.SCREENStiller as SCREENS
    coin = lambda action, coin_id, parent, ephemeral=False: {'action': action, 'coin_id': coin_id, 'parent': parent,
                                                            'ephemeral': ephemeral}
    rows = [coin('remove', '0xa', '0xp'), coin('remove', '0xe', '0xq'), coin('remove', '0xb', '0xa', True),
            coin('add', '0xb', '0xa', True), coin('add', '0xc', '0xa'), coin('add', '0xd', '0xb')]
    return SCREENS.sb_flow_coins(rows)  # b: created by a and spent here (ephemeral)


def test_the_coins_of_a_bundle_in_three_sections_one_table():
    coins = _flow()
    assert [c if isinstance(c, str) else (c['coin_id'], c['role']) for c in coins] == [
        'removed', ('0xa', 'removed'), ('0xe', 'removed'), 'ephemeral', ('0xb', 'ephemeral'),
        'added', ('0xc', 'added'), ('0xd', 'added')]


def test_a_coin_is_linked_to_its_parent_and_to_the_coins_it_creates():
    import src.SCREENStiller as SCREENS
    coins = _flow()
    assert SCREENS.coin_links(coins, 1) == [(4, True), (6, True)]
    assert SCREENS.coin_links(coins, 4) == [(1, False), (7, True)]


def test_a_spend_is_linked_to_the_spends_that_assert_its_announcements():
    import src.SCREENStiller as SCREENS
    coins = _flow()
    spends = [{'coin_id': 'a'}, {'coin_id': 'e'}, {'coin_id': 'b'}]
    announcements = [{'created_by': 0, 'asserted_by': [1, 2]}, {'created_by': 2, 'asserted_by': [0]},
                     {'created_by': None, 'asserted_by': [0]}]
    assert SCREENS.announcement_links(coins, 1, spends, announcements) == [(2, True), (4, True), (4, False)]
    assert SCREENS.announcement_links(coins, 2, spends, announcements) == [(1, False)]
    assert SCREENS.announcement_links(coins, 6, spends, announcements) == []  # not spent
    groups = SCREENS.flow_groups(coins, spends, announcements)
    assert groups == [('creation', [(1, False), (4, True), (6, True)]), ('creation', [(4, False), (7, True)]),
                      ('announcements', [(1, False), (2, True), (4, True)]), ('announcements', [(4, False), (1, True)])]


def test_lines_share_a_lane_when_they_do_not_touch():
    import src.SCREENStiller as SCREENS
    assert SCREENS.link_lanes([(0, 3), (2, 5), (4, 6), (7, 9)], 5) == [0, 1, 0, 0]
    assert SCREENS.link_lanes([(0, 3), (1, 5), (2, 6)], 2) == [0, 1, None]  # no room for the third


def test_a_cat_amount_is_exact():
    import src.SCREENStiller as SCREENS
    assert SCREENS.cat_amount(2 ** 64 - 1) == '18,446,744,073,709,551.615' and SCREENS.cat_amount(5) == '0.005'


def test_the_bundles_that_spend_the_same_coins_are_related(tmp_path):
    import src.SCREENStiller as SCREENS
    conn = make_db(tmp_path, [(['std'], 'replaced', 10, 1, 0), (['std'], 'expired', 20, 2, 0),
                              (['std'], 'confirmed', 30, 3, 0), (['std'], 'confirmed', 5, 4, 0)])
    conn.execute("UPDATE spend_bundles SET replaced_by = 2 WHERE id = 1;")
    for bid in (2, 3):  # bundles 2 and 3 spend the coin of bundle 1 too
        conn.execute("INSERT INTO coin_spends (spend_bundle_id, spend_index, coin_id, parent_id, puzzle_hash, amount, "
                     "fingerprint) VALUES (?, 1, ?, ?, ?, ?, 'std');",
                     (bid, bytes([1, 0]) * 16, b'\1' * 32, b'\2' * 32, b'\0' * 8))
    related = WDB.related_bundles(conn, (1).to_bytes(32, 'big').hex())
    assert [(r['status'], r['relation'], r['shared']) for r in related] == [  # the oldest first, this one too
        ('replaced', 'this bundle', 1), ('expired', 'replaced this one', 1), ('confirmed', 'spends the same coins', 1)]
    assert WDB.related_bundles(conn, (2).to_bytes(32, 'big').hex())[0]['relation'] == 'replaced by this one'
    assert WDB.related_bundles(conn, '00' * 32) is None  # not saved
    rows, keys = SCREENS.sb_related_rows(related)
    assert rows[2][2] == '-' and keys[0] == '' and keys[1] == '0x' + (2).to_bytes(32, 'big').hex()
    alone = WDB.related_bundles(conn, (4).to_bytes(32, 'big').hex())
    assert len(alone) == 1 and SCREENS.sb_related_rows(alone)[0][0][0] == 'no other saved bundle spends these coins'


def test_the_counts_kept_by_the_triggers_match_a_full_count(tmp_path):
    import random
    conn = make_db(tmp_path, [])
    conn.execute("INSERT INTO bundle_patterns (id, fingerprints) VALUES (1, 'a'), (2, 'b'), (3, 'c');")
    never = ', '.join(f"'{s}'" for s in WDB.SB_NEVER_CONFIRMED)

    def full_count():
        patterns = {r[0]: r[1:] for r in conn.execute(
            f"SELECT pattern_id, COUNT(*), SUM(status IN ({never})), MIN(first_seen), MAX(first_seen), COUNT(fee) "
            f"FROM spend_bundles WHERE pattern_id IS NOT NULL GROUP BY pattern_id;")}
        actions = {r[0]: r[1:] for r in conn.execute(
            f"SELECT a.solution_action, COUNT(*), SUM(a.times), SUM(b.status IN ({never})), MIN(b.first_seen), MAX(b.first_seen) "
            f"FROM bundle_solution_actions a JOIN spend_bundles b ON b.id = a.spend_bundle_id GROUP BY a.solution_action;")}
        return patterns, actions

    def kept():
        actions = {k: (g['bundles'], g['times'], g['never_confirmed'], g['first_seen'], g['last_seen'])
                   for k, g in WDB.solution_action_stats(conn).items()}
        return {r[0]: r[1:6] for r in WDB.pattern_stats_rows(conn)}, actions

    rng = random.Random(7)
    statuses = ['pending', 'confirmed'] + list(WDB.SB_NEVER_CONFIRMED)
    for n in range(300):
        bid = conn.execute("INSERT INTO spend_bundles (spend_bundle_hash, first_seen, status, fee, aggregated_signature, "
                           "pattern_id) VALUES (?, ?, ?, ?, ?, ?);",
                           (n.to_bytes(32, 'big'), rng.random() * 1000, rng.choice(statuses),
                            rng.choice([None, rng.randrange(100)]), b'\0' * 96, rng.choice([None, 1, 2, 3]))).lastrowid
        for action in rng.sample(['swap', 'lock', 'mint'], rng.randrange(3)):
            conn.execute("INSERT OR IGNORE INTO bundle_solution_actions (spend_bundle_id, solution_action, times) VALUES (?, ?, ?);",
                         (bid, action, rng.randrange(1, 5)))
        ids = [r[0] for r in conn.execute("SELECT id FROM spend_bundles;")]
        op = rng.randrange(5)
        target = rng.choice(ids)
        if op == 0:
            conn.execute("UPDATE spend_bundles SET status = ?, first_seen = ? WHERE id = ?;",
                         (rng.choice(statuses), rng.random() * 1000, target))
        elif op == 1:  # classified again, or for the first time
            conn.execute("UPDATE spend_bundles SET pattern_id = ?, fee = ? WHERE id = ?;",
                         (rng.choice([None, 1, 2, 3]), rng.choice([None, 5]), target))
            conn.execute("DELETE FROM bundle_solution_actions WHERE spend_bundle_id = ?;", (target,))
            conn.execute("INSERT INTO bundle_solution_actions (spend_bundle_id, solution_action) VALUES (?, 'lock');",
                         (target,))
        elif op == 2:  # as the trim does: the solution actions, then the bundle
            conn.execute("DELETE FROM bundle_solution_actions WHERE spend_bundle_id = ?;", (target,))
            conn.execute("DELETE FROM spend_bundles WHERE id = ?;", (target,))
        elif op == 3:  # the other way round
            conn.execute("DELETE FROM spend_bundles WHERE id = ?;", (target,))
            conn.execute("DELETE FROM bundle_solution_actions WHERE spend_bundle_id = ?;", (target,))
        if n % 50 == 0:
            assert kept() == full_count()
    old = [r[0] for r in conn.execute("SELECT id FROM spend_bundles WHERE first_seen < 500;")]
    marks = ','.join('?' * len(old))
    conn.execute(f"DELETE FROM bundle_solution_actions WHERE spend_bundle_id IN ({marks});", old)  # a cleanup
    conn.execute(f"DELETE FROM spend_bundles WHERE id IN ({marks});", old)
    assert kept() == full_count()
    conn.execute("DELETE FROM spend_bundles WHERE pattern_id = 2;")
    assert kept() == full_count() and 2 not in kept()[0]


def test_the_medians_are_kept_and_computed_again_when_the_fees_change(tmp_path):
    conn = make_db(tmp_path, [(['std'], 'confirmed', fee, n, 0) for n, fee in enumerate([10, 20, 30], 1)])
    SCAN.classify_saved_bundles(conn)
    groups = SCAN.saved_bundle_groups(conn, Catalog())
    assert groups['patterns'][0]['median_fee'] == 20
    conn.execute("UPDATE spend_bundles SET fee = 100 WHERE fee = 10;")  # same count of fees: not stale
    assert SCAN.saved_bundle_groups(conn, Catalog())['patterns'][0]['median_fee'] == 20
    conn.execute("UPDATE spend_bundles SET fee = NULL WHERE fee = 20;")  # one fee less: computed again
    assert SCAN.saved_bundle_groups(conn, Catalog())['patterns'][0]['median_fee'] == 100
    assert WDB._median_stale(1000, 995) is False and WDB._median_stale(1000, 989) is True
    assert WDB._median_stale(50, 49) is True  # under 100: at every change


def test_the_pattern_names_are_stored_and_made_again_when_the_catalog_changes(tmp_path, monkeypatch):
    conn = make_db(tmp_path, BUNDLES)
    SCAN.classify_saved_bundles(conn)
    first = SCAN.saved_bundle_groups(conn, Catalog())
    named = []
    real = SCAN.pattern_label
    monkeypatch.setattr(SCAN, 'pattern_label', lambda catalog, key, labels: named.append(key) or real(catalog, key, labels))
    assert SCAN.saved_bundle_groups(conn, Catalog()) == first and named == []  # stored: none made
    monkeypatch.setattr(SCAN, 'pattern_labels_stamp', lambda: 'another catalog')
    assert SCAN.saved_bundle_groups(conn, Catalog())['patterns'] == first['patterns'] and len(named) == 4
    assert first['bundles'] == 5 and sum(first['pattern_bundles'].values()) == 5


def test_the_pattern_counts_are_built_for_a_db_that_has_bundles(tmp_path):
    conn = make_db(tmp_path, [(['std'], 'confirmed', 10, 1, 0), (['std'], 'expired', None, 2, 0)])
    SCAN.classify_saved_bundles(conn)
    conn.execute("DROP TABLE pattern_stats;")
    conn.execute("DELETE FROM sb_meta WHERE key = 'pattern_stats';")
    conn.commit()
    WDB.create_spend_bundle_db(conn)
    assert [r[1:6] for r in WDB.pattern_stats_rows(conn)] == [(2, 1, 1, 2, 1)]


def test_the_groups_are_read_once_for_the_screens_and_at_the_start(tmp_path, monkeypatch):
    conn = make_db(tmp_path, BUNDLES)
    conn.commit()
    monkeypatch.setattr(SCAN, 'SAVED_GROUPS', {'groups': None, 'generation': 0, 'loaded_at': 0.0, 'loading': False,
                                               'error': None, 'progress': None})
    monkeypatch.setattr(SCAN, 'CATALOG', Catalog())
    monkeypatch.setattr(SCAN.CONF, 'DB_SB', str(tmp_path / 'missing.db'))
    SCAN.warm_saved_groups(delay=0)  # no DB yet: nothing, no error, not made
    assert SCAN.SAVED_GROUPS['groups'] is None and not (tmp_path / 'missing.db').exists()
    monkeypatch.setattr(SCAN.CONF, 'DB_SB', str(tmp_path / 'sb.db'))
    SCAN.saved_groups_changed()
    SCAN.warm_saved_groups(delay=0)
    groups = SCAN.SAVED_GROUPS['groups']
    # published before the classification (nothing classified yet), then after it
    assert groups['bundles'] == 5 and len(groups['patterns']) == 3 and groups['generation'] == 2
    assert not SCAN.saved_groups_due()  # just read: the screens draw this one
    SCAN.saved_groups_changed()
    assert SCAN.saved_groups_due() and not SCAN.saved_groups_due()  # one read at a time


def test_a_deleted_pattern_takes_its_stored_name_with_it(tmp_path):
    conn = make_db(tmp_path, [(['std'], 'confirmed', 10, 1, 0), (['offer'], 'confirmed', 10, 2, 0)])
    SCAN.classify_saved_bundles(conn)
    SCAN.saved_bundle_groups(conn, Catalog())
    offer = next(i for i, k in WDB.bundle_pattern_keys(conn).items() if 'offer' in k)
    conn.execute("DELETE FROM spend_bundles WHERE id = 2;")
    assert WDB.delete_unused_bundle_patterns(conn) == 1
    assert offer not in WDB.bundle_pattern_keys(conn)
    assert conn.execute("SELECT COUNT(*) FROM pattern_stats WHERE pattern_id = ?;", (offer,)).fetchone()[0] == 0


def test_the_solution_actions_of_a_spend_are_beside_its_puzzle():
    import src.SCREENStiller as SCREENS
    coins = ['removed', {'coin_id': '0xaa', 'action': 'remove', 'puzzle': 'Pool', 'solution_actions': 'add, swap x3'},
             {'coin_id': '0xbb', 'action': 'remove', 'puzzle': None, 'solution_actions': ''}]
    rows = [['removed', ''], ['Pool', '1'], ['not revealed', '2']]
    legend, widths, shown = SCREENS.sb_with_actions(coins, ['puzzle', 'amount'], [24, None], rows)
    assert legend == ['puzzle', 'spend paths', 'amount'] and widths == [24, SCREENS.SB_ACTIONS_WIDTH, None]
    assert shown == [['removed', '', ''], ['Pool', 'add, swap x3', '1'], ['not revealed', '-', '2']]
    # no spend with an action: no column
    assert SCREENS.sb_with_actions(coins[2:], ['puzzle', 'amount'], [24, None], rows[2:]) == (
        ['puzzle', 'amount'], [24, None], rows[2:])
    spends = [{'coin_id': 'aa'}, {'coin_id': 'bb'}, {'coin_id': 'cc'}]
    assert SCREENS.sb_spend_labels(spends, coins[1:]) == ['Pool aa · add, swap x3', 'unknown bb', 'unknown cc']


def test_block_spend_bundles_returns_pattern_name(tmp_path, monkeypatch):
    import sqlite3
    from types import SimpleNamespace
    import src.CONFtiller as CONF
    import src.SCANtiller as SCAN
    import src.WDBtiller as WDB

    db = tmp_path / 'sb.db'
    conn = sqlite3.connect(db)
    WDB.create_spend_bundle_db(conn)
    cid = b'\x11' * 32
    bh = b'\x22' * 32
    sol = b'\x80'
    fp = WDB.SB_PLAIN_XCH_FINGERPRINT
    conn.execute("INSERT INTO spend_bundles (id, spend_bundle_hash, first_seen, status, aggregated_signature, fee, cost) "
                 "VALUES (1, ?, 1, 'confirmed', ?, 0, 100)", (bh, b'\xc0' + b'\x00' * 95))
    conn.execute("INSERT INTO coin_spends (spend_bundle_id, spend_index, coin_id, parent_id, puzzle_hash, amount, "
                 "solution, fingerprint) VALUES (1, 0, ?, ?, ?, 1, ?, ?)",
                 (cid, b'\x00' * 32, b'\x00' * 32, sol, fp))
    conn.commit()
    conn.close()

    monkeypatch.setattr(CONF, 'DB_SB', db)
    scanner = SimpleNamespace(known_txs=lambda: [])
    res = SCAN.block_spend_bundles(scanner, {cid.hex(): sol.hex()})
    assert len(res) == 1 and len(res[0]) == 7
    assert res[0][0] == bh.hex() and res[0][4] == 'saved' and res[0][6]
