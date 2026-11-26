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
