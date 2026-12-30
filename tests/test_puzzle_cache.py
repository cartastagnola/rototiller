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
    for name in ('unknown_mods', 'compute_mod_views', 'unknown_mods_in_catalog'):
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
