"""The jobs roto starts as separate processes: each is a subcommand of this file. They go on if
roto is closed. The logic of a job is in its own module; here there is only the entry point.

This is a separate file so that the job process does not load the modules roto starts from
(`python -m src.SCANtiller` would load SCANtiller twice, as __main__ and as src.SCANtiller,
each copy with its own catalog and scanners).

usage (from the repo root): python -m src.LAUNCHtiller JOB ...

jobs:
- full_scan: the full scan of the chain, count every puzzle spent from height 0 (or START), in chunks of
  heights, with several worker processes. Started by roto from the chain scanners view (see
  SCANtiller.FullScanJob). It can be resumed: the chunks done are in the scan_chunks table.
  It writes DB_PUZZLES only (puzzles, puzzle_spends_blocks, block_times, scan_chunks):
  roto reloads its catalog from the DB and harvests the unknown puzzles itself.
  python -m src.LAUNCHtiller full_scan DB_PUZZLES --to END [--from START] [--workers N] [--chunk N]
- price_scan: the full scan of the CAT trades (PRICEtiller.full_scan): the heights from the first
  settlement coin not read yet, in chunks, each saved in DB_PRICES as it is read (resumable).
  Started by roto from the chain scanners view (PRICEtiller.FullScanJob).
  python -m src.LAUNCHtiller price_scan DB_PRICES --to END [--workers N] [--chunk N]
- tail_scan: the full scan of the TAILs (SCANtiller.tail_full_scan, EXPLORING: TAILs): the heights
  from the first CAT spend not read yet, in chunks, each saved in DB_TAILS as it is read
  (resumable). Started by roto from the chain scanners view (SCANtiller.TailFullScanJob).
  python -m src.LAUNCHtiller tail_scan DB_TAILS --to END [--workers N] [--chunk N]
- refingerprint: compute the fingerprint of every puzzle of DB_PUZZLES again from its example
  reveal, with the current catalog and unroll (a puzzle added to the catalog or a change of the
  unroll changes the layers); rows that get the same fingerprint are merged. Run it with roto
  closed: roto keeps its own copy of the DB in memory.
  python -m src.LAUNCHtiller refingerprint DB_PUZZLES [--write]
- tree_scan: the scan with trees, for the compare trees (debug) view only (PUZZLEtiller "Trees",
  SCANtiller): every spend of the heights [START, END) counted by layer tree, the current
  fingerprint beside it, and the code of the puzzle mods met, into a trees DB of its own (in
  chunks, resumable). The puzzles DB has the trees of its own puzzles (tree_index).
  python -m src.LAUNCHtiller tree_scan --to END --db TREES_DB [--from START] [--workers N] [--chunk N]
- tree_index: when the puzzles have new unknown mods, or after a change of the catalog: the tree
  of every puzzle that has none (from its example), the mods made again from the example
  reveals, the code index of every puzzle mod built in memory (1.9 GB, 20 s for the catalog:
  its own process), the catalog puzzles each unknown mod shares code with, the known tree
  nearest to each tree with an unknown layer. It writes them into the puzzles DB.
  python -m src.LAUNCHtiller tree_index [--db DB_PUZZLES]
- services (EXPLORING: services, internal/services.md): the headless process that follows the
  chain while roto is closed: the chain puzzle scanner, the mempool recorder, the price and TAIL
  live scanners, the chia log archive, the catalog file watcher, Splash with its offer hook (the
  offers are saved while roto is closed), the event socket, and the tree_index job when the code
  index is to be made again (its own process, at most once an hour, logs/tree_index.log). One service at a time (its lock,
  db/services.lock); roto starts one when it opens and none runs (SERVICES.SERVICE). Each job
  takes its owner lock (UTILStiller.OwnerLock): the one a roto already runs stays there, and the
  service takes it when that roto closes (the other way round too). Woken by each new block
  (the daemon's websocket), else every SERVICE_FALLBACK_DELAY seconds. Run it as a systemd user
  service: --unit prints the unit for this checkout.
  python -m src.LAUNCHtiller services [--unit]
- recount_live: count the heights [START, END) of the live scanner again (default: all it
  counted): their counts are taken out of DB_PUZZLES and written again from the node, in one
  transaction. Without --write it only compares the DB with the node. For counts written wrong
  before the live scanner refused the heights it had already counted. Restart roto after it:
  roto keeps its own copy of the counts in memory.
  python -m src.LAUNCHtiller recount_live DB_PUZZLES [--from START] [--to END] [--workers N] [--write]
"""
import argparse
import json
import multiprocessing as mp
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from chia.types.blockchain_format.program import Program as PyProgram

import src.CONFtiller as CONF
import src.SCANtiller as SCAN


def full_scan(a):
    catalog = SCAN.PuzzleCatalog(a.db)
    conn = catalog.connection()
    SCAN.create_puzzles_db(conn)
    done = {row[0] for row in conn.execute("SELECT start FROM scan_chunks")}
    first = a.start - a.start % a.chunk
    todo = [(max(s, a.start), min(s + a.chunk, a.end)) for s in range(first, a.end, a.chunk) if max(s, a.start) not in done]
    print(f"{len(todo)} chunks to scan ({len(done)} done), heights {a.start:,}..{a.end:,}, {a.workers} workers", flush=True)

    t0, n = time.time(), 0
    with mp.Pool(a.workers) as pool:
        for start, end, result, seconds in pool.imap_unordered(SCAN.scan_chunk, todo):
            with conn:
                SCAN.write_scan_result(conn, result)
                conn.execute("INSERT OR REPLACE INTO scan_chunks VALUES (?,?,?,?,?,?,?)",
                             (start, end, result.tx_blocks, result.spends, result.errors, seconds, time.time()))
            n += 1
            elapsed = time.time() - t0
            print(f"[{n}/{len(todo)}] {start:,}-{end:,}: {result.tx_blocks} tx blocks, {result.spends:,} spends, "
                  f"{result.errors} errors, {seconds:.0f}s | elapsed {elapsed / 60:.0f} min, "
                  f"eta {elapsed / n * (len(todo) - n) / 60:.0f} min", flush=True)
    conn.close()
    print("done", flush=True)


def price_scan(a):
    import src.PRICEtiller as PRICE  # only this job needs it
    PRICE.full_scan(a.end, a.workers, a.chunk, db_path=a.db, log=lambda text: print(text, flush=True))


# EXPLORING: TAILs (internal/tails.md)
def tail_scan(a):
    SCAN.tail_full_scan(a.end, a.workers, a.chunk, db_path=a.db, log=lambda text: print(text, flush=True))


def tree_scan(a):
    if os.path.abspath(a.db) == os.path.abspath(CONF.DB_PUZZLES):
        sys.exit("tree_scan writes a trees DB of its own (--db): the puzzles DB has its trees (tree_index)")
    conn = SCAN.PuzzleCatalog(a.db).connection()
    SCAN.create_trees_db(conn)
    done = {row[0] for row in conn.execute("SELECT start FROM scan_chunks")}
    first = a.start - a.start % a.chunk
    todo = [(max(s, a.start), min(s + a.chunk, a.end)) for s in range(first, a.end, a.chunk) if max(s, a.start) not in done]
    print(f"{len(todo)} chunks to scan, heights {a.start:,}..{a.end:,}, {a.workers} workers", flush=True)
    t0, n = time.time(), 0
    with mp.Pool(a.workers) as pool:
        for start, end, result, seconds in pool.imap_unordered(SCAN.tree_scan_chunk, todo):
            with conn:
                SCAN.write_tree_scan_result(conn, result)
                conn.execute("INSERT OR REPLACE INTO scan_chunks VALUES (?,?,?,?,?,?,?)",
                             (start, end, result.tx_blocks, result.spends, result.errors, seconds, time.time()))
            n += 1
            elapsed = time.time() - t0
            print(f"[{n}/{len(todo)}] {start:,}-{end:,}: {result.tx_blocks} tx blocks, {result.spends:,} spends, "
                  f"{len(result.found)} trees, {result.errors} errors, {seconds:.0f}s | elapsed {elapsed / 60:.0f} min, "
                  f"eta {elapsed / n * (len(todo) - n) / 60:.0f} min", flush=True)
    SCAN.build_tree_index(conn)
    conn.close()
    print("done", flush=True)


def tree_index(a):
    import src.UTILStiller as UTILS
    lock = UTILS.OwnerLock(SCAN.TREE_INDEX_JOB)  # one at a time (the service starts it too)
    if not lock.take():
        sys.exit(f"tree_index already runs (pid {lock.owner_pid()})")
    conn = SCAN.PuzzleCatalog(a.db or CONF.DB_PUZZLES).connection()
    SCAN.build_tree_index(conn)
    conn.close()
    print("done", flush=True)


def refingerprint(a):
    conn = SCAN.PuzzleCatalog(a.db).connection()
    rows = conn.execute("SELECT id, layered_puzzle_fingerprint, seen_count, example_puzzle_reveal FROM puzzles").fetchall()
    existing = {fp: pid for pid, fp, _, _ in rows}
    # new fingerprint -> [(id, old fingerprint, seen_count, sub_puzzle_hashes)]
    groups, changed, no_reveal = {}, 0, 0
    for pid, old_fp, seen, reveal in rows:
        if not reveal:
            no_reveal += 1
            continue
        fp, subs = SCAN.classify_puzzle(PyProgram.from_bytes(bytes(reveal)))
        changed += fp != old_fp
        groups.setdefault(fp, []).append((pid, old_fp, seen, subs))
    print(f"{len(rows):,} rows ({no_reveal} without a reveal, kept), {changed:,} with a new fingerprint, "
          f"{len(groups) + no_reveal:,} after merging", flush=True)
    for fp, members in groups.items():
        if len(members) == 1 and members[0][1] == fp:
            continue
        # the target row: the one that already has this fingerprint, else the one seen most
        target = next((m for m in members if m[0] == existing.get(fp)), max(members, key=lambda m: m[2]))
        print(f"  {fp[:52]}… <- " + ', '.join(f"{m[1][:20]}… ({m[2]:,})" for m in members), flush=True)
        if not a.write:
            continue
        with conn:
            conn.execute("UPDATE puzzles SET layered_puzzle_fingerprint = ?, sub_puzzle_hashes = ? WHERE id = ?",
                         (fp, json.dumps(target[3]), target[0]))
            for pid, _, _, _ in members:
                if pid == target[0]:
                    continue
                conn.execute("""UPDATE puzzles SET
                    seen_count = seen_count + (SELECT seen_count FROM puzzles WHERE id = :old),
                    first_seen = min(coalesce(first_seen, 1e18), coalesce((SELECT first_seen FROM puzzles WHERE id = :old), 1e18)),
                    last_seen = max(coalesce(last_seen, 0), coalesce((SELECT last_seen FROM puzzles WHERE id = :old), 0)),
                    first_height = min(coalesce(first_height, 1e18), coalesce((SELECT first_height FROM puzzles WHERE id = :old), 1e18)),
                    last_height = max(coalesce(last_height, 0), coalesce((SELECT last_height FROM puzzles WHERE id = :old), 0))
                    WHERE id = :new""", {'old': pid, 'new': target[0]})
                conn.execute("""INSERT INTO puzzle_spends_blocks (puzzle_id, height, spends)
                    SELECT ?, height, spends FROM puzzle_spends_blocks WHERE puzzle_id = ?
                    ON CONFLICT (puzzle_id, height) DO UPDATE SET spends = spends + excluded.spends""", (target[0], pid))
                conn.execute("DELETE FROM puzzle_spends_blocks WHERE puzzle_id = ?", (pid,))
                conn.execute("DELETE FROM puzzles WHERE id = ?", (pid,))
    conn.close()
    print("written" if a.write else "dry run: nothing written (--write to save)", flush=True)


def recount_live(a):
    catalog = SCAN.PuzzleCatalog(a.db)
    live = catalog.scan_state()[SCAN.LIVE_SCAN_JOB]
    start = live['start_height'] if a.start is None else a.start
    end = live['last_height'] + 1 if a.end is None else a.end
    if start < live['start_height'] or end > live['last_height'] + 1 or start >= end:
        raise SystemExit(f"the live scanner counted {live['start_height']:,}..{live['last_height'] + 1:,} only")
    chunk = 1_000
    todo = [(s, min(s + chunk, end)) for s in range(start, end, chunk)]
    print(f"heights {start:,}..{end:,} (END excluded), {len(todo)} chunks, {a.workers} workers", flush=True)
    t0 = time.time()
    with mp.Pool(a.workers) as pool:
        results = [r for _, _, r, _ in pool.imap_unordered(SCAN.scan_chunk, todo)]
    node = {}
    for r in results:
        for (_, h), n in r.blocks.items():
            node[h] = node.get(h, 0) + n
    errors = sum(r.errors for r in results)
    conn = catalog.connection()
    db = dict(conn.execute("""SELECT b.height, SUM(b.spends) FROM puzzles p
        JOIN puzzle_spends_blocks b ON b.puzzle_id = p.id AND b.height >= ? AND b.height < ?
        WHERE p.last_height >= ? GROUP BY b.height""", (start, end, start)))
    differ = sorted(h for h in node.keys() | db.keys() if node.get(h, 0) != db.get(h, 0))
    doubled = [h for h in differ if db.get(h, 0) == 2 * node.get(h, 0)]
    print(f"scanned in {time.time() - t0:.0f} s, {errors} blocks not read; node {sum(node.values()):,} spends, "
          f"DB {sum(db.values()):,}; {len(differ):,} heights differ, {len(doubled):,} of them doubled", flush=True)
    others = [h for h in differ if h not in doubled]
    for h in others[:20]:
        print(f"  {h:,}: node {node.get(h, 0):,}, DB {db.get(h, 0):,}", flush=True)
    if not a.write:
        print("dry run: nothing written (--write to save)", flush=True)
        return
    if errors:
        raise SystemExit("some blocks were not read: nothing written")
    SCAN.create_puzzles_db(conn)  # live_blocks, in a DB written before it
    with catalog.db_lock:
        with conn:
            conn.execute("BEGIN IMMEDIATE")  # the live scanner waits
            last = catalog.live_last_height(conn)
            if last is None or last < end - 1:
                raise SystemExit("the live state changed (a reset or a reorg): nothing written")
            removed = SCAN.remove_heights(conn, start, end)
            for r in results:
                SCAN.write_scan_result(conn, r)
                SCAN.write_live_hashes(conn, r, last)
    conn.close()
    print(f"written: {removed:,} spends taken out, {sum(node.values()):,} written; restart roto", flush=True)


SERVICES_STATUS_EVERY = 5  # s between two writes of CONF.SERVICES_STATUS
SERVICES_LOG_EVERY = 600  # s: a status line is printed when it changes kind, and at least this often
TREE_INDEX_CHECK_EVERY = 600  # s between two checks of the service: is the code index to make again (SCAN.tree_index_reason)
TREE_INDEX_MIN_GAP = 3600  # s from one start of tree_index to the next (1.9 GB, about 6 min)
TREE_INDEX_LOG = Path('logs') / 'tree_index.log'  # the output of the tree_index jobs the service starts

SERVICES_UNIT = """[Unit]
Description=rototiller services: the chain scanners, the mempool recorder and the chia log archive, without the UI
After=network-online.target

[Service]
Type=simple
WorkingDirectory={root}
ExecStart={python} -m src.LAUNCHtiller services
Restart=on-failure
RestartSec=30
Environment=PYTHONUNBUFFERED=1
{env}
[Install]
WantedBy=default.target
"""


def services_unit() -> str:
    """The systemd user unit of this checkout: its folder, its python, CHIA_ROOT when it is set"""
    root = Path(__file__).resolve().parent.parent
    env = f"Environment=CHIA_ROOT={os.environ['CHIA_ROOT']}\n" if os.environ.get('CHIA_ROOT') else ''
    return SERVICES_UNIT.format(root=root, python=sys.executable, env=env)


def services_status_kind(text: str) -> str:
    """The kind of a status line, for the service's log: scanning and up to date are the same kind
    (a job at work flips between them at every block), the numbers do not count"""
    if re.match(r'(scanning blocks|up to date at|updated at|waiting)\b', text):
        return 'working'
    return re.sub(r'[\d,:.]+', '#', text)


def services(a):
    """The headless process (EXPLORING: services, internal/services.md)"""
    if a.unit:
        print(services_unit(), end='')
        return
    import src.CONFtiller as CONF
    import src.CHIALOGtiller as CHIALOG
    import src.PRICEtiller as PRICE
    import src.PUZZLEtiller as PUZ
    import src.SERVICEStiller as SERVICES
    import src.TYPEStiller as TYPES
    import src.UTILStiller as UTILS
    import src.WDBtiller as WDB

    UTILS.PROCESS_ROLE = 'services'
    stop = threading.Event()

    def on_signal(signum, _frame):
        print(f"stopping ({signal.Signals(signum).name})", flush=True)
        stop.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    CONF.DB_FOLDER.mkdir(exist_ok=True)
    service_lock = UTILS.OwnerLock(SERVICES.SERVICE_LOCK)
    if not service_lock.take():
        print(f"a service already runs (pid {service_lock.owner_pid()}): this one stops", flush=True)
        return
    scanners = {'live_scan': SCAN.CHAIN_SCANNER, 'mempool_record': SCAN.MEMPOOL_SCANNER,
                'tail_live_scan': SCAN.TAIL_LIVE_SCANNER, 'price_live_scan': PRICE.LIVE_SCANNER}
    for name in ('live_scan', 'tail_live_scan', 'price_live_scan'):
        scanners[name].delay = CONF.SERVICE_FALLBACK_DELAY  # the new block wakes them
    SCAN.CATALOG.load()
    PUZ.reload_catalog_files()  # remember the state of the files loaded by CONFtiller
    for scanner in scanners.values():
        scanner.start()
    SCAN.CATALOG_WATCHER.start()  # the harvest skips a puzzle named in the hand fields after the service started
    CHIALOG.start_archive_thread()

    dispatcher = SERVICES.SocketDispatcher()
    wake_scanners = SCAN.wake_on_block(list(scanners.values()))
    dispatcher.subscribe(TYPES.DaemonEvent.NEW_BLOCK, wake_scanners)
    dispatcher.subscribe(TYPES.DaemonEvent.GET_BLOCKCHAIN_STATE, wake_scanners)  # while the node syncs: no block event
    threading.Thread(target=SERVICES.DaemonWebSocketClient.create_and_run_client, args=(dispatcher, stop),
                     daemon=True, name='daemon websocket').start()

    splash = SERVICES.SplashJob(SERVICES.SPLASH_MANAGER)  # Splash and its offer hook, in this process

    events = SERVICES.EventServer()
    try:
        host, port = events.start()
        print(f"event socket on {host}:{port}", flush=True)
    except OSError as e:
        events = None
        print(f"event socket not started: {e}", flush=True)

    def statuses():
        jobs = {name: scanner.status for name, scanner in scanners.items()}
        archive = CHIALOG.ArchiveState
        jobs['chia_log_archive'] = (f"archived by {archive.owner}" if archive.owner else
                                    f"error: {archive.error}" if archive.error else
                                    f"{archive.files} files" + (f", checked at {time.strftime('%H:%M', time.localtime(archive.last_run))}"
                                                                if archive.last_run else ''))
        jobs['splash'] = splash.status
        jobs['daemon'] = 'connected' if dispatcher.connected else f"not connected: {dispatcher.connection_error or 'starting'}"
        jobs['maintenance'] = maintenance_state['status']
        jobs['tree_index'] = tree_index_state['status']
        return jobs

    # EXPLORING: tree system (internal/tree-system.md, T3): the code index made again when the
    # puzzles have new unknown mods or the catalog changed, by the tree_index job in its own process
    tree_index_state = {'status': 'waiting for its first check', 'process': None, 'reason': None,
                        'checked_at': 0, 'started_at': 0}

    def tree_index_round():
        st = tree_index_state
        if st['process'] is not None:
            code = st['process'].poll()
            if code is None:
                st['status'] = f"running since {time.strftime('%H:%M', time.localtime(st['started_at']))} ({st['reason']})"
                return
            st['status'] = (f"done at {time.strftime('%H:%M')} ({st['reason']})" if code == 0 else
                            f"error: exit {code}, see {TREE_INDEX_LOG}")
            st['process'] = None
            st['checked_at'] = 0  # check again at once: what came during the run
        if time.time() - st['checked_at'] < TREE_INDEX_CHECK_EVERY:
            return
        st['checked_at'] = time.time()
        try:
            conn = SCAN.CATALOG.connection()
            try:
                reason = SCAN.tree_index_reason(conn, log=lambda text: print(f"tree_index: {text}", flush=True))
            finally:
                conn.close()
        except Exception as e:
            st['status'] = f"error: {e}"
            return
        if reason is None:
            if not st['status'].startswith(('done', 'error')):
                st['status'] = f"up to date, checked at {time.strftime('%H:%M')}"
            return
        if time.time() - st['started_at'] < TREE_INDEX_MIN_GAP:
            st['status'] = f"to make again ({reason}): after {time.strftime('%H:%M', time.localtime(st['started_at'] + TREE_INDEX_MIN_GAP))}"
            return
        TREE_INDEX_LOG.parent.mkdir(exist_ok=True)
        with open(TREE_INDEX_LOG, 'a') as out:
            out.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} started by the service: {reason}\n")
            out.flush()
            st['process'] = subprocess.Popen([sys.executable, '-m', 'src.LAUNCHtiller', 'tree_index'],
                                             stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
                                             preexec_fn=lambda: os.nice(10))
        st['reason'], st['started_at'] = reason, time.time()
        st['status'] = f"running since {time.strftime('%H:%M')} ({reason})"
        print(f"tree_index started: {reason}", flush=True)

    # EXPLORING: storage (internal/storage.md): once a day, in a thread (a VACUUM can take a while)
    maintenance_state = {'status': 'waiting for its first run', 'thread': None}

    def maintenance():
        maintenance_state['status'] = f"running since {time.strftime('%H:%M')}"
        try:
            n = WDB.trim_events()
            if n:
                print(f"events: {n:,} older than {CONF.EVENTS_KEEP_DAYS} days deleted", flush=True)
        except Exception as e:
            print(f"events not trimmed: {e}", flush=True)
        try:
            lines = WDB.daily_maintenance(report=lambda text: None)  # the status line says it, in the log too
            maintenance_state['status'] = (f"done at {time.strftime('%H:%M')}: "
                                           f"{'; '.join(lines) if lines else 'nothing to do'}")
        except Exception as e:
            maintenance_state['status'] = f"error: {e}"

    print(f"rototiller services started, pid {os.getpid()}", flush=True)
    kinds, logged_at, trimmed_at = {}, 0, 0
    while not stop.is_set():
        try:
            splash.round()
        except Exception as e:
            splash.status = f"error: {e}"
        tree_index_round()
        jobs = statuses()
        try:
            UTILS.write_json_atomic(CONF.SERVICES_STATUS, dict(pid=os.getpid(), at=time.time(), jobs=jobs,
                                                                    started_by_roto=SERVICES.started_by_roto()))
        except OSError as e:
            print(f"status not written: {e}", flush=True)
        # a line when a job changes kind (working, an error, another owner, the daemon), not at every block
        now_kinds = {name: services_status_kind(text) for name, text in jobs.items()}
        changed = [name for name in jobs if now_kinds[name] != kinds.get(name)]
        if changed or time.time() - logged_at > SERVICES_LOG_EVERY:
            for name in (changed or jobs):
                print(f"{name}: {jobs[name]}", flush=True)
            kinds, logged_at = now_kinds, time.time()
        if time.time() - trimmed_at > CONF.MAINTENANCE_EVERY and not (
                maintenance_state['thread'] and maintenance_state['thread'].is_alive()):
            trimmed_at = time.time()
            maintenance_state['thread'] = threading.Thread(target=maintenance, name='maintenance', daemon=True)
            maintenance_state['thread'].start()
        stop.wait(SERVICES_STATUS_EVERY)

    if events is not None:
        events.stop()
    SERVICES.SPLASH_MANAGER.stop()  # only the Splash this service started
    print("rototiller services stopped", flush=True)
    UTILS.exit_now(0)  # its scanner threads can be inside chia_rs: no finalization (it aborts)


def main():
    ap = argparse.ArgumentParser()
    jobs = ap.add_subparsers(dest='job', required=True)

    p = jobs.add_parser('full_scan', help='count every puzzle spent from height 0')
    p.add_argument('db')
    p.add_argument('--from', dest='start', type=int, default=0, help='e.g. a DB of a part of the chain, to compare')
    p.add_argument('--to', dest='end', type=int, required=True, help='scan the heights [START, END)')
    p.add_argument('--workers', type=int, default=12)
    p.add_argument('--chunk', type=int, default=SCAN.FULL_SCAN_CHUNK)
    p.set_defaults(run=full_scan)

    p = jobs.add_parser('price_scan', help='read the CAT trades of the heights not read yet')
    p.add_argument('db')
    p.add_argument('--to', dest='end', type=int, required=True, help='scan up to the height END (excluded)')
    p.add_argument('--workers', type=int, default=12)
    p.add_argument('--chunk', type=int, default=2_000)
    p.set_defaults(run=price_scan)

    p = jobs.add_parser('tail_scan', help='read the TAILs of the heights not read yet')
    p.add_argument('db')
    p.add_argument('--to', dest='end', type=int, required=True, help='scan up to the height END (excluded)')
    p.add_argument('--workers', type=int, default=12)
    p.add_argument('--chunk', type=int, default=SCAN.TAIL_FULL_CHUNK)
    p.set_defaults(run=tail_scan)

    p = jobs.add_parser('refingerprint', help='compute every fingerprint again from its example reveal')
    p.add_argument('db')
    p.add_argument('--write', action='store_true', help='save; without it, only print what would change')
    p.set_defaults(run=refingerprint)

    p = jobs.add_parser('tree_scan', help='count every spend by layer tree, in its own DB (the compare view)')
    p.add_argument('--db', required=True, help='a trees DB of its own, e.g. db/DBiller_compare_trees.db')
    p.add_argument('--from', dest='start', type=int, default=0)
    p.add_argument('--to', dest='end', type=int, required=True, help='scan the heights [START, END)')
    p.add_argument('--workers', type=int, default=12)
    p.add_argument('--chunk', type=int, default=SCAN.FULL_SCAN_CHUNK)
    p.set_defaults(run=tree_scan)

    p = jobs.add_parser('tree_index', help='the trees, the code index and the matches, in the puzzles DB')
    p.add_argument('--db', help='default: db/DBiller_puzzles.db (or a trees DB of tree_scan)')
    p.set_defaults(run=tree_index)

    p = jobs.add_parser('recount_live', help='count the heights of the live scanner again from the node')
    p.add_argument('db')
    p.add_argument('--from', dest='start', type=int, help='default: the first height of the live scanner')
    p.add_argument('--to', dest='end', type=int, help='heights [START, END); default: up to its last height')
    p.add_argument('--workers', type=int, default=12)
    p.add_argument('--write', action='store_true', help='save; without it, only compare the DB with the node')
    p.set_defaults(run=recount_live)

    p = jobs.add_parser('services', help='follow the chain while roto is closed (a systemd user service)')
    p.add_argument('--unit', action='store_true', help='print the systemd user unit of this checkout')
    p.set_defaults(run=services)

    a = ap.parse_args()
    a.run(a)


if __name__ == '__main__':
    main()
