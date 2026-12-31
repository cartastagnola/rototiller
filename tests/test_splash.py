import json
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from threading import Thread

import pytest

import src.SERVICEStiller as SERVICES
import src.WDBtiller as WDB
import src.ELEMENTStiller as ELEMENTS


@pytest.mark.parametrize(
    ("system", "machine", "expected"),
    [
        ("Linux", "x86_64", "splash-linux-amd64"),
        ("Linux", "aarch64", "splash-linux-arm64"),
        ("Darwin", "arm64", "splash-darwin-arm64"),
        ("Darwin", "AMD64", "splash-darwin-amd64"),
        ("Windows", "AMD64", "splash-amd64.exe"),
        ("FreeBSD", "x86_64", "splash-freebsd-amd64"),
        ("Windows", "arm64", None),
        ("FreeBSD", "arm64", None),
    ],
)
def test_splash_release_asset(system, machine, expected):
    assert SERVICES.splash_release_asset(system, machine) == expected


def test_splash_user_data_dir_is_per_user(tmp_path):
    path = SERVICES.splash_user_data_dir(
        "Linux", {"XDG_DATA_HOME": str(tmp_path / "user-data")}, tmp_path
    )
    assert path == tmp_path / "user-data" / "rototiller" / "splash"


def test_uninstall_removes_only_rototiller_managed_files(tmp_path, monkeypatch):
    install_dir = tmp_path / "managed"
    config_dir = tmp_path / "config"
    install_dir.mkdir()
    config_dir.mkdir()
    manager = SERVICES.SplashManager(
        install_dir=install_dir,
        db_path=tmp_path / "offers.db",
        config_dir=config_dir,
    )
    if manager.binary_name is None:
        pytest.skip("Splash does not publish a binary for this platform")
    managed_binary = install_dir / manager.binary_name
    managed_binary.write_text("managed executable")
    version_file = install_dir / "version.txt"
    assert manager.managed_binary() is None
    with pytest.raises(RuntimeError, match="Rototiller-managed"):
        manager.uninstall()
    version_file.write_text("0.3.0")
    partial_file = install_dir / f"{manager.binary_name}.part"
    partial_file.write_text("partial")
    identity_file = config_dir / "identity.json"
    identity_file.write_text("{}")
    log_file = config_dir / "splash.log"
    log_file.write_text("log")
    system_binary = tmp_path / "system-splash"
    system_binary.write_text("system executable")
    monkeypatch.setattr(SERVICES.shutil, "which", lambda _name: str(system_binary))

    assert manager.managed_binary() == managed_binary
    assert manager.uninstall() == managed_binary
    assert not managed_binary.exists()
    assert not version_file.exists()
    assert not partial_file.exists()
    assert identity_file.exists()
    assert log_file.exists()
    assert system_binary.exists()

    with pytest.raises(RuntimeError, match="Rototiller-managed"):
        manager.uninstall()


def test_offer_database_deduplicates_and_searches_literal_text(tmp_path):
    db_path = tmp_path / "offers.db"
    first_hash = WDB.save_splash_offer("offer1_alpha%beta", db_path, seen_at=10)
    assert WDB.save_splash_offer("offer1_alpha%beta", db_path, seen_at=20) == first_hash
    WDB.save_splash_offer("offer1_other", db_path, seen_at=90_000)

    def load(text):
        rest, after, before = WDB.split_splash_dates(text)
        return [row["offer"] for row in WDB.load_splash_offers(
            ELEMENTS.parse_filter(rest), after, before, db_path=db_path)]

    offers = WDB.load_splash_offers(ELEMENTS.parse_filter("alpha%beta"), db_path=db_path)
    assert len(offers) == 1
    assert offers[0]["offer_digest"] == first_hash
    assert offers[0]["first_seen"] == 10
    assert offers[0]["last_seen"] == 20
    assert offers[0]["sightings"] == 2
    assert WDB.splash_offer_count(db_path) == 2
    assert load("after:1970-01-02") == ["offer1_other"]
    assert load("before:1970-01-01") == ["offer1_alpha%beta"]
    # and, or, not, exact text (rule 4 of docs/ui-rules.md), ASCII case ignored
    assert load("OFFER1 -other") == ["offer1_alpha%beta"]
    assert load("nothing | other") == ["offer1_other"]
    assert load('"_alpha%" beta') == ["offer1_alpha%beta"]
    assert load("alpha other") == []
    assert load(first_hash[:12]) == ["offer1_alpha%beta"]
    assert load("offer1 after:1970-01-02") == ["offer1_other"]
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        WDB.split_splash_dates("after:not-a-date")


def test_local_offer_hook_persists_only_valid_offer_payloads(tmp_path):
    db_path = tmp_path / "offers.db"
    server = ThreadingHTTPServer(("127.0.0.1", 0), SERVICES.SplashManager._offer_handler())
    server.daemon_threads = True
    server.db_path = db_path
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/offers"
    try:
        body = json.dumps({"offer": "offer1_from_splash"}).encode()
        request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=3) as response:
            assert response.status == 204
        assert WDB.splash_offer_count(db_path) == 1

        request = urllib.request.Request(url, data=b'{"wrong":"value"}')
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request, timeout=3)
        assert error.value.code == 400
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _node_db(path, coins):
    """A node DB with only coin_record: (coin_id, confirmed_index, spent_index, timestamp)"""
    import sqlite3
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE coin_record (coin_name BLOB PRIMARY KEY, confirmed_index BIGINT, "
                 "spent_index BIGINT, timestamp BIGINT)")
    conn.executemany("INSERT INTO coin_record VALUES (?, ?, ?, ?)", coins)
    conn.commit()
    return conn


def test_offer_state_read_once_then_checked_on_chain(tmp_path, monkeypatch):
    infos = {  # offer text -> what read_splash_offer finds in it
        'open': {'coins': [b'a' * 32], 'expires_height': None, 'expires_time': None},
        'taken': {'coins': [b'b' * 32, b'c' * 32], 'expires_height': 200, 'expires_time': None},
        'late_spend': {'coins': [b'd' * 32], 'expires_height': 105, 'expires_time': None},
        'old_time': {'coins': [b'e' * 32], 'expires_height': None, 'expires_time': 1_500},
        'not_on_chain': {'coins': [b'f' * 32], 'expires_height': None, 'expires_time': 99_999},
    }

    def read(offer):
        if offer == 'broken':
            raise ValueError("not an offer")
        return dict(infos[offer], offered=[['xch', 'XCH', 1]], requested=[['ab' * 32, 'CAT', 1000]])
    monkeypatch.setattr(WDB, 'read_splash_offer', read)
    db = tmp_path / 'offers.db'
    for offer in list(infos) + ['broken']:
        WDB.save_splash_offer(offer, db)
    node = _node_db(tmp_path / 'node.db', [
        (b'a' * 32, 90, 0, 900), (b'b' * 32, 90, 0, 900), (b'c' * 32, 91, 150, 910),
        (b'd' * 32, 92, 120, 920), (b'e' * 32, 93, 0, 930),
        (b'x' * 32, 120, 0, 1_200), (b'y' * 32, 150, 0, 1_500), (b'z' * 32, 300, 0, 3_000)])  # 300: the tip
    conn = WDB.splash_connection(db)
    assert WDB.read_new_splash_offers(conn) == 6
    assert WDB.read_new_splash_offers(conn) == 0  # read once
    assert WDB.check_splash_offers(conn, node) == {'active': 2, 'closed': 1, 'expired': 2}
    states = {o['offer']: o for o in WDB.load_splash_offers(db_path=db)}
    assert {k: v['status'] for k, v in states.items()} == {
        'open': 'active', 'taken': 'closed', 'late_spend': 'expired', 'old_time': 'expired',
        'not_on_chain': 'active', 'broken': 'unreadable'}
    assert states['taken']['closed_height'] == 150 and states['taken']['ended_at'] == 1_500
    assert states['late_spend']['ended_at'] == 1_200  # spent after its expiry height: expired there
    assert states['open']['requested'] == [['ab' * 32, 'CAT', 1000]]
    assert [o['offer'] for o in WDB.load_splash_offers(db_path=db, status='closed')] == ['taken']

    # the keep policies: everything deletes nothing; days only the offers ended long ago
    stats = WDB.splash_storage_stats(conn, 'active')
    assert stats['by_status'] == {'active': 2, 'closed': 1, 'expired': 2, 'unreadable': 1} and stats['to_delete'] == 4
    assert WDB.delete_splash_offers(conn, 'everything') == 0
    conn.execute("UPDATE splash_offers SET last_seen = 10 WHERE offer = 'broken'")
    conn.commit()
    assert WDB.delete_splash_offers(conn, 'days', now=10 + 7 * 86400 + 1, days=365) == 0
    assert WDB.delete_splash_offers(conn, 'days', now=10 + 7 * 86400 + 1, days=7) == 1
    assert WDB.keep_label(WDB.SPLASH_KEEPS, 'days', 7) == "delete the ended offers after 1 week"
    assert WDB.keep_label(WDB.SPLASH_KEEPS, 'active', 7) == "keep only the active offers"
    assert WDB.delete_splash_offers(conn, 'active') == 3
    assert sorted(o['offer'] for o in WDB.load_splash_offers(db_path=db)) == ['not_on_chain', 'open']
    assert WDB.splash_storage_stats(conn, 'all')['to_delete'] == 2  # the clear: every offer
    assert conn.execute("SELECT COUNT(*) FROM splash_offer_coins").fetchone()[0] == 2  # with their coins


def test_old_offer_db_gets_the_state_columns(tmp_path):
    import sqlite3
    db = tmp_path / 'old.db'
    old = sqlite3.connect(db)
    old.execute("CREATE TABLE splash_offers (offer_digest TEXT PRIMARY KEY, offer TEXT NOT NULL, "
                "first_seen REAL NOT NULL, last_seen REAL NOT NULL, sightings INTEGER NOT NULL DEFAULT 1)")
    old.execute("INSERT INTO splash_offers VALUES ('d', 'offer1', 1, 2, 1)")
    old.commit()
    old.close()
    offers = WDB.load_splash_offers(db_path=db)
    assert offers[0]['status'] is None and offers[0]['offered'] is None


def test_splash_close_kind_taken_or_cancelled():
    a, b = b'a' * 32, b'b' * 32
    nonce = b'n' * 32
    blocks = {10: [b'x' + nonce + b'y'], 11: [b'nothing'], 12: None}
    kind = lambda coins, spent, n=nonce: WDB.splash_close_kind(coins, spent, n, blocks.get)
    assert kind([a, b], {a: 10}) == 'cancelled'            # a coin still unspent
    assert kind([a, b], {a: 10, b: 11}) == 'cancelled'     # spent in two blocks
    assert kind([a, b], {a: 10, b: 10}) == 'taken'         # one block, with the settlement nonce
    assert kind([a], {a: 11}) == 'cancelled'               # one block, no nonce
    assert kind([a], {a: 12}) == 'closed'                  # the block not read
    assert kind([a], {a: 10}, None) == 'closed'            # an offer that asks nothing


def test_check_tells_taken_from_cancelled_and_search_finds_tickers(tmp_path, monkeypatch):
    nonce = b'n' * 32
    infos = {
        'taken': {'coins': [b'a' * 32], 'nonce': nonce, 'requested': [['ab' * 32, 'CAT', 5000]]},
        'cancelled': {'coins': [b'b' * 32], 'nonce': b'm' * 32, 'requested': [['xch', 'XCH', 1]]},
    }
    monkeypatch.setattr(WDB, 'read_splash_offer', lambda offer: dict(
        infos[offer], offered=[['xch', 'XCH', 7]], expires_height=None, expires_time=None))
    db = tmp_path / 'offers.db'
    for offer in infos:
        WDB.save_splash_offer(offer, db)
    node = _node_db(tmp_path / 'node.db', [(b'a' * 32, 90, 100, 900), (b'b' * 32, 90, 100, 900),
                                          (b'z' * 32, 101, 0, 1_010)])
    conn = WDB.splash_connection(db)
    WDB.read_new_splash_offers(conn)
    assert WDB.check_splash_offers(conn, node, {100: [b'..' + nonce]}.get) == {'taken': 1, 'cancelled': 1}
    assert [o['offer'] for o in WDB.load_splash_offers(db_path=db, status='taken')] == ['taken']

    aliases = {'sbx': ['ab' * 32], 'xch': ['xch']}
    find = lambda text: sorted(o['offer'] for o in WDB.load_splash_offers(
        ELEMENTS.parse_filter(text), db_path=db, aliases=aliases))
    assert find('SBX') == ['taken']                 # the ticker: in what it asks
    assert find('xch') == ['cancelled', 'taken']    # both give XCH
    assert find('-SBX') == ['cancelled']
    assert find('ab' * 32) == ['taken']             # an asset id, without alias


def _sb_db(path, bundles):
    """A spend bundle DB with only what the offers read: (id, hash, status, height, [(coin, solution)])"""
    import sqlite3
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE spend_bundles (id INTEGER PRIMARY KEY, spend_bundle_hash BLOB, status TEXT, block_height INT)")
    conn.execute("CREATE TABLE coin_spends (coin_id BLOB, spend_bundle_id INT, solution BLOB)")
    for bundle_id, bundle_hash, status, height, spends in bundles:
        conn.execute("INSERT INTO spend_bundles VALUES (?, ?, ?, ?)", (bundle_id, bundle_hash, status, height))
        conn.executemany("INSERT INTO coin_spends VALUES (?, ?, ?)", [(c, bundle_id, s) for c, s in spends])
    conn.commit()
    return conn


def test_taking_in_the_mempool_then_taken_with_its_bundle(tmp_path, monkeypatch):
    nonce = b'n' * 32
    coins = {'offer_a': b'a' * 32, 'offer_b': b'b' * 32}
    monkeypatch.setattr(WDB, 'read_splash_offer', lambda offer: {
        'coins': [coins[offer]], 'nonce': nonce if offer == 'offer_a' else b'm' * 32,
        'offered': [['xch', 'XCH', 1]], 'requested': [['xch', 'XCH', 2]], 'expires_height': None, 'expires_time': None})
    db = tmp_path / 'offers.db'
    for offer in coins:
        WDB.save_splash_offer(offer, db)
    conn = WDB.splash_connection(db)
    WDB.read_new_splash_offers(conn)
    node = _node_db(tmp_path / 'node.db', [(b'a' * 32, 90, 0, 900), (b'b' * 32, 90, 0, 900), (b'z' * 32, 99, 0, 990)])
    assert WDB.check_splash_offers(conn, node) == {'active': 2}

    # in the mempool: a bundle with the nonce of offer_a takes it; offer_b's coin is spent without its nonce
    sb = _sb_db(tmp_path / 'sb.db', [(1, b'T' * 32, 'pending', None, [(b'a' * 32, b'sol'), (b'x' * 32, b'..' + nonce)]),
                                     (2, b'C' * 32, 'pending', None, [(b'b' * 32, b'cancel')])])
    assert WDB.mark_splash_takings(conn, sb) == {'taking': 1, 'active again': 0}
    status = lambda: {o['offer']: (o['status'], o['bundle_hash']) for o in WDB.load_splash_offers(db_path=db)}
    assert status() == {'offer_a': ('taking', ('T' * 32).encode().hex()), 'offer_b': ('active', None)}

    # the bundle left the mempool without a block: active again
    sb.execute("UPDATE spend_bundles SET status = 'replaced' WHERE id = 1")
    sb.commit()
    assert WDB.mark_splash_takings(conn, sb) == {'taking': 0, 'active again': 1}
    assert status()['offer_a'] == ('active', None)

    # the block at 100 spends both: taken with its confirmed bundle; the recorder confirms the other late
    sb.execute("UPDATE spend_bundles SET status = 'confirmed', block_height = 100 WHERE id = 1")
    sb.commit()
    node.execute("UPDATE coin_record SET spent_index = 100")
    node.execute("INSERT INTO coin_record VALUES (?, 100, 0, 1000)", (b'y' * 32,))
    node.commit()
    counts = WDB.check_splash_offers(conn, node, {100: [b'..' + nonce, b'cancel']}.get, sb)
    assert counts == {'taken': 1, 'cancelled': 1}
    assert status() == {'offer_a': ('taken', ('T' * 32).encode().hex()), 'offer_b': ('cancelled', None)}
    sb.execute("UPDATE spend_bundles SET status = 'confirmed', block_height = 100 WHERE id = 2")
    sb.commit()
    assert WDB.link_splash_bundles(conn, sb, [], 101) == 1  # tried again in the next blocks
    assert status()['offer_b'] == ('cancelled', ('C' * 32).encode().hex())


def _one_offer(tmp_path, monkeypatch, expires_height=None):
    """An active offer (nonce n) on coin a, the node at height 100"""
    monkeypatch.setattr(WDB, 'read_splash_offer', lambda offer: {
        'coins': [b'a' * 32], 'nonce': b'n' * 32, 'offered': [['xch', 'XCH', 1]], 'requested': [['xch', 'XCH', 2]],
        'expires_height': expires_height, 'expires_time': None})
    db = tmp_path / 'offers.db'
    WDB.save_splash_offer('offer', db)
    conn = WDB.splash_connection(db)
    WDB.read_new_splash_offers(conn)
    node = _node_db(tmp_path / 'node.db', [(b'a' * 32, 50, 0, 500), (b'z' * 32, 100, 0, 1000)])
    row = lambda: conn.execute("SELECT status, closed_height, ended_at, bundle_hash FROM splash_offers").fetchone()
    return conn, node, row


def test_an_expired_offer_does_not_keep_the_pending_bundle(tmp_path, monkeypatch):
    conn, node, row = _one_offer(tmp_path, monkeypatch, expires_height=101)
    sb = _sb_db(tmp_path / 'sb.db', [(1, b'T' * 32, 'pending', None, [(b'a' * 32, b'..' + b'n' * 32)])])
    WDB.check_splash_offers(conn, node, None, sb)
    WDB.mark_splash_takings(conn, sb)
    WDB.check_splash_offers(conn, node, None, sb)
    assert row() == ('taking', None, None, b'T' * 32)
    node.execute("INSERT INTO coin_record VALUES (?, 101, 0, 1010)", (b'y' * 32,))
    assert WDB.check_splash_offers(conn, node, None, sb) == {'expired': 1}
    assert row() == ('expired', None, 1010, None)
    assert WDB.check_splash_offers(conn, node, None, sb) == {}


def test_a_reorg_makes_a_taken_offer_active_again(tmp_path, monkeypatch):
    conn, node, row = _one_offer(tmp_path, monkeypatch)
    blocks = {100: [b'..' + b'n' * 32], 101: [b'cancel']}
    node.execute("UPDATE coin_record SET spent_index = 100 WHERE coin_name = ?", (b'a' * 32,))
    assert WDB.check_splash_offers(conn, node, blocks.get) == {'taken': 1}
    assert WDB.check_splash_offers(conn, node, blocks.get) == {} and row()[:2] == ('taken', 100)
    node.execute("UPDATE coin_record SET spent_index = 0 WHERE coin_name = ?", (b'a' * 32,))
    assert WDB.check_splash_offers(conn, node, blocks.get) == {'active': 1}
    assert row() == ('active', None, None, None)
    # taken again, then a reorg gives the coin to a cancel in the next block
    node.execute("UPDATE coin_record SET spent_index = 100 WHERE coin_name = ?", (b'a' * 32,))
    WDB.check_splash_offers(conn, node, blocks.get)
    node.execute("UPDATE coin_record SET spent_index = 101 WHERE coin_name = ?", (b'a' * 32,))
    node.execute("INSERT INTO coin_record VALUES (?, 101, 0, 1010)", (b'y' * 32,))
    assert WDB.check_splash_offers(conn, node, blocks.get) == {'cancelled': 1} and row()[:2] == ('cancelled', 101)
    # an old end is not checked again
    node.execute("INSERT INTO coin_record VALUES (?, 200, 0, 2000)", (b'x' * 32,))
    node.execute("UPDATE coin_record SET spent_index = 0 WHERE coin_name = ?", (b'a' * 32,))
    assert WDB.check_splash_offers(conn, node, blocks.get) == {}


def test_side_words_find_a_pair_either_way_round(tmp_path, monkeypatch):
    sbx = 'ab' * 32
    sides = {'sell_sbx': ([['xch', 'XCH', 2 * 10**12]], [[sbx, 'CAT', 1000_000]]),
             'buy_sbx': ([[sbx, 'CAT', 500_000]], [['xch', 'XCH', 10**12]]),
             'nft': ([['cd' * 32, 'singleton', 1]], [['xch', 'XCH', 5]])}
    monkeypatch.setattr(WDB, 'read_splash_offer', lambda offer: {
        'coins': [offer.encode().ljust(32, b'.')], 'nonce': None, 'offered': sides[offer][0],
        'requested': sides[offer][1], 'expires_height': None, 'expires_time': None})
    db = tmp_path / 'offers.db'
    for offer in sides:
        WDB.save_splash_offer(offer, db)
    WDB.read_new_splash_offers(WDB.splash_connection(db))
    aliases = {'sbx': [sbx], 'xch': ['xch']}

    def find(search):
        text, found_sides = WDB.split_splash_sides(search)
        return sorted(o['offer'] for o in WDB.load_splash_offers(
            ELEMENTS.parse_filter(text), db_path=db, aliases=aliases, sides=found_sides))
    assert find('gives:SBX') == ['buy_sbx']
    assert find('asks:xch') == ['buy_sbx', 'nft']
    assert find('pair:SBX/XCH') == ['buy_sbx', 'sell_sbx']
    assert find('pair:XCH/sbx gives:xch') == ['sell_sbx']
    assert find('gives:' + 'cd' * 32) == ['nft']  # an asset id
    with pytest.raises(ValueError):
        WDB.split_splash_sides('pair:SBX')


def test_price_and_fee_texts():
    import src.SCREENStiller as SCREENS
    offer = {'offered': [['xch', 'XCH', 2 * 10**12]], 'requested': [['ab' * 32, 'CAT', 1000_000]], 'fee': 50_000_000}
    cats = {'ab' * 32: {'ticker': 'SBX'}}
    assert SCREENS.splash_price_text(offer, cats) == '0.002 XCH/SBX'
    assert SCREENS.splash_price_text({'offered': [['cd' * 32, 'singleton', 1]], 'requested': [['xch', 'XCH', 5]]}, cats) == '-'
    assert SCREENS.splash_fee_text(offer) == '0.00005 XCH'
    assert SCREENS.splash_fee_text({'fee': None}) == '-'


def test_asset_list_and_the_uses_filter(tmp_path, monkeypatch):
    sbx, nft = 'ab' * 32, 'cd' * 32
    sides = {'sell_sbx': ([['xch', 'XCH', 2]], [[sbx, 'CAT', 1000]]),
             'buy_sbx': ([[sbx, 'CAT', 500]], [['xch', 'XCH', 1]]),
             'nft': ([[nft, 'singleton', 1]], [['xch', 'XCH', 5]])}
    monkeypatch.setattr(WDB, 'read_splash_offer', lambda offer: {
        'coins': [offer.encode().ljust(32, b'.')], 'nonce': None, 'offered': sides[offer][0],
        'requested': sides[offer][1], 'expires_height': None, 'expires_time': None})
    db = tmp_path / 'offers.db'
    for offer in sides:
        WDB.save_splash_offer(offer, db)
    WDB.read_new_splash_offers(WDB.splash_connection(db))
    assert WDB.splash_offer_assets(db) == {'xch': 3, sbx: 2}  # not the NFT
    used = WDB.load_splash_offers(db_path=db, sides=[('uses', [sbx])])
    assert sorted(o['offer'] for o in used) == ['buy_sbx', 'sell_sbx']


# two partial offers seen on mainnet: XCH for a CAT, and a CAT for XCH
PARTIAL_XCH = (
    'partial1qqr83wcuu2rykcmqvpste4meatsct72wxd77wzffc4hp2yfmdw4m50xkshamtm7ddkelxt6dzaszgqqcrqvfss4cnucg'
    'pjs3kr8l7tmc5watm74gaumhxj7a9nlppht87xhyct9vzulw00pdktl275tshp3zxkz49dvf0a0lq54z2n6v6sfkym78nmclryek'
    'fe6vknhed96rwaljhyxhyhsay4zahcl7gwdcvpccdq9sqmhrgsxsxpgwjk')
PARTIAL_CAT = (
    'partial1qqr83wcuu2rykcmqvps0cfrs6an6nukpfhzm4a2uaw6892h8tj0hqv90trl04mxwqhvkzzm9tsvqjqqxprs04lmlc8l2'
    'memez7tna7l4x0g5xl4llwzcpzwdhl32ahlx6z6ndl8vjx58av0vlupfty38ym4qnvdhv08l37zfrvnm5ed8ls6t4xeml8wqvwd0'
    '36f29mt3uqg9nuxtfwpwhvx6kwayt8fmxg0mkdy904du7k3ytlea8e85fnr9mjak47wqkrjywq507emvkx08tz5ppzp6rmwtqdgw'
    '05s2qqqt88mgvvcmhdtg')


def test_a_partial_offer_is_read_with_the_coin_it_has_on_chain():
    xch, cat = WDB.read_splash_offer(PARTIAL_XCH), WDB.read_splash_offer(PARTIAL_CAT)
    assert xch['partial_coin'].hex() == '01f30d12778c20c30f54c8b78aa3bb33d5adf108fd4bcaff9c5a6e503ab0d330'
    assert xch['offered'] == [['xch', 'XCH', 10**10]]
    assert xch['requested'] == [['ec25b77bc54df637392d6a0f542de65f45020405d0f36ced723bff2870c378b1', 'CAT', 59]]
    assert cat['partial_coin'].hex() == '3b1f6ea89b5ed8d9ad83abd4c7d109e928468271612f66b796ca0a87e43dc3a7'
    assert cat['offered'][0][1:] == ['CAT', 10] and cat['requested'] == [['xch', 'XCH', 10**10]]
    assert cat['nonce'] is None and cat['expires_time'] is None and cat['coins'] == [cat['partial_coin']]
    with pytest.raises(ValueError):
        WDB.read_splash_offer(PARTIAL_XCH[:-1] + 'q')  # a wrong checksum


def test_a_partial_offer_is_followed_from_fill_to_fill(tmp_path):
    import sqlite3
    import src.CONFtiller as CONF
    import src.PUZZLEtiller as PUZ
    db = tmp_path / 'offers.db'
    WDB.save_splash_offer(PARTIAL_XCH, db)
    conn = WDB.splash_connection(db)
    # saved before the partial offers were read: read again, once
    conn.execute("UPDATE splash_offers SET status = 'unreadable', offered = '[]', requested = '[]'")
    conn.commit()
    assert WDB.read_new_splash_offers(conn) == 1 and WDB.read_new_splash_offers(conn) == 0
    offer = lambda: WDB.load_splash_offers(db_path=db)[0]
    first, second = WDB.read_splash_offer(PARTIAL_XCH)['partial_coin'], b'2' * 32

    node = sqlite3.connect(tmp_path / 'node.db')
    node.execute("CREATE TABLE coin_record (coin_name BLOB PRIMARY KEY, confirmed_index BIGINT, spent_index BIGINT, "
                 "timestamp BIGINT, puzzle_hash BLOB, coin_parent BLOB, amount BLOB)")
    add = lambda name, height, parent=b'', amount=0, puzzle_hash=b'p' * 32: node.execute(
        "INSERT INTO coin_record VALUES (?, ?, 0, ?, ?, ?, ?)",
        (name, height, height * 10, puzzle_hash, parent, amount.to_bytes(8, 'big')))
    spend = lambda name, height: node.execute("UPDATE coin_record SET spent_index = ? WHERE coin_name = ?", (height, name))
    fill = b'..' + CONF.catalog_bytecode(PUZ.PARTIAL_OFFER_MOD_HASH) + b'..'
    solutions = {}
    check = lambda: WDB.check_splash_offers(conn, node, coin_solution=lambda height, coin: solutions.get((height, coin)))

    add(b'z' * 32, 100)  # the tip; the offer's coin is not on chain yet
    assert check() == {'active': 1} and offer()['amount_left'] is None
    add(first, 100, b'm' * 32, 10**10)
    assert check() == {'active': 1} and offer()['amount_left'] == 10**10

    # a fill: a new coin with the rest (the taker's coin has another puzzle hash)
    sb = _sb_db(tmp_path / 'sb.db', [(1, b'F' * 32, 'pending', None, [(second, fill)]),
                                     (2, b'C' * 32, 'pending', None, [(b'c' * 32, b'cancel')])])
    assert WDB.mark_splash_takings(conn, sb) == {'taking': 0, 'active again': 0}  # that coin is not known yet
    spend(first, 101)
    add(second, 101, first, 4 * 10**9)
    add(b't' * 32, 101, first, 6 * 10**9, b't' * 32)
    assert check() == {'active': 1}
    assert (offer()['status'], offer()['amount_left'], offer()['partial']) == ('active', 4 * 10**9, True)
    assert WDB.mark_splash_takings(conn, sb) == {'taking': 1, 'active again': 0}  # the second fill, in the mempool
    sb.execute("UPDATE coin_spends SET solution = ? WHERE coin_id = ?", (b'claw-back', second))
    assert WDB.mark_splash_takings(conn, sb) == {'taking': 0, 'active again': 1}  # a claw-back is not a taking

    spend(second, 102)
    add(b'y' * 32, 102)
    solutions[(102, second)] = b'the puzzle of the maker'
    assert check() == {'cancelled': 1} and offer()['amount_left'] == 4 * 10**9  # what the maker took back
    spend(second, 0)  # a reorg, then another end: a fill of all that was left
    assert check() == {'active': 1}
    spend(second, 102)
    solutions[(102, second)] = fill
    assert check() == {'taken': 1} and offer()['amount_left'] == 0 and offer()['closed_height'] == 102


def test_what_is_left_of_a_partial_offer_is_shown():
    import src.SCREENStiller as SCREENS
    side = [['xch', 'XCH', 3 * 10**12]]
    assert SCREENS.splash_side_text(side, {}, 12 * 10**11) == '1.2 of 3 XCH'
    assert SCREENS.splash_side_text(side, {}, 3 * 10**12) == SCREENS.splash_side_text(side, {}) == '3 XCH'
    assert SCREENS.splash_side_text([['ab' * 32, 'CAT', 5000]], {'ab' * 32: {'ticker': 'SBX'}}, 0) == '0 of 5 SBX'


def test_save_splash_offer_notifies_only_when_unchecked(tmp_path):
    db_path = tmp_path / "offers.db"
    calls = []
    WDB.save_splash_offer("offer1_new", db_path, on_unchecked=lambda: calls.append("new"))
    assert calls == ["new"]
    # repeat while still unchecked (status IS NULL) notifies again
    WDB.save_splash_offer("offer1_new", db_path, on_unchecked=lambda: calls.append("repeat_unchecked"))
    assert calls == ["new", "repeat_unchecked"]
    # once checked (status set), repeat does not notify
    conn = WDB.splash_connection(db_path)
    conn.execute("UPDATE splash_offers SET status = 'active' WHERE offer = 'offer1_new'")
    conn.commit()
    conn.close()
    WDB.save_splash_offer("offer1_new", db_path, on_unchecked=lambda: calls.append("repeat_active"))
    assert calls == ["new", "repeat_unchecked"]


def test_local_offer_hook_calls_on_offer(tmp_path):
    db_path = tmp_path / "offers.db"
    notified = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), SERVICES.SplashManager._offer_handler())
    server.daemon_threads = True
    server.db_path = db_path
    server.on_offer = lambda: notified.append(1)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/offers"
    try:
        body = json.dumps({"offer": "offer1_hook_notify"}).encode()
        request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=3) as response:
            assert response.status == 204
        assert notified == [1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_check_splash_offers_only_new(tmp_path, monkeypatch):
    infos = {
        'already_active': {'coins': [b'a' * 32], 'expires_height': None, 'expires_time': None},
        'brand_new': {'coins': [b'b' * 32], 'expires_height': None, 'expires_time': None},
    }
    monkeypatch.setattr(WDB, 'read_splash_offer', lambda offer: dict(
        infos[offer], offered=[['xch', 'XCH', 1]], requested=[['ab' * 32, 'CAT', 1000]]))
    db = tmp_path / 'offers.db'
    WDB.save_splash_offer('already_active', db)
    conn = WDB.splash_connection(db)
    WDB.read_new_splash_offers(conn)
    node = _node_db(tmp_path / 'node.db', [
        (b'a' * 32, 90, 0, 900), (b'b' * 32, 90, 0, 900), (b'z' * 32, 100, 0, 1_000)])
    assert WDB.check_splash_offers(conn, node) == {'active': 1}
    # mark already_active's coin spent on chain; only_new=True must not re-check it
    node.execute("UPDATE coin_record SET spent_index = 100 WHERE coin_name = ?", (b'a' * 32,))
    node.commit()
    WDB.save_splash_offer('brand_new', db)
    WDB.read_new_splash_offers(conn)
    assert WDB.check_splash_offers(conn, node, only_new=True) == {'active': 1}
    states = {o['offer']: o['status'] for o in WDB.load_splash_offers(db_path=db)}
    assert states == {'already_active': 'active', 'brand_new': 'active'}


def test_splash_offer_job_wakes_immediately_on_new_offers():
    import threading
    import time

    job = SERVICES.SplashOfferJob()
    job.delay = 60
    job.MEMPOOL_EVERY = 60
    rounds = []
    called = threading.Event()
    mempool_calls = []

    def fake_round(only_new=False):
        rounds.append(only_new)
        called.set()

    job.round = fake_round
    job.mempool_round = lambda: mempool_calls.append(1)

    job.start()
    try:
        assert called.wait(timeout=2)  # initial full round
        assert rounds == [False]
        called.clear()

        # new-offer wake triggers round(only_new=True) immediately
        t0 = time.monotonic()
        job.wake_new_offers()
        assert called.wait(timeout=2)
        assert time.monotonic() - t0 < 2
        assert rounds == [False, True]
        assert len(mempool_calls) >= 2

        # concurrent block wake is not masked by new-offer wake
        called.clear()
        job.wake.set()
        job.new_offers.set()
        assert called.wait(timeout=2)
        assert rounds[-1] is False
    finally:
        job.stop()
        job.thread.join(timeout=2)
