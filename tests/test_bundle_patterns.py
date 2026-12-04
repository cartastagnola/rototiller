"""The patterns of the spend bundles (SCAN.bundle_pattern): the puzzle names sorted, a repeated one
with 'xN'; the grouping, the summaries from the DB and the rows of the spend bundles view"""
import sqlite3
import time

import src.SCANtiller as SCAN
import src.WDBtiller as WDB


class Catalog:
    """The labels of a few fingerprints, and how many times it was asked"""
    names = {'std': 'standard transaction', 'cat': 'CAT standard transaction', 'offer': 'settlement_payments'}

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


def _b(fingerprints, status='confirmed', fee=None, first_seen=0, keep=0, h='00'):
    return {'fingerprints': fingerprints, 'status': status, 'fee': fee, 'first_seen': first_seen,
            'keep': keep, 'hash': h, 'block_height': None, 'cost': None}


def test_bundles_are_grouped_by_pattern_biggest_first():
    bundles = [_b(['std'], fee=10, first_seen=1), _b(['std', 'std'], first_seen=2), _b(['std'], 'expired', 30, 5),
               _b(['std'], fee=20, first_seen=3), _b(['offer', 'cat'], 'replaced', first_seen=4)]
    patterns = SCAN.bundle_patterns(Catalog(), bundles)
    assert [(p['pattern'], p['bundles']) for p in patterns] == [
        ('standard transaction', 3), ('CAT standard transaction & settlement_payments', 1),
        ('standard transaction xN', 1)]
    std = patterns[0]
    assert std['share'] == 3 / 5 and std['never_confirmed'] == 1 and std['median_fee'] == 20
    assert (std['first_seen'], std['last_seen']) == (1, 5)
    assert patterns[2]['median_fee'] is None
    assert bundles[4]['pattern'] == 'CAT standard transaction & settlement_payments'


def test_the_summaries_have_the_fingerprints_in_order_newest_first(tmp_path):
    conn = sqlite3.connect(tmp_path / 'sb.db')
    WDB.create_spend_bundle_db(conn)
    for n, (age, fps) in enumerate([(10, ['b', 'a']), (1, ['c'])], 1):
        bid = conn.execute("INSERT INTO spend_bundles (spend_bundle_hash, first_seen, status, aggregated_signature, keep) "
                           "VALUES (?, ?, 'pending', ?, ?);", (n.to_bytes(32, 'big'), time.time() - age,
                                                               b'\0' * 96, n == 2)).lastrowid
        for i, fp in enumerate(fps):
            conn.execute("INSERT INTO coin_spends (spend_bundle_id, spend_index, coin_id, parent_id, puzzle_hash, "
                         "amount, fingerprint) VALUES (?, ?, ?, ?, ?, ?, ?);",
                         (bid, i, bytes([n, i]) * 16, b'\1' * 32, b'\2' * 32, b'\0' * 8, fp))
    conn.commit()
    out = WDB.spend_bundle_summaries(conn)
    assert [b['fingerprints'] for b in out] == [['c'], ['b', 'a']]
    assert out[0]['keep'] == 1 and out[0]['hash'] == (2).to_bytes(32, 'big').hex()


def test_the_rows_of_the_view_follow_the_tab_the_pattern_and_the_filter():
    import src.ELEMENTStiller as ELEMENTS
    import src.SCREENStiller as SCREENS
    bundles = [_b(['std'], h='aa', keep=1), _b(['std', 'cat'], 'expired', h='bb'), _b(['std'], h='cc')]
    patterns = SCAN.bundle_patterns(Catalog(), bundles)
    rows, keys = SCREENS.sb_pattern_rows(patterns, ELEMENTS.parse_filter('cat'))
    assert keys == ['CAT standard transaction & standard transaction']
    rows, keys, found = SCREENS.sb_bundle_rows(bundles, [], 'standard transaction')
    assert keys == ['0xaa', '0xcc'] and found == 2
    rows, keys, found = SCREENS.sb_bundle_rows(bundles, [], watched=True)
    assert keys == ['0xaa']
    rows, keys, found = SCREENS.sb_bundle_rows(bundles, ELEMENTS.parse_filter('expired'))
    assert keys == ['0xbb'] and rows[0][1] == 'expired'
    rows, keys, found = SCREENS.sb_bundle_rows(bundles, [], limit=1)
    assert len(rows) == 1 and found == 3


def test_the_fee_of_a_bundle_in_xch_or_mojos():
    """ui rule 18: XCH when it reads, mojos with ω below 0.001 XCH (it was 6 decimals: 50 mojos showed 0.000000)"""
    import src.SCREENStiller as SCREENS
    assert SCREENS._sb_fee(50).strip() == '50 ω'
    assert SCREENS._sb_fee(1_500_000_000_000).strip() == '1.5'
    assert SCREENS._sb_fee(None) == '-'
    bundles = [_b(['std'], h='aa')]
    SCAN.bundle_patterns(Catalog(), bundles)  # it gives each bundle its pattern
    rows, _, _ = SCREENS.sb_bundle_rows(bundles, [])
    assert len(rows[0]) == len(SCREENS.SB_BUNDLES_LEGEND)
