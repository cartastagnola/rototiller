"""The fingerprints computed again (SCAN.refingerprint): the rows that get the same fingerprint are
merged, two rows can swap their fingerprints, the stamp says when it is to do again, and it waits
while a scanner would write the old fingerprints back"""
import fcntl
import json
import sqlite3

import src.CONFtiller as CONF
import src.SCANtiller as SCAN
from chia.types.blockchain_format.program import Program as PyProgram

STANDARD = 'e9aaa49f45bad5c889b86ee3341550c155cfdd10c3a6757de618d20612fffd52'  # p2_delegated_puzzle_or_hidden_puzzle


def reveals():
    """Two puzzles of different fingerprints: a standard transaction, and one known whole"""
    std = SCAN.PUZ.catalog_program(STANDARD).curry(PyProgram.to(b'\x01' * 48))
    whole = next(h for h, e in CONF.KNOWN_PUZZLES.items()
                 if h != STANDARD and SCAN.PUZ.catalog_program(h) is not None and e.get('bytecode'))
    return bytes(std), bytes(SCAN.PUZ.catalog_program(whole))


def puzzles_db(tmp_path, rows):
    conn = sqlite3.connect(tmp_path / 'puzzles.db')
    SCAN.create_puzzles_db(conn)
    for pid, fp, seen, reveal, heights in rows:
        conn.execute("INSERT INTO puzzles (id, layered_puzzle_fingerprint, sub_puzzle_hashes, seen_count, first_height, "
                     "last_height, example_puzzle_reveal) VALUES (?,?,?,?,?,?,?)",
                     (pid, fp, '[]', seen, min(heights), max(heights), reveal))
        conn.executemany("INSERT INTO puzzle_spends_blocks (puzzle_id, height, spends) VALUES (?,?,?)",
                         [(pid, h, n) for h, n in heights.items()])
    conn.commit()
    return conn


def test_rows_are_merged_and_can_swap_fingerprints(tmp_path, monkeypatch):
    monkeypatch.setattr(CONF, 'DB_FOLDER', tmp_path)  # the locks
    std, whole = reveals()
    fp_std, fp_whole = (SCAN.classify_puzzle(PyProgram.from_bytes(r))[0] for r in (std, whole))
    conn = puzzles_db(tmp_path, [
        (1, fp_whole, 5, std, {10: 2, 11: 3}),  # each has the other's fingerprint
        (2, fp_std, 7, whole, {12: 7}),
        (3, 'stale', 4, std, {11: 1, 13: 3}),  # an old fingerprint of the standard transaction
    ])
    assert SCAN.refingerprint_reason(conn) == 'never made'
    assert SCAN.refingerprint_blocker(conn) is None
    out = SCAN.refingerprint(conn, write=True, log=lambda text: None)
    assert out == dict(rows=3, changed=3, merged=1)
    rows = {fp: (pid, seen, lo, hi) for pid, fp, seen, lo, hi in conn.execute(
        "SELECT id, layered_puzzle_fingerprint, seen_count, first_height, last_height FROM puzzles")}
    assert rows == {fp_std: (1, 9, 10, 13), fp_whole: (2, 7, 12, 12)}
    assert dict(conn.execute("SELECT height, spends FROM puzzle_spends_blocks WHERE puzzle_id = 1")) == {10: 2, 11: 4, 13: 3}
    assert SCAN.refingerprint_reason(conn) is None  # the stamp of this catalog is saved
    assert SCAN.refingerprint(conn, write=True, log=lambda text: None) == dict(rows=2, changed=0, merged=0)


def test_merged_rows_without_a_height_keep_none(tmp_path, monkeypatch):
    """puzzles seen only in the mempool"""
    monkeypatch.setattr(CONF, 'DB_FOLDER', tmp_path)
    std, whole = reveals()
    conn = puzzles_db(tmp_path, [(1, 'a', 2, std, {5: 1}), (2, 'b', 1, std, {5: 1}),
                                 (3, 'c', 2, whole, {5: 1}), (4, 'd', 1, whole, {7: 1})])
    conn.execute("UPDATE puzzles SET first_height = NULL, last_height = NULL WHERE id < 4")
    conn.commit()
    SCAN.refingerprint(conn, write=True, log=lambda text: None)
    assert conn.execute("SELECT id, seen_count, first_height, last_height, first_seen, last_seen FROM puzzles "
                        "ORDER BY id").fetchall() == [(1, 3, None, None, None, None), (3, 3, 7, 7, None, None)]


def test_it_waits_for_a_live_scanner_with_an_older_catalog(tmp_path, monkeypatch):
    monkeypatch.setattr(CONF, 'DB_FOLDER', tmp_path)
    conn = puzzles_db(tmp_path, [])
    conn.execute("INSERT INTO scan_state (job, info) VALUES (?, ?)", (SCAN.LIVE_SCAN_JOB, json.dumps(dict(stamp='old'))))
    assert SCAN.refingerprint_blocker(conn) is None  # no live scanner runs: nobody writes
    # a live scanner of another process: an flock on its own file description is held the same way
    runtime = tmp_path / 'runtime'
    runtime.mkdir(exist_ok=True)
    other = open(runtime / f'{SCAN.LIVE_SCAN_LOCK}.lock', 'a+')
    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        assert 'older catalog' in SCAN.refingerprint_blocker(conn)
        conn.execute("UPDATE scan_state SET info = ? WHERE job = ?",
                     (json.dumps(dict(stamp=SCAN.fingerprint_stamp())), SCAN.LIVE_SCAN_JOB))
        assert SCAN.refingerprint_blocker(conn) is None  # it fingerprints with the catalog of now
    finally:
        other.close()


def test_the_stamp_follows_the_puzzles_and_inner_arg_not_the_names():
    known = {'a': {'name': 'x', 'inner_arg': 2}, 'b': {'name': 'y'}}
    stamp = SCAN.fingerprint_stamp(known)
    assert SCAN.fingerprint_stamp({'a': {'name': 'renamed', 'inner_arg': 2}, 'b': {}}) == stamp
    assert SCAN.fingerprint_stamp({'a': {'inner_arg': 3}, 'b': {}}) != stamp
    assert SCAN.fingerprint_stamp({'a': {'inner_arg': 2}, 'b': {}, 'c': {}}) != stamp
    assert SCAN.LOADED_FINGERPRINT_STAMP == SCAN.fingerprint_stamp()  # the catalog on disk is the one loaded
