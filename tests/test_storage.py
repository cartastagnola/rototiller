"""The storage menu's code: the spend bundle deletes (a watched bundle is never deleted), the
remove from watch later, the space of a DB, the compacting and the daily maintenance"""
import os
from pathlib import Path
import sqlite3
import time

import pytest

import src.CONFtiller as CONF
import src.WDBtiller as WDB
import src.UTILStiller as UTILS

DAY = 86400


def _bundle(conn, n, status, age_days, keep=0, trimmed=0, spends=2):
    """A bundle row with its spends and created coins, first seen age_days ago"""
    cur = conn.execute(
        "INSERT INTO spend_bundles (spend_bundle_hash, first_seen, status, aggregated_signature, trimmed, keep) "
        "VALUES (?, ?, ?, ?, ?, ?);",
        (n.to_bytes(32, 'big'), time.time() - age_days * DAY, status, b'\0' * 96, trimmed, keep))
    bundle_id = cur.lastrowid
    for i in range(spends):
        conn.execute(
            "INSERT INTO coin_spends (spend_bundle_id, spend_index, coin_id, parent_id, puzzle_hash, amount, solution) "
            "VALUES (?, ?, ?, ?, ?, ?, ?);",
            (bundle_id, i, (n * 100 + i).to_bytes(32, 'big'), b'\1' * 32, b'\2' * 32, b'\0' * 8, b'\x80' * 500))
        conn.execute("INSERT INTO created_coins (spend_bundle_id, coin_id, puzzle_hash, amount) VALUES (?, ?, ?, ?);",
                     (bundle_id, (n * 100 + 50 + i).to_bytes(32, 'big'), b'\3' * 32, b'\0' * 8))
    return bundle_id


@pytest.fixture
def sb_db(tmp_path):
    path = tmp_path / 'sb.db'
    conn = sqlite3.connect(path)
    WDB.create_spend_bundle_db(conn)
    ids = {
        'old_expired': _bundle(conn, 1, 'expired', 40),
        'old_replaced': _bundle(conn, 2, 'replaced', 31),
        'new_conflict': _bundle(conn, 3, 'conflict', 5),
        'old_confirmed': _bundle(conn, 4, 'confirmed', 40, trimmed=1),
        'new_confirmed': _bundle(conn, 5, 'confirmed', 1),
        'pending': _bundle(conn, 6, 'pending', 0),
        'old_watched': _bundle(conn, 7, 'expired', 60),
    }
    WDB.add_spend_bundle_to_group(conn, ids['old_watched'], 'watch later')
    conn.execute("UPDATE spend_bundles SET replaced_by = ? WHERE id = ?;", (ids['old_replaced'], ids['old_expired']))
    conn.commit()
    yield path, conn, ids
    conn.close()


def _left(conn):
    return {r[0] for r in conn.execute("SELECT id FROM spend_bundles;")}


def test_the_stats_count_each_delete_and_the_watched(sb_db):
    _, conn, _ = sb_db
    stats = WDB.sb_storage_stats(conn)
    assert stats['full'] == 6 and stats['trimmed'] == 1 and stats['watched'] == 1
    assert stats['by_status'] == {'expired': 2, 'replaced': 1, 'conflict': 1, 'confirmed': 2, 'pending': 1}
    assert stats['deletes']['never_confirmed_old'] == {'bundles': 2, 'spends': 4}
    assert stats['deletes']['old'] == {'bundles': 3, 'spends': 6}
    assert stats['deletes']['except_watchlist'] == {'bundles': 6, 'spends': 12}
    assert stats['deletes']['all'] == {'bundles': 7, 'spends': 14}


@pytest.mark.parametrize(('kind', 'kept'), [
    ('never_confirmed_old', {'new_conflict', 'old_confirmed', 'new_confirmed', 'pending', 'old_watched'}),
    ('old', {'new_conflict', 'new_confirmed', 'pending', 'old_watched'}),
    ('except_watchlist', {'old_watched'}),
])
def test_a_delete_takes_its_bundles_and_never_a_watched_one(sb_db, kind, kept, monkeypatch):
    _, conn, ids = sb_db
    monkeypatch.setattr(WDB, 'SB_DELETE_CHUNK', 1)  # one bundle per transaction: the loop goes on
    n = WDB.delete_spend_bundles(conn, kind)
    assert _left(conn) == {ids[k] for k in kept}
    assert n == len(ids) - len(kept)
    # their spends and created coins go with them
    left = ','.join(str(i) for i in _left(conn))
    for table in ('coin_spends', 'created_coins'):
        assert conn.execute(f"SELECT COUNT(*) FROM {table} WHERE spend_bundle_id NOT IN ({left});").fetchone()[0] == 0
    # nothing points to a deleted bundle
    assert conn.execute("SELECT COUNT(*) FROM spend_bundles WHERE replaced_by IS NOT NULL "
                        f"AND replaced_by NOT IN ({left});").fetchone()[0] == 0


def test_sb_delete_all_removes_watched_too(sb_db):
    _, conn, ids = sb_db
    n = WDB.delete_spend_bundles(conn, 'all')
    assert n == len(ids) and _left(conn) == set()
    for table in ('coin_spends', 'created_coins'):
        assert conn.execute(f"SELECT COUNT(*) FROM {table};").fetchone()[0] == 0


def test_an_unknown_delete_is_refused(sb_db):
    _, conn, _ = sb_db
    with pytest.raises(ValueError):
        WDB.delete_spend_bundles(conn, 'some')


def test_remove_from_watch_later_lets_the_bundle_be_deleted(sb_db):
    _, conn, ids = sb_db
    watched = (7).to_bytes(32, 'big')
    assert not WDB.remove_spend_bundle_from_group(conn, (1).to_bytes(32, 'big'))  # not watched
    assert WDB.remove_spend_bundle_from_group(conn, watched)
    assert conn.execute("SELECT keep FROM spend_bundles WHERE id = ?;", (ids['old_watched'],)).fetchone()[0] == 0
    assert not WDB.remove_spend_bundle_from_group(conn, watched)  # once
    WDB.delete_spend_bundles(conn, 'never_confirmed_old')
    assert ids['old_watched'] not in _left(conn)


def test_a_bundle_in_two_groups_stays_kept_until_the_last(sb_db):
    _, conn, ids = sb_db
    WDB.add_spend_bundle_to_group(conn, ids['old_watched'], 'examples')
    assert WDB.remove_spend_bundle_from_group(conn, (7).to_bytes(32, 'big'), 'watch later')
    assert conn.execute("SELECT keep FROM spend_bundles WHERE id = ?;", (ids['old_watched'],)).fetchone()[0] == 1


def test_space_waste_and_compacting(tmp_path, monkeypatch):
    monkeypatch.setattr(CONF, 'MAINTENANCE_FILE', tmp_path / 'maintenance.json')
    path = tmp_path / 'big.db'
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (v BLOB);")
    conn.executemany("INSERT INTO t VALUES (?);", [(b'x' * 1000,)] * 3000)
    conn.commit()
    conn.execute("DELETE FROM t WHERE rowid % 4 != 0;")  # holes, and free pages
    conn.commit()
    conn.close()
    space = WDB.db_space(path)
    assert space['waste_share'] > 0.5 and space['waste'] > space['file_size'] / 2
    assert WDB.db_space(path, deep=False)['waste'] <= space['waste']
    monkeypatch.setattr(CONF, 'COMPACT_MIN_BYTES', 1_000)
    assert WDB.needs_compacting(space)
    before, after = WDB.compact_db(path)
    assert after < before / 2
    assert not WDB.needs_compacting(WDB.db_space(path))
    assert WDB.load_maintenance()['dbs'][str(path)]['after'] == after


def test_daily_maintenance_deletes_by_age_only_when_turned_on(sb_db, tmp_path, monkeypatch):
    path, conn, ids = sb_db
    monkeypatch.setattr(CONF, 'MAINTENANCE_FILE', tmp_path / 'maintenance.json')
    monkeypatch.setattr(CONF, 'DB_SB', str(path))
    settings = {}
    monkeypatch.setattr(CONF, 'load_setting', lambda name, default=None: settings.get(name, default))
    lines = WDB.daily_maintenance(folder=path.parent, report=lambda t: None)
    assert lines == [] and len(_left(conn)) == 7  # off by default: nothing deleted
    assert WDB.load_maintenance()['last_result'] == 'nothing to do'

    settings[CONF.SB_DELETE_OLD] = True  # the old switch: the never confirmed after a month
    lines = WDB.daily_maintenance(folder=path.parent, report=lambda t: None)
    assert lines == ["spend bundles: 2 deleted (delete the never confirmed after 1 month)"]
    assert ids['old_watched'] in _left(conn) and ids['old_expired'] not in _left(conn)

    settings[CONF.SB_KEEP] = 'everything'  # the policy wins over the old switch
    assert WDB.sb_keep() == 'everything'
    settings.update({CONF.SB_KEEP: 'old', CONF.SB_KEEP_AFTER: 365})
    lines = WDB.daily_maintenance(folder=path.parent, report=lambda t: None)
    assert lines == ["spend bundles: 0 deleted (delete every bundle after 1 year)"]
    settings[CONF.SB_KEEP_AFTER] = 12  # not a time of the list: the default, a month
    assert WDB.sb_keep_days() == CONF.SB_KEEP_DAYS


def test_daily_maintenance_of_a_folder_leaves_the_real_spend_bundles(sb_db, tmp_path, monkeypatch):
    path, conn, _ = sb_db
    monkeypatch.setattr(CONF, 'MAINTENANCE_FILE', tmp_path / 'maintenance.json')
    monkeypatch.setattr(CONF, 'DB_SB', str(path))
    monkeypatch.setattr(CONF, 'load_setting', lambda name, default=None: {CONF.SB_KEEP: 'old'}.get(name, default))
    before = _left(conn)
    assert WDB.daily_maintenance(folder=tmp_path / 'copy', report=lambda t: None) == []
    assert _left(conn) == before


def test_daily_maintenance_compacts_only_the_wasteful_dbs_and_never_the_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(CONF, 'MAINTENANCE_FILE', tmp_path / 'maintenance.json')
    monkeypatch.setattr(CONF, 'load_setting', lambda name, default=None: default)
    monkeypatch.setattr(CONF, 'COMPACT_MIN_BYTES', 100_000)
    folder = tmp_path / 'db'
    folder.mkdir()
    for name, keep_rows in (('holes.db', 4), ('full.db', 1), (CONF.DB_CACHED_BLOCKCHAIN.name, 4)):
        conn = sqlite3.connect(folder / name)
        conn.execute("CREATE TABLE t (v BLOB);")
        conn.executemany("INSERT INTO t VALUES (?);", [(b'x' * 1000,)] * 2000)
        conn.commit()
        conn.execute(f"DELETE FROM t WHERE rowid % {keep_rows} != 0;")
        conn.commit()
        conn.close()
    assert [p.name for p in WDB.maintained_dbs(folder)] == ['full.db', 'holes.db']
    lines = WDB.daily_maintenance(folder=folder, report=lambda t: None)
    assert len(lines) == 1 and lines[0].startswith('holes.db: compacted')


def test_storage_rows_have_the_dbs_and_the_folders(tmp_path, monkeypatch):
    monkeypatch.setattr(CONF, 'MAINTENANCE_FILE', tmp_path / 'maintenance.json')
    folder = tmp_path / 'db'
    folder.mkdir()
    sqlite3.connect(folder / 'a.db').execute("CREATE TABLE t (v);").connection.close()
    logs = tmp_path / 'logs'
    logs.mkdir()
    (logs / 'x.log').write_bytes(b'.' * 1234)
    monkeypatch.setattr(WDB, 'STORAGE_FOLDERS', (('logs', 'logs', logs), ('catalog', 'gone', tmp_path / 'no')))
    rows = WDB.storage_rows(folder)
    assert [(r['group'], r['name']) for r in rows] == [('db', 'a.db'), ('logs', 'logs'), ('catalog', 'gone')]
    assert rows[0]['is_db'] and 'waste' in rows[0] and rows[0]['compacted_at'] is None
    assert rows[1]['size'] == 1234 and rows[2]['size'] == 0


def test_trim_log_keeps_the_last_lines_in_place(tmp_path):
    log = tmp_path / 'splash.log'
    log.write_bytes(b''.join(b'line %06d\n' % i for i in range(1000)))
    assert UTILS.trim_log(log, 20_000, 1_000) == 0  # under the limit: untouched
    removed = UTILS.trim_log(log, 5_000, 1_000)
    text = log.read_bytes()
    assert removed == 12_000 - len(text) and len(text) <= 1_000
    assert text.startswith(b'line ') and text.endswith(b'line 000999\n')


def test_daily_maintenance_trims_the_splash_log_of_its_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(CONF, 'MAINTENANCE_FILE', tmp_path / 'maintenance.json')
    monkeypatch.setattr(CONF, 'load_setting', lambda name, default=None: default)
    monkeypatch.setattr(CONF, 'SPLASH_LOG_MAX', 5_000)
    monkeypatch.setattr(CONF, 'SPLASH_LOG_KEEP', 1_000)
    log = tmp_path / 'db' / 'splash' / 'splash.log'
    log.parent.mkdir(parents=True)
    log.write_bytes(b'x' * 99 + b'\n' * 1 + b''.join(b'line %06d\n' % i for i in range(1000)))
    lines = WDB.daily_maintenance(folder=tmp_path / 'db', report=lambda t: None)
    assert len(lines) == 1 and lines[0].startswith('Splash log: trimmed')
    assert log.stat().st_size <= 1_000


def test_the_sizes_first_then_what_is_reclaimable_once(tmp_path, monkeypatch):
    monkeypatch.setattr(CONF, 'MAINTENANCE_FILE', tmp_path / 'maintenance.json')
    monkeypatch.setattr(WDB, 'STORAGE_FOLDERS', ())
    path = tmp_path / 'a.db'
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    conn.execute("CREATE INDEX i ON t (v)")
    conn.executemany("INSERT INTO t (v) VALUES (?)", [('x' * (n % 700),) for n in range(3000)])
    conn.execute("DELETE FROM t WHERE id % 3 = 0")
    conn.commit()
    whole = conn.execute("SELECT SUM(unused) FROM dbstat WHERE aggregate = 1").fetchone()[0]
    assert WDB.unused_bytes(path) == whole > 0  # by table and index, the same as in one read

    shown, measured = [], []
    real = WDB.db_space
    monkeypatch.setattr(WDB, 'db_space', lambda p, deep=True: (measured.append(1) if deep else None) or real(p, deep))
    rows = WDB.storage_rows(tmp_path, show=lambda r: shown.append(r))
    assert shown[0][0]['measuring'] and shown[0][0]['size'] == rows[0]['size'] and 'waste' not in shown[0][0]
    assert rows[0]['waste'] == real(path)['waste'] and 'measuring' not in rows[0]
    WDB.storage_rows(tmp_path)
    assert len(measured) == 1  # not again
    WDB.storage_rows(tmp_path, fresh=True)
    assert len(measured) == 2  # r on the screen
    conn.close()


def test_db_folder_layout_and_owner_lock_default(tmp_path, monkeypatch):
    import src.UTILStiller as UTILS
    assert CONF.SETTINGS_FILE == CONF.DB_FOLDER / 'user' / 'settings.json'
    assert CONF.USER_ADDX_WATCHLIST == CONF.DB_FOLDER / 'user' / 'address_watchlist.csv'
    assert CONF.USER_COIN_WATCHLIST == CONF.DB_FOLDER / 'user' / 'coin_watchlist.csv'
    assert CONF.USER_CAT_WATCHLIST == CONF.DB_FOLDER / 'user' / 'cat_watchlist.csv'
    assert CONF.SERVICES_STATUS == CONF.DB_FOLDER / 'runtime' / 'services_status.json'
    assert CONF.SCOUT_STATUS == CONF.DB_FOLDER / 'runtime' / 'scout_status.json'
    assert CONF.CATALOG_STATUS == CONF.DB_FOLDER / 'runtime' / 'catalog_status.json'
    assert CONF.MAINTENANCE_FILE == CONF.DB_FOLDER / 'runtime' / 'maintenance.json'
    assert CONF.RELOAD_FILE == CONF.DB_FOLDER / 'runtime' / 'dev_reload.json'
    assert CONF.DB_WDB == CONF.DB_FOLDER / 'DBiller_wallets.db'
    monkeypatch.setattr(CONF, 'DB_FOLDER', tmp_path)
    assert UTILS.OwnerLock('job').path == tmp_path / 'runtime' / 'job.lock'


def test_size_snapshots_and_7d_growth(tmp_path, monkeypatch):
    monkeypatch.setattr(CONF, 'MAINTENANCE_FILE', tmp_path / 'maintenance.json')
    now = 1_800_000_000
    p = str(tmp_path / 'x.db')
    WDB.record_size_snapshots({p: 1_000}, now=now - 7 * 86400)
    # within 12 h of last snapshot: not appended again
    WDB.record_size_snapshots({p: 1_100}, now=now - 7 * 86400 + 3600)
    hist = WDB.load_maintenance()['size_history'][p]
    assert len(hist) == 1
    # 7 days later: exact measured delta, not estimated
    delta, est = WDB.estimate_7d_growth(p, 1_700, True, 'db', hist, now=now)
    assert (delta, est) == (700, False)
    # 2 days later: extrapolated and marked estimated
    delta2, est2 = WDB.estimate_7d_growth(p, 1_200, True, 'db', hist, now=now - 5 * 86400)
    assert (delta2, est2) == (700, True)
    # old snapshot (> 35 days) is pruned
    WDB.record_size_snapshots({p: 2_000}, now=now + 40 * 86400)
    hist_after = WDB.load_maintenance()['size_history'][p]
    assert len(hist_after) == 1 and hist_after[0][1] == 2_000


def test_estimate_7d_growth_fallbacks(tmp_path):
    now = 1_800_000_000
    assert WDB.estimate_7d_growth(tmp_path / 'empty', 0, False, 'logs', [], now=now) == (0, True)
    folder = tmp_path / 'logs'
    folder.mkdir()
    recent = folder / 'a.log'
    recent.write_bytes(b'a' * 500)
    os.utime(recent, (now - 3600, now - 3600))
    old = folder / 'b.log'
    old.write_bytes(b'b' * 900)
    os.utime(old, (now - 10 * 86400, now - 10 * 86400))
    assert WDB.estimate_7d_growth(folder, 1400, False, 'logs', [], now=now) == (500, True)


def test_format_growth():
    assert WDB.format_growth(None, True) == '-'
    assert WDB.format_growth(0, False) == '0 B'
    assert WDB.format_growth(0, True) == '0 B'
    assert WDB.format_growth(2_000, False) == '+2 KB'
    assert WDB.format_growth(2_000, True) == '+2 KB'
    assert WDB.format_growth(-2_000, False) == '-2 KB'


def test_storage_name_sort_key_groups_like_folders():
    rows = [
        {'group': 'chia', 'name': 'blockchain DB', 'path': '/home/u/.chia/mainnet/db/blockchain_v2_mainnet.sqlite', 'is_db': False},
        {'group': 'catalog', 'name': 'git clones', 'path': 'db/puzzles/repo_sources', 'is_db': False},
        {'group': 'logs', 'name': 'logs', 'path': 'logs', 'is_db': False},
        {'group': 'db', 'name': 'user files', 'path': 'db/user', 'is_db': False},
        {'group': 'db', 'name': 'DBiller_tails.db', 'path': 'db/DBiller_tails.db', 'is_db': True},
        {'group': 'db', 'name': 'DBiller_cat_names.db', 'path': 'db/DBiller_cat_names.db', 'is_db': True},
        {'group': 'catalog', 'name': 'catalog files', 'path': 'resources/puzzles/catalog', 'is_db': False},
        {'group': 'db', 'name': 'chia log archive', 'path': 'db/chia_log', 'is_db': False},
    ]
    ordered = [r['name'] for r in sorted(rows, key=WDB.storage_name_sort_key)]
    assert ordered == [
        'DBiller_cat_names.db',
        'DBiller_tails.db',
        'chia log archive',
        'git clones',
        'user files',
        'logs',
        'catalog files',
        'blockchain DB',
    ]


def test_chia_storage_rows_and_free_space_thresholds(tmp_path, monkeypatch):
    monkeypatch.setattr(CONF, 'MAINTENANCE_FILE', tmp_path / 'maintenance.json')
    folder = tmp_path / 'db'
    folder.mkdir()
    bc = tmp_path / 'chia' / 'db' / 'blockchain_v2_mainnet.sqlite'
    bc.parent.mkdir(parents=True)
    bc.write_bytes(b'x' * 1000)
    Path(f'{bc}-wal').write_bytes(b'w' * 250)
    Path(f'{bc}-shm').write_bytes(b's' * 50)
    monkeypatch.setattr(CONF, 'blockchain_db_path', str(bc))
    monkeypatch.setattr(WDB, 'STORAGE_FOLDERS', ())
    monkeypatch.setattr(WDB, 'chia_storage_entries', lambda: [('chia', 'blockchain DB', bc)])
    rows = WDB.storage_rows(folder, include_chia=True)
    assert len(rows) == 1
    assert rows[0]['group'] == 'chia' and rows[0]['name'] == 'blockchain DB'
    assert rows[0]['is_db'] is False and rows[0]['size'] == 1300
    assert WDB.disk_free_bytes(tmp_path) > 0
    assert WDB.FREE_SPACE_RED == 10_000_000_000
    assert WDB.FREE_SPACE_YELLOW == 50_000_000_000


def test_storage_group_step_scales_per_group():
    import src.SCREENStiller as SCREENS
    assert SCREENS.storage_group_step(None, 100) is None
    assert SCREENS.storage_group_step(0, 100) is None
    assert SCREENS.storage_group_step(-100, 100) is None
    assert SCREENS.storage_group_step(50, 0) is None
    assert SCREENS.storage_group_step(100, 100) == SCREENS.STORAGE_TAG_STEPS - 1
    assert SCREENS.storage_group_step(1, 10_000) == 0
    mid = SCREENS.storage_group_step(25, 100)
    assert 0 < mid < SCREENS.STORAGE_TAG_STEPS - 1
    assert SCREENS.storage_group_step(10, 100) <= mid <= SCREENS.storage_group_step(75, 100)


def test_cache_keep_policies_and_last_opened(tmp_path):
    path = tmp_path / 'cache.db'
    conn = WDB.get_connection(path)
    WDB.create_cache_blockchain_db(conn)
    now = 1_800_000_000
    ph_wl, ph_old, ph_new = b'\x01' * 32, b'\x02' * 32, b'\x03' * 32
    WDB.insert_cache_address_info(conn, ph_wl, 10, 100, 1, 1, 0, 0, last_opened=now - 90 * DAY)
    WDB.insert_cache_address_info(conn, ph_old, 10, 100, 1, 1, 0, 0, last_opened=now - 45 * DAY)
    WDB.insert_cache_address_info(conn, ph_new, 10, 100, 1, 1, 0, 0, last_opened=now - 5 * DAY)
    # refreshing address info preserves last_opened
    WDB.insert_cache_address_info(conn, ph_old, 11, 200, 2, 1, 0, 0, last_opened=now)
    saved = conn.execute("SELECT last_opened FROM cached_address_info WHERE puzzle_hash = ?;", (ph_old,)).fetchone()[0]
    assert saved == now - 45 * DAY

    assert WDB.cache_addresses_to_delete(conn, 'everything', days=30, watchlist={ph_wl}, now=now) == []
    assert set(WDB.cache_addresses_to_delete(conn, 'watchlist', watchlist={ph_wl}, now=now)) == {ph_old, ph_new}
    assert set(WDB.cache_addresses_to_delete(conn, 'except_watchlist', watchlist={ph_wl}, now=now)) == {ph_old, ph_new}
    assert WDB.cache_addresses_to_delete(conn, 'unused', days=30, watchlist={ph_wl}, now=now) == [ph_old]
    assert WDB.delete_cache_addresses(conn, [ph_old]) == 1
    left = {bytes(r[0]) for r in conn.execute("SELECT puzzle_hash FROM cached_address_info;")}
    assert left == {ph_wl, ph_new}
    conn.close()


def test_splash_keep_protects_watched_except_all(tmp_path):
    path = tmp_path / 'splash.db'
    conn = WDB.splash_connection(path)
    now = 1_800_000_000
    rows = [
        ('d_active', 'o1', now, now, 1, 'active', now, 0),
        ('d_old', 'o2', now - 60 * DAY, now - 60 * DAY, 1, 'expired', now - 60 * DAY, 0),
        ('d_watched', 'o3', now - 60 * DAY, now - 60 * DAY, 1, 'expired', now - 60 * DAY, 1),
    ]
    conn.executemany(
        "INSERT INTO splash_offers (offer_digest, offer, first_seen, last_seen, sightings, status, ended_at, keep) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?);", rows)
    conn.commit()
    stats = WDB.splash_storage_stats(conn, keep='active', days=30)
    assert stats['total'] == 3 and stats['watched'] == 1 and stats['except_watchlist'] == 2 and stats['to_delete'] == 1
    assert WDB.delete_splash_offers(conn, 'days', now=now, days=30) == 1
    left = {r[0] for r in conn.execute("SELECT offer_digest FROM splash_offers;")}
    assert left == {'d_active', 'd_watched'}
    assert WDB.delete_splash_offers(conn, 'except_watchlist', now=now, days=30) == 1
    assert {r[0] for r in conn.execute("SELECT offer_digest FROM splash_offers;")} == {'d_watched'}
    assert WDB.delete_splash_offers(conn, 'all', now=now, days=30) == 1
    assert conn.execute("SELECT COUNT(*) FROM splash_offers;").fetchone()[0] == 0
    conn.close()


def test_button_tone_classification():
    import src.SCREENStiller as SCREENS
    for label in ('start', 'start services', 'resume', 'install', 'refresh', 'build', 'assemble'):
        assert SCREENS._button_tone(label) == 'ok'
    for label in ('restart', 'restart services', 'rescan all'):
        assert SCREENS._button_tone(label) == 'warning'
    for label in ('stop', 'stop services', 'uninstall', 'delete now: 5', 'clear except watchlist', 'clear the whole DB'):
        assert SCREENS._button_tone(label) == 'danger'
