"""The puzzle cache (SCAN.fill_puzzle_cache): once filled, the service has no reason to fill it again"""
import sqlite3
from types import SimpleNamespace

import src.CONFtiller as CONF
import src.SCANtiller as SCAN


def test_a_mod_in_the_catalog_since_the_tree_index_is_not_missing_forever(tmp_path, monkeypatch):
    db = tmp_path / 'puzzles.db'
    conn = sqlite3.connect(db)
    SCAN.create_puzzles_db(conn)
    known, unknown = next(iter(CONF.KNOWN_PUZZLES)), 'ab' * 32
    conn.executemany("INSERT INTO unknown_mods VALUES (?, ?, 1)", [(known, b'\x01'), (unknown, b'\x01')])
    conn.commit()
    conn.close()
    monkeypatch.setattr(CONF, 'DB_FOLDER', tmp_path)
    monkeypatch.setattr(CONF, 'DB_PUZZLE_CACHE', tmp_path / 'cache.db')
    monkeypatch.setattr(SCAN, 'CATALOG', SimpleNamespace(load=lambda: None, snapshot=lambda: ([], 1)))
    for name in ('unknown_mods', 'compute_mod_views', 'unknown_mods_in_catalog', 'long_codes'):
        monkeypatch.setattr(getattr(SCAN, name), '__defaults__', (db,))
    monkeypatch.setattr(SCAN.mod_views_stamp, '__defaults__', (db, None))

    assert SCAN.puzzle_cache_reason([], db) == '2 unknown mods not in it'
    SCAN.fill_puzzle_cache(log=lambda text: None)
    assert SCAN.puzzle_cache_reason([], db) is None
    # a process with an older catalog, where the mod is unknown, does not take the empty view for a view
    views = SCAN.unknown_mod_views([dict(mod_hash=known, matches=[], subtrees=0)], db)
    assert 'recognizer' in views[known]


def test_a_long_code_is_disassembled_once(tmp_path, monkeypatch):
    import src.PUZZLEtiller as PUZ
    from chia.types.blockchain_format.program import Program
    monkeypatch.setattr(CONF, 'DB_FOLDER', tmp_path)
    monkeypatch.setattr(CONF, 'DB_PUZZLE_CACHE', tmp_path / 'cache.db')
    code = bytes(Program.to([b'some bytes %d' % n for n in range(1000)]))
    assert len(code) >= PUZ.DISASSEMBLE_APART and PUZ.saved_disassembly(code) is None
    PUZ.disassemble_puzzle.cache_clear()
    text = PUZ.disassemble_puzzle(code)
    assert text == PUZ.rs_disassemble(code) == PUZ.saved_disassembly(code)
    PUZ.disassemble_puzzle.cache_clear()
    monkeypatch.setattr(PUZ.subprocess, 'run', None)  # the second time: from the cache
    assert PUZ.disassemble_puzzle(code) == text
    PUZ.disassemble_puzzle.cache_clear()


def test_spend_series_exact_cache_tail_and_incremental(tmp_path, monkeypatch):
    import src.SCREENStiller as SCREENS
    db = tmp_path / 'puzzles.db'
    conn = sqlite3.connect(db)
    SCAN.create_puzzles_db(conn)
    fp = 'ab' * 32
    base_ts = 1_700_000_000
    h0 = (base_ts // 3600) * 3600
    margin = SCAN.SPEND_SERIES_REORG_MARGIN
    conn.execute(
        "INSERT INTO puzzles (id, layered_puzzle_fingerprint, sub_puzzle_hashes, source, first_seen, last_seen, "
        "seen_count, first_height, last_height) VALUES (1, ?, '[]', 'chain', ?, ?, 15000, 10, ?)",
        (fp, h0, h0 + 7200 + 60, 100 + margin))
    conn.executemany("INSERT INTO block_times VALUES (?, ?)", [
        (10, h0 + 10), (11, h0 + 100), (50, h0 + 3600 + 10), (100 + margin, h0 + 7200 + 60),
    ])
    conn.executemany("INSERT INTO puzzle_spends_blocks VALUES (?, ?, ?)", [
        (1, 10, 4000), (1, 11, 3000), (1, 50, 5000), (1, 100 + margin, 3000),
    ])
    conn.commit()
    conn.close()

    monkeypatch.setattr(CONF, 'DB_FOLDER', tmp_path)
    monkeypatch.setattr(CONF, 'DB_PUZZLE_CACHE', tmp_path / 'cache.db')
    monkeypatch.setattr(CONF, 'DB_PUZZLES', db)
    entry = SimpleNamespace(layered_puzzle_fingerprint=fp, seen_count=15000, last_height=100 + margin,
                            example_puzzle_reveal=b'')
    monkeypatch.setattr(SCAN, 'CATALOG', SimpleNamespace(
        load=lambda: None, snapshot=lambda: ([entry], 1), connection=lambda: sqlite3.connect(db)))

    assert SCAN.spend_series_todo([entry]) == [entry]
    SCAN.fill_spend_series([entry], db=db, log=lambda text: None)
    assert SCAN.spend_series_todo([entry]) == []
    times, sums, up_to = SCAN.cached_spend_series(fp)
    assert up_to == 100 and list(times) == [h0 + 10, h0 + 100, h0 + 3600 + 10] and list(sums) == [0, 4000, 7000, 12000]

    # cached + live tail matches uncached full query bit-for-bit
    cached_s = SCREENS.puzzle_spends_series(fp, h0)
    monkeypatch.setattr(SCAN, 'cached_spend_series', lambda _: None)
    uncached_s = SCREENS.puzzle_spends_series(fp, h0)
    assert cached_s.times == uncached_s.times and cached_s.sums == uncached_s.sums and len(cached_s) == 15000
    monkeypatch.undo()
    monkeypatch.setattr(CONF, 'DB_FOLDER', tmp_path)
    monkeypatch.setattr(CONF, 'DB_PUZZLE_CACHE', tmp_path / 'cache.db')
    monkeypatch.setattr(CONF, 'DB_PUZZLES', db)
    monkeypatch.setattr(SCAN, 'CATALOG', SimpleNamespace(
        load=lambda: None, snapshot=lambda: ([entry], 1), connection=lambda: sqlite3.connect(db)))

    # advance past SPEND_SERIES_REFRESH_BLOCKS: incremental refresh appends block 100+margin with exact arrays
    new_h = 100 + margin + SCAN.SPEND_SERIES_REFRESH_BLOCKS
    conn = sqlite3.connect(db)
    conn.execute("UPDATE puzzles SET seen_count = 16000, last_height = ? WHERE id = 1", (new_h,))
    conn.execute("INSERT INTO block_times VALUES (?, ?)", (new_h, h0 + 10800 + 60))
    conn.execute("INSERT INTO puzzle_spends_blocks VALUES (?, ?, ?)", (1, new_h, 1000))
    conn.commit()
    conn.close()
    entry2 = SimpleNamespace(layered_puzzle_fingerprint=fp, seen_count=16000, last_height=new_h,
                             example_puzzle_reveal=b'')
    assert SCAN.spend_series_todo([entry2]) == [entry2]
    SCAN.fill_spend_series([entry2], db=db, log=lambda text: None)
    times2, sums2, up_to2 = SCAN.cached_spend_series(fp)
    assert up_to2 == new_h - margin
    assert list(times2) == [h0 + 10, h0 + 100, h0 + 3600 + 10, h0 + 7200 + 60]
    assert list(sums2) == [0, 4000, 7000, 12000, 15000]
    assert len(SCREENS.puzzle_spends_series(fp, h0)) == 16000
