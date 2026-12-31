"""The jobs roto starts as separate processes: each is a subcommand of this file. They go on if
roto is closed. The logic of a job is in its own module; here there is only the entry point.

This is a separate file so that the job process does not load the modules roto starts from
(`python -m src.SCANtiller` would load SCANtiller twice, as __main__ and as src.SCANtiller,
each copy with its own catalog and scanners).

usage (from the repo root): python -m src.LAUNCHtiller JOB ...

jobs:
- full_scan: the full scan of the chain, count every puzzle spent from height 0 (or START), in chunks of
  heights, with several worker processes. Started by roto from the services screen, PUZZLES tab (see
  SCANtiller.FullScanJob). It can be resumed: the chunks done are in the scan_chunks table.
  It writes DB_PUZZLES only (puzzles, puzzle_spends_blocks, block_times, scan_chunks):
  roto reloads its catalog from the DB and harvests the unknown puzzles itself.
  python -m src.LAUNCHtiller full_scan DB_PUZZLES --to END [--from START] [--workers N] [--chunk N]
- price_scan: the full scan of the CAT trades (PRICEtiller.full_scan): the heights from the first
  settlement coin not read yet, in chunks, each saved in DB_PRICES as it is read (resumable).
  Started by roto from the services screen, PRICES tab (PRICEtiller.FullScanJob).
  python -m src.LAUNCHtiller price_scan DB_PRICES --to END [--workers N] [--chunk N]
- tail_scan: the full scan of the TAILs (SCANtiller.tail_full_scan, EXPLORING: TAILs): the heights
  from the first CAT spend not read yet, in chunks, each saved in DB_TAILS as it is read
  (resumable). Started by roto from the services screen, TAILS tab (SCANtiller.TailFullScanJob).
  python -m src.LAUNCHtiller tail_scan DB_TAILS --to END [--workers N] [--chunk N]
- refingerprint: compute the fingerprint of every puzzle of DB_PUZZLES again from its example
  reveal, with the current catalog and unroll (a puzzle added to the catalog or a change of the
  unroll changes the layers); rows that get the same fingerprint are merged (SCAN.refingerprint).
  The tree_index job does it first when the catalog changed. It waits while a full scan runs or
  the live scanner has an older catalog; the rotos load the puzzles again after it.
  python -m src.LAUNCHtiller refingerprint DB_PUZZLES [--write]
- tree_index: when the puzzles have new unknown mods, or after a change of the catalog (the
  fingerprints computed again first, as refingerprint, when they are out of date): the tree
  of every puzzle that has none (from its example), the mods made again from the example
  reveals, the code index of every puzzle mod built in memory (1.9 GB, 20 s for the catalog:
  its own process), the catalog puzzles each unknown mod shares code with, the known tree
  nearest to each tree with an unknown layer. It writes them into the puzzles DB.
  python -m src.LAUNCHtiller tree_index [--db DB_PUZZLES]
- sb_solutions (EXPLORING: spend bundles): the bundles trimmed before 2026-12-04 lost their
  solutions; read the ones a trimmed bundle keeps now (WDB.sb_keeps_solution) back from their
  block in the node DB. Committed block by block: it can be stopped and run again, and it can
  run while the service writes the DB.
  python -m src.LAUNCHtiller sb_solutions [--db DB_SB]
- sb_refingerprint (EXPLORING: spend bundles): the saved spends fingerprinted again with this
  catalog and unroll, as refingerprint does for the puzzles DB; the bundles that change are
  classified again when the spend bundles view opens. The puzzle of a trimmed spend is read
  from its block (one per puzzle hash). It can be stopped and run again; it waits while
  another process records the mempool with another catalog. The service runs it when the
  catalog or the unroll changed (logs/sb_refingerprint.log).
  python -m src.LAUNCHtiller sb_refingerprint [--db DB_SB]
- puzzle_cache: the classifications of the puzzles and the views of the unknown mods that the
  puzzle cache (CONF.DB_PUZZLE_CACHE) has not with what they depend on now, computed and saved
  (SCAN.fill_puzzle_cache: a few seconds after a change of the catalog or of the code, else only
  the new puzzles). The service runs it, at a low priority, when SCAN.puzzle_cache_reason says
  so (logs/puzzle_cache.log); one at a time (its OwnerLock). Roto reads the cache.
  python -m src.LAUNCHtiller puzzle_cache
- services (EXPLORING: services, internal/services.md): the headless process that follows the
  chain while roto is closed: the chain puzzle scanner, the mempool recorder, the price and TAIL
  live scanners, the chia log archive, the catalog file watcher, Splash with its offer hook (the
  offers are saved while roto is closed), the event socket, and the tree_index job when the code
  index is to be made again (its own process, at most once an hour, logs/tree_index.log). One service at a time (its lock,
  db/runtime/services.lock); roto starts one when it opens and none runs (SERVICES.SERVICE). Each job
  takes its owner lock (UTILStiller.OwnerLock): the one a roto already runs stays there, and the
  service takes it when that roto closes (the other way round too). Woken by each new block
  (the daemon's websocket), else every SERVICE_FALLBACK_DELAY seconds. Run it as a systemd user
  service: --unit prints the unit for this checkout.
  python -m src.LAUNCHtiller services [--unit]
- scout: the node scout (SCOUT.scout_run): connects to the full nodes of the network, listens to
  their announcements and saves which are up and which hear the new blocks first, in DB_NODES. In
  rounds: --round minutes every --every minutes (--every 0: without a pause), one with --once.
  Started and stopped by roto from the node scout screen (logs/scout.log); one at a time (its
  OwnerLock).
  python -m src.LAUNCHtiller scout [--target N] [--round MIN] [--every MIN] [--once]
- ip_areas: where the IP addresses are, for the node map (SCOUT.build_ip_areas): the free "IP to city lite"
  CSV of db-ip.com (CC BY 4.0) reduced to resources/ip_areas.json.xz; only when the table is old
  python -m src.LAUNCHtiller ip_areas dbip-city-lite-YYYY-MM.csv.gz
- memory_report: what the service (or the roto of --pid) holds in memory and why, written by
  that process in logs/memory_<role>_<pid>_<time>.txt and printed (UTILS.memory_report: RSS,
  glibc's arenas, the Python objects by type, its big structures; the lines that allocate when
  it was started with PYTHONTRACEMALLOC=1). The signal it sends (SIGUSR1) would end a process
  started before this: such a process is refused.
  python -m src.LAUNCHtiller memory_report [--pid PID]
- recount_live: count the heights [START, END) of the live scanner again (default: all it
  counted): their counts are taken out of DB_PUZZLES and written again from the node, in one
  transaction. Without --write it only compares the DB with the node. For counts written wrong
  before the live scanner refused the heights it had already counted. Restart roto after it:
  roto keeps its own copy of the counts in memory.
  python -m src.LAUNCHtiller recount_live DB_PUZZLES [--from START] [--to END] [--workers N] [--write]
"""
import argparse
import multiprocessing as mp
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path


import src.CONFtiller as CONF
import src.SCANtiller as SCAN
import src.UTILStiller as UTILS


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


def run_refingerprint(conn, write: bool, log=print) -> bool:
    """SCAN.refingerprint with its lock, when no scanner would write the old fingerprints back.
    False when it did not run (another one runs, or a scanner is in the way)"""
    lock = UTILS.OwnerLock(SCAN.REFINGERPRINT_JOB)
    if write and not lock.take():
        log(f"refingerprint already runs (pid {lock.owner_pid()})")
        return False
    try:
        blocker = SCAN.refingerprint_blocker(conn, SCAN.LOADED_FINGERPRINT_STAMP)
        if write and blocker:
            log(f"refingerprint waits: {blocker}")
            return False
        SCAN.refingerprint(conn, write, log)
        return True
    finally:
        lock.release()


def tree_index(a):
    lock = UTILS.OwnerLock(SCAN.TREE_INDEX_JOB)  # one at a time (the service starts it too)
    if not lock.take():
        sys.exit(f"tree_index already runs (pid {lock.owner_pid()})")
    conn = SCAN.PuzzleCatalog(a.db or CONF.DB_PUZZLES).connection()
    if SCAN.refingerprint_reason(conn, SCAN.LOADED_FINGERPRINT_STAMP):  # the fingerprints first
        run_refingerprint(conn, write=True, log=lambda text: print(f"refingerprint: {text}", flush=True))
    SCAN.build_tree_index(conn)
    conn.close()
    print("done", flush=True)


def sb_solutions(a):
    SCAN.backfill_trimmed_solutions(a.db, log=lambda text: print(text, flush=True))


def run_sb_refingerprint(db_path: str = None, log=print) -> bool:
    """SCAN.sb_refingerprint with its lock, when no recorder with another catalog is in the way.
    False when it did not run"""
    import sqlite3
    lock = UTILS.OwnerLock(SCAN.SB_REFINGERPRINT_JOB)
    if not lock.take():
        log(f"sb_refingerprint already runs (pid {lock.owner_pid()})")
        return False
    try:
        conn = sqlite3.connect(db_path or CONF.DB_SB, timeout=CONF.SQL_TIMEOUT)
        try:
            blocker = SCAN.sb_refingerprint_blocker(conn)
        finally:
            conn.close()
        if blocker:
            log(f"sb_refingerprint waits: {blocker}")
            return False
        SCAN.sb_refingerprint(db_path, log)
        return True
    finally:
        lock.release()


SB_REFINGERPRINT_WAITED = 3  # the exit code of a job that did not run (already running, or blocked)


def sb_refingerprint(a):
    if not run_sb_refingerprint(a.db, log=lambda text: print(text, flush=True)):
        sys.exit(SB_REFINGERPRINT_WAITED)


def puzzle_cache(a):
    lock = UTILS.OwnerLock(SCAN.PUZZLE_CACHE_JOB)
    if not lock.take():
        print(f"puzzle_cache already runs (pid {lock.owner_pid()})", flush=True)
        sys.exit(SB_REFINGERPRINT_WAITED)
    try:
        SCAN.fill_puzzle_cache(log=lambda text: print(text, flush=True))
    finally:
        lock.release()


def ip_areas(a):
    import src.SCOUTtiller as SCOUT
    print(f"{SCOUT.build_ip_areas(a.csv):,} runs in {SCOUT.IP_AREAS} ({SCOUT.IP_AREAS.stat().st_size:,} bytes)")


def scout(a):
    import asyncio
    import src.SCOUTtiller as SCOUT  # only this job and the service need it
    lock = UTILS.OwnerLock(SCOUT.SCOUT_LOCK)
    if not any(lock.take() or time.sleep(0.2) for _ in range(5)):  # a screen that looks at the lock holds it for an instant
        sys.exit(f"a scout already runs (pid {lock.owner_pid()})")

    def log(text):
        print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}", flush=True)

    log(f"scout started, pid {os.getpid()}: {a.target} nodes timed at once, {a.round:g} min every {a.every:g} min")
    s = SCOUT.Scout(target=a.target, network=CONF.chain_network, log=log)
    asyncio.run(SCOUT.scout_run(s, a.round * 60, a.every * 60, a.once, a.service))
    log("scout stopped")


def refingerprint(a):
    conn = SCAN.PuzzleCatalog(a.db).connection()
    done = run_refingerprint(conn, a.write, log=lambda text: print(text, flush=True))
    conn.close()
    print("written" if a.write and done else "nothing written" if a.write else
          "dry run: nothing written (--write to save)", flush=True)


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
SB_REFINGERPRINT_LOG = Path('logs') / 'sb_refingerprint.log'  # the output of the sb_refingerprint jobs it starts
PUZZLE_CACHE_CHECK_EVERY = 120  # s between two checks of the service: is the puzzle cache to fill (SCAN.puzzle_cache_reason)
PUZZLE_CACHE_LOG = Path('logs') / 'puzzle_cache.log'  # the output of the puzzle_cache jobs it starts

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


def memory_report(a):
    """Ask a process for its memory report (UTILS.memory_report): the service, or the process of
    --pid (a roto); print it. Only to a process that catches the signal: to the others (started
    before memory reports) it would be the end"""
    import src.SERVICEStiller as SERVICES
    pid = a.pid or UTILS.OwnerLock(SERVICES.SERVICE_LOCK).owner_pid()
    if not pid:
        print('no service runs: give the pid of a roto with --pid')
        sys.exit(1)
    catches = UTILS.catches_memory_report_signal(pid)
    if not catches:
        print(f"pid {pid} " + ("does not run" if catches is None else
              "does not catch the signal (started before memory reports): restart it first, the signal would end it"))
        sys.exit(1)
    before = set(UTILS.MEMORY_REPORT_DIR.glob(f'memory_*_{pid}_*.txt'))
    os.kill(pid, UTILS.MEMORY_REPORT_SIGNAL)
    for _ in range(240):  # it looks at every object: a few seconds, more for a big process
        new = set(UTILS.MEMORY_REPORT_DIR.glob(f'memory_*_{pid}_*.txt')) - before
        if new:
            path = max(new)
            time.sleep(0.5)  # the file is written at once, but let the write end
            print(f"{path}\n")
            print(path.read_text())
            return
        time.sleep(0.25)
    print(f"no report from pid {pid} after a minute (in {UTILS.MEMORY_REPORT_DIR})")
    sys.exit(1)


def services(a):
    """The headless process (EXPLORING: services, internal/services.md)"""
    if a.unit:
        print(services_unit(), end='')
        return
    import src.CONFtiller as CONF
    import src.CHIALOGtiller as CHIALOG
    import src.PRICEtiller as PRICE
    import src.PUZZLEtiller as PUZ
    import src.SCOUTtiller as SCOUT
    import src.SERVICEStiller as SERVICES
    import src.TYPEStiller as TYPES
    import src.UTILStiller as UTILS
    import src.WDBtiller as WDB

    UTILS.PROCESS_ROLE = 'services'
    UTILS.limit_malloc_arenas()  # before its threads: each would keep an arena of its own
    stop = threading.Event()

    def on_signal(signum, _frame):
        print(f"stopping ({signal.Signals(signum).name})", flush=True)
        stop.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    # `python -m src.LAUNCHtiller memory_report`: what the service holds, in logs/memory_services_*.txt
    UTILS.on_memory_report_signal('services', lambda: {
        'catalog (CONF.KNOWN_PUZZLES)': CONF.KNOWN_PUZZLES,
        **{f'{name}: puzzle_hash_cache': getattr(scanner, 'puzzle_hash_cache', {}) for name, scanner in scanners.items()}})

    CONF.DB_FOLDER.mkdir(exist_ok=True)
    service_lock = UTILS.OwnerLock(SERVICES.SERVICE_LOCK)
    if not service_lock.take():
        print(f"a service already runs (pid {service_lock.owner_pid()}): this one stops", flush=True)
        return
    live_enabled = SERVICES.service_enabled(SERVICES.SERVICE_LIVE_SCANNERS, True)
    archive_enabled = SERVICES.service_enabled(SERVICES.SERVICE_LOG_ARCHIVE, True)
    online_enabled = SERVICES.service_enabled(SERVICES.SERVICE_ONLINE_METADATA, True)
    scanners = {'live_scan': SCAN.CHAIN_SCANNER, 'mempool_record': SCAN.MEMPOOL_SCANNER,
                'tail_live_scan': SCAN.TAIL_LIVE_SCANNER, 'price_live_scan': PRICE.LIVE_SCANNER}
    for name in ('live_scan', 'tail_live_scan', 'price_live_scan'):
        scanners[name].delay = CONF.SERVICE_FALLBACK_DELAY  # the new block wakes them
    SCAN.CATALOG.load()
    PUZ.reload_catalog_files()  # remember the state of the files loaded by CONFtiller
    if live_enabled:
        for scanner in scanners.values():
            scanner.start()
    if archive_enabled:
        CHIALOG.start_archive_thread()
    SCAN.CATALOG_WATCHER.start()  # the harvest skips a puzzle named in the puzzle overrides after the service started

    splash_offers = SERVICES.SplashOfferJob()  # the state of the saved offers, on arrival and at each block
    if live_enabled:
        splash_offers.start()
    SERVICES.SPLASH_MANAGER.on_offer = splash_offers.wake_new_offers
    dispatcher = SERVICES.SocketDispatcher()
    wake_targets = (list(scanners.values()) + [splash_offers]) if live_enabled else []
    wake_scanners = SCAN.wake_on_block(wake_targets)
    dispatcher.subscribe(TYPES.DaemonEvent.NEW_BLOCK, wake_scanners)
    dispatcher.subscribe(TYPES.DaemonEvent.GET_BLOCKCHAIN_STATE, wake_scanners)  # while the node syncs: no block event
    threading.Thread(target=SERVICES.DaemonWebSocketClient.create_and_run_client, args=(dispatcher, stop),
                     daemon=True, name='daemon websocket').start()

    splash = SERVICES.SplashJob(SERVICES.SPLASH_MANAGER)  # Splash and its offer hook, in this process
    node_scout = SCOUT.ScoutJob()  # in a process of its own, while the user has it on

    events = SERVICES.EventServer()
    try:
        host, port = events.start()
        print(f"event socket on {host}:{port}", flush=True)
    except OSError as e:
        events = None
        print(f"event socket not started: {e}", flush=True)

    def statuses():
        jobs = {name: (scanner.status if live_enabled else 'disabled in setup') for name, scanner in scanners.items()}
        archive = CHIALOG.ArchiveState
        jobs['chia_log_archive'] = ('disabled in setup' if not archive_enabled else
                                    f"archived by {archive.owner}" if archive.owner else
                                    f"error: {archive.error}" if archive.error else
                                    f"{archive.files} files" + (f", checked at {time.strftime('%H:%M', time.localtime(archive.last_run))}"
                                                                if archive.last_run else ''))
        jobs['splash'] = splash.status
        jobs['splash_offers'] = splash_offers.status if live_enabled else 'disabled in setup'
        jobs['scout'] = node_scout.status
        jobs['daemon'] = 'connected' if dispatcher.connected else f"not connected: {dispatcher.connection_error or 'starting'}"
        jobs['maintenance'] = maintenance_state['status']
        jobs['tree_index'] = tree_index_state['status']
        jobs['sb_refingerprint'] = sb_refingerprint_state['status']
        jobs['puzzle_cache'] = puzzle_cache_state['status']
        jobs['catalog'] = catalog_state['status']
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
                # the fingerprints first (the job computes them again before the index), when no
                # scanner would write the old ones back; till then the index waits too
                stamp = SCAN.fingerprint_stamp()
                refingerprint = SCAN.refingerprint_reason(conn, stamp)
                blocker = refingerprint and SCAN.refingerprint_blocker(conn, stamp)
                reason = (None if blocker else f"fingerprints: {refingerprint}" if refingerprint else
                          SCAN.tree_index_reason(conn, log=lambda text: print(f"tree_index: {text}", flush=True)))
            finally:
                conn.close()
        except Exception as e:
            st['status'] = f"error: {e}"
            return
        if blocker:
            st['status'] = f"waiting: the fingerprints are to compute again ({refingerprint}), {blocker}"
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

    # EXPLORING: spend bundles (internal/spend-bundles.md): the saved spends fingerprinted again after
    # a new catalog or unroll, by the sb_refingerprint job in its own process
    sb_refingerprint_state = {'status': 'waiting for its first check', 'process': None, 'reason': None,
                              'checked_at': 0}

    def sb_refingerprint_round():
        st = sb_refingerprint_state
        if st['process'] is not None:
            code = st['process'].poll()
            if code is None:
                st['status'] = f"running ({st['reason']}), see {SB_REFINGERPRINT_LOG}"
                return
            st['status'] = (f"done at {time.strftime('%H:%M')} ({st['reason']})" if code == 0 else
                            f"did not run, see {SB_REFINGERPRINT_LOG}" if code == SB_REFINGERPRINT_WAITED else
                            f"error: exit {code}, see {SB_REFINGERPRINT_LOG}")
            st['process'] = None
        if time.time() - st['checked_at'] < TREE_INDEX_CHECK_EVERY:
            return
        st['checked_at'] = time.time()
        import sqlite3
        try:
            conn = sqlite3.connect(CONF.DB_SB, timeout=CONF.SQL_TIMEOUT)
            try:
                stamp = SCAN.fingerprint_stamp()  # the catalog on disk: the one the job will load
                reason = SCAN.sb_refingerprint_reason(conn, stamp)
                blocker = reason and SCAN.sb_refingerprint_blocker(conn, stamp)
            finally:
                conn.close()
        except Exception as e:
            st['status'] = f"error: {e}"
            return
        if reason is None:
            if not st['status'].startswith(('done', 'error')):
                st['status'] = f"up to date, checked at {time.strftime('%H:%M')}"
            return
        if blocker:
            st['status'] = f"waiting ({reason}): {blocker}"
            return
        SB_REFINGERPRINT_LOG.parent.mkdir(exist_ok=True)
        with open(SB_REFINGERPRINT_LOG, 'a') as out:
            out.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} started by the service: {reason}\n")
            out.flush()
            st['process'] = subprocess.Popen([sys.executable, '-m', 'src.LAUNCHtiller', 'sb_refingerprint'],
                                             stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
                                             preexec_fn=lambda: os.nice(10))
        st['reason'] = reason
        st['status'] = f"running ({reason}), see {SB_REFINGERPRINT_LOG}"
        print(f"sb_refingerprint started: {reason}", flush=True)

    # the puzzle cache: the classifications and the views of the unknown mods computed again when what
    # they depend on changed or new puzzles came, by the puzzle_cache job in its own process (pure
    # Python for seconds: out of this process and of roto, at a low priority)
    puzzle_cache_state = {'status': 'waiting for its first check', 'process': None, 'reason': None,
                          'checked_at': 0}

    def puzzle_cache_round():
        st = puzzle_cache_state
        if st['process'] is not None:
            code = st['process'].poll()
            if code is None:
                st['status'] = f"filling ({st['reason']})"
                return
            st['status'] = (f"filled at {time.strftime('%H:%M')} ({st['reason']})" if code == 0 else
                            f"did not run, see {PUZZLE_CACHE_LOG}" if code == SB_REFINGERPRINT_WAITED else
                            f"error: exit {code}, see {PUZZLE_CACHE_LOG}")
            st['process'] = None
        if time.time() - st['checked_at'] < PUZZLE_CACHE_CHECK_EVERY:
            return
        st['checked_at'] = time.time()
        try:
            entries, _ = SCAN.CATALOG.snapshot()
            reason = SCAN.puzzle_cache_reason(entries)
        except Exception as e:
            st['status'] = f"error: {e}"
            return
        if reason is None:
            if not st['status'].startswith(('filled', 'error')):
                st['status'] = f"up to date, checked at {time.strftime('%H:%M')}"
            return
        PUZZLE_CACHE_LOG.parent.mkdir(exist_ok=True)
        with open(PUZZLE_CACHE_LOG, 'a') as out:
            out.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} started by the service: {reason}\n")
            out.flush()
            st['process'] = subprocess.Popen([sys.executable, '-m', 'src.LAUNCHtiller', 'puzzle_cache'],
                                             stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
                                             preexec_fn=lambda: os.nice(10))
        st['reason'] = reason
        st['status'] = f"filling ({reason})"
        print(f"puzzle_cache started: {reason}", flush=True)

    # the puzzle catalog: what is to build or assemble (PUZ.check_catalog), checked without the network
    # every CONF.CATALOG_CHECK_EVERY, with the source repos every CONF.CATALOG_UPSTREAM_EVERY; it never
    # builds (a build changes files of the repo: the user starts it, from the services screen)
    previous = PUZ.read_catalog_status() or {}
    catalog_state = {'status': PUZ.catalog_summary(previous) if previous else 'waiting for its first check',
                     'thread': None, 'checked_at': 0, 'upstream_at': previous.get('upstream_at') or 0}

    def catalog_check(upstream: bool):
        try:
            catalog_state['status'] = PUZ.catalog_summary(PUZ.check_catalog(upstream))
        except Exception as e:
            catalog_state['status'] = f"error: {e}"

    def catalog_round():
        st = catalog_state
        if st['thread'] is not None and st['thread'].is_alive():
            return
        upstream = online_enabled and (time.time() - st['upstream_at'] > CONF.CATALOG_UPSTREAM_EVERY)
        if not upstream and time.time() - st['checked_at'] < CONF.CATALOG_CHECK_EVERY:
            return
        st['checked_at'] = time.time()
        if upstream:
            st['upstream_at'] = time.time()
        st['thread'] = threading.Thread(target=catalog_check, args=(upstream,), daemon=True, name='catalog check')
        st['thread'].start()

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
        try:
            node_scout.round()
        except Exception as e:
            node_scout.status = f"error: {e}"
        tree_index_round()
        sb_refingerprint_round()
        puzzle_cache_round()
        catalog_round()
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

    node_scout.terminate()  # it leaves its nodes while the others stop
    if events is not None:
        events.stop()
    splash_offers.stop()
    SERVICES.SPLASH_MANAGER.stop()  # only the Splash this service started
    node_scout.stop()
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

    p = jobs.add_parser('tree_index', help='the trees, the code index and the matches, in the puzzles DB')
    p.add_argument('--db', help='default: db/DBiller_puzzles.db')
    p.set_defaults(run=tree_index)

    p = jobs.add_parser('sb_solutions', help='the solutions of the trimmed spend bundles, back from the node')
    p.add_argument('--db', help='default: db/DBiller_spend_bundles.db')
    p.set_defaults(run=sb_solutions)

    p = jobs.add_parser('sb_refingerprint', help='the saved spend bundles fingerprinted again with this catalog')
    p.add_argument('--db', help='default: db/DBiller_spend_bundles.db')
    p.set_defaults(run=sb_refingerprint)

    p = jobs.add_parser('puzzle_cache', help='the classifications and the unknown mod views, in the puzzle cache')
    p.set_defaults(run=puzzle_cache)

    p = jobs.add_parser('recount_live', help='count the heights of the live scanner again from the node')
    p.add_argument('db')
    p.add_argument('--from', dest='start', type=int, help='default: the first height of the live scanner')
    p.add_argument('--to', dest='end', type=int, help='heights [START, END); default: up to its last height')
    p.add_argument('--workers', type=int, default=12)
    p.add_argument('--write', action='store_true', help='save; without it, only compare the DB with the node')
    p.set_defaults(run=recount_live)

    p = jobs.add_parser('scout', help='which nodes of the network are up, and which hear the new blocks first')
    p.add_argument('--target', type=int, default=100, help='nodes timed at the same time')
    p.add_argument('--round', type=float, default=60, help='minutes of a round')
    p.add_argument('--every', type=float, default=300, help='minutes from the start of a round to the next, 0: no pause')
    p.add_argument('--once', action='store_true', help='one round, then stop')
    p.add_argument('--service', type=int, help='the pid of the service that starts it: the scout stops when it is gone')
    p.set_defaults(run=scout)

    p = jobs.add_parser('ip_areas', help='where the IP addresses are, for the node map, from the table of db-ip.com')
    p.add_argument('csv', help='dbip-city-lite-YYYY-MM.csv.gz')
    p.set_defaults(run=ip_areas)

    p = jobs.add_parser('memory_report', help='what the service (or a roto) holds in memory, and why')
    p.add_argument('--pid', type=int, help='a roto; default: the service')
    p.set_defaults(run=memory_report)

    p = jobs.add_parser('services', help='follow the chain while roto is closed (a systemd user service)')
    p.add_argument('--unit', action='store_true', help='print the systemd user unit of this checkout')
    p.set_defaults(run=services)

    a = ap.parse_args()
    a.run(a)


if __name__ == '__main__':
    main()
