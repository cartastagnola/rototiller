import src.PRICEtiller as PRICE
from src.ELEMENTStiller import filter_prompt_dropdown_options
from src.SCREENStiller import trading_pair_options


def test_load_pairs_returns_distinct_canonical_pairs(tmp_path):
    db_path = tmp_path / "prices.db"
    conn = PRICE.connect(db_path)
    conn.executemany(
        "INSERT INTO trades (base, quote) VALUES (?, ?)",
        [
            ("xch", "b" * 64),
            ("a" * 64, "c" * 64),
            ("c" * 64, "a" * 64),
            ("d" * 64, "xch"),
            ("xch", "b" * 64),
        ],
    )
    conn.commit()
    conn.close()

    assert PRICE.load_pairs(db_path) == [
        ("a" * 64, "c" * 64),
        ("b" * 64, "xch"),
        ("d" * 64, "xch"),
    ]


def test_prompt_dropdown_search_is_case_insensitive_and_matches_every_word():
    options = [
        ("Bread Coin XCH", ["BREAD", "XCH"], ("bread", "xch")),
        ("Bread Coin Apple CAT", ["BREAD", "APPLE"], ("bread", "apple")),
        ("Apple Coin XCH", ["APPLE", "XCH"], ("apple", "xch")),
    ]

    assert [o[2] for o in filter_prompt_dropdown_options(options, "bReAd xCh")] == [("bread", "xch")]
    assert [o[2] for o in filter_prompt_dropdown_options(options, "bread coin")] == [
        ("bread", "xch"), ("bread", "apple")]


def test_trading_pair_search_includes_known_names_and_source_aliases():
    asset = "a" * 64
    options = trading_pair_options(
        [(asset, "xch")],
        {asset: {"ticker": "BRD", "name": "Bread Coin",
                 "sources": {"dexie": ("LOAF", "Old Bread")}}},
    )

    assert options[0][1] == ["BRD / XCH", "Bread Coin", "", "", "aaaaaaaa"]
    assert [o[2] for o in filter_prompt_dropdown_options(options, "old xch")] == [(asset, "xch")]


def test_load_pair_stats_counts_both_orientations(tmp_path):
    db_path = tmp_path / "prices.db"
    conn = PRICE.connect(db_path)
    conn.executemany(
        "INSERT INTO trades (base, quote, timestamp) VALUES (?, ?, ?)",
        [("a" * 64, "c" * 64, 10), ("c" * 64, "a" * 64, 30), ("xch", "b" * 64, 20)],
    )
    conn.commit()
    conn.close()

    assert PRICE.load_pair_stats(db_path) == {("a" * 64, "c" * 64): (2, 30), ("b" * 64, "xch"): (1, 20)}


def test_trading_options_most_traded_first_and_no_repeated_id():
    a, b = "a" * 64, "b" * 64
    options = trading_pair_options([(a, "xch"), (b, "xch")], {a: {"ticker": "AAA", "name": "AAA"}},
                                   {(a, "xch"): (3, None), (b, "xch"): (50, None)})

    assert [o[2] for o in options] == [(b, "xch"), (a, "xch")]
    # b has no name: its id is the pair, not repeated in the ids column
    assert options[0][1] == ["bbbbbbbb / XCH", "", "50 trades", "", ""]
    assert options[1][1] == ["AAA / XCH", "", "3 trades", "", "aaaaaaaa"]


def test_dropdown_columns_align_and_drop_from_the_right():
    from src.ELEMENTStiller import dropdown_labels
    options = [("", ["A / XCH", "Apple", "3 trades"], 1), ("", ["LONGER / XCH", "", "50 trades"], 2)]
    assert dropdown_labels(options, options, 80) == ["A / XCH        Apple   3 trades",
                                                    "LONGER / XCH           50 trades"]
    # too narrow: the widest column shrinks first (to 12), then the last column goes
    assert dropdown_labels(options, options, 30) == ["A / XCH        Apple", "LONGER / XCH"]
    long = [("", ["A / XCH", "a very long name of a cat", "3 trades"], 1)]
    assert dropdown_labels(long, long, 34) == ["A / XCH   a very long…    3 trades"]


def test_cat_prices_the_last_trade_worth_enough(tmp_path):
    import src.PRICEtiller as PRICE
    db, xch = tmp_path / 'prices.db', PRICE.XCH
    a, b, c, now = 'aa' * 32, 'bb' * 32, 'cc' * 32, 1_000_000
    enough = int(PRICE.MIN_PRICE_XCH * PRICE.XCH_MOJOS)
    conn = PRICE.connect(db)
    conn.executemany("INSERT INTO trades VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [
        (1, now - 200_000, 'old', None, a, xch, 1000, enough, 'buy'),
        (2, now - 50, 'first', None, a, xch, 1000, 2 * enough, 'buy'),
        (2, now - 50, 'second', None, a, xch, 1000, 3 * enough, 'buy'),  # the same second: the last written
        (3, now - 10, 'dust', None, a, xch, 1000, enough - 1, 'buy'),  # too small for a price, in the volume
        (4, now - 10, 'pair', None, b, a, 1000, 1000, 'buy'),
        (5, now - 10, 'dust', None, c, xch, 1000, 1, 'buy')])
    conn.commit()
    conn.close()
    prices = PRICE.cat_prices(now, db)
    assert (prices[a]['venue'], prices[a]['timestamp'], prices[a]['trades']) == ('second', now - 50, 3)
    assert prices[b]['price'] is None and prices[b]['partners'] == {a: 1} and prices[a]['cat_trades'] == 1
    assert prices[c]['price'] is None and prices[c]['trades'] == 1


def test_cat_pairs_both_orientations_dust_and_order(tmp_path):
    db, xch = tmp_path / 'prices.db', PRICE.XCH
    a, b, c, now = 'aa' * 32, 'bb' * 32, 'cc' * 32, 1_000_000
    enough = int(PRICE.MIN_PRICE_XCH * PRICE.XCH_MOJOS)
    conn = PRICE.connect(db)
    conn.executemany("INSERT INTO trades VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [
        (1, now - 200_000, 'offer', None, a, xch, 1000, enough, None),
        (2, now - 50, 'tibet', None, a, xch, 1000, 2 * enough, 'buy'),
        (3, now - 10, 'offer', None, a, xch, 1000, enough - 1, None),  # dust: counted, no price
        (4, now - 30, 'offer', None, a, b, 2000, 1000, None),  # a is the base
        (5, now - 20, 'forge', None, b, a, 1000, 4000, None),  # a is the quote
        (6, now - 5, 'offer', None, c, xch, 1000, enough, None)])  # not a's pair
    conn.commit()
    conn.close()
    pairs = PRICE.cat_pairs(a, now, db)
    assert [p['quote'] for p in pairs] == [xch, b]  # the most trades first
    x, y = pairs
    assert (x['trades'], x['trades_24h'], x['last_timestamp'], x['venues']) == (3, 2, now - 10, ['offer', 'tibet'])
    assert x['venue'] == 'tibet' and x['price'] == 2 * enough / PRICE.XCH_MOJOS / 1.0  # the dust trade is no price
    assert (y['trades'], y['venues'], y['last_timestamp']) == (2, ['forge', 'offer'], now - 20)
    assert y['venue'] == 'forge' and y['price'] == 0.25  # 1 b is 4 a: a is worth 0.25 b, the last trade
    assert y["volume_24h"] == 2.0  # b: 1000 + 1000 mojos, 1 unit = 1000 mojos
    assert y["volume_30d"] == y["volume_1y"] == 2.0 and x["volume_1y"] >= x["volume_30d"] >= x["volume_24h"] > 0
