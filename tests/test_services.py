"""The services (EXPLORING: services, internal/services.md): owner locks, events, the event
socket, the block wake, the daemon reconnection. Everything on temporary files, never db/"""
import json
import os
import socket
import threading
import time
from types import SimpleNamespace

import pytest

import src.CONFtiller as CONF
import src.PRICEtiller as PRICE
import src.SCANtiller as SCAN
import src.SERVICEStiller as SERVICES
import src.UTILStiller as UTILS
import src.WDBtiller as WDB


# --- owner locks ---------------------------------------------------------------------------------

def test_owner_lock_one_owner_and_its_pid(tmp_path):
    first = UTILS.OwnerLock('job', tmp_path)
    second = UTILS.OwnerLock('job', tmp_path)  # another open file: as another process for flock
    assert first.take()
    assert first.take()  # still the owner
    assert not second.take()
    assert second.owner() == f'another roto (pid {os.getpid()})'
    first.file.close()  # what the end of the process does
    first.file = None
    assert second.take()


def test_owner_lock_names_the_service_and_keeps_the_pid_when_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(UTILS, 'PROCESS_ROLE', 'services')
    owner = UTILS.OwnerLock('job', tmp_path)
    assert owner.take()
    other = UTILS.OwnerLock('job', tmp_path)
    assert not other.take()
    assert not other.take()  # a refused take does not empty the file (it is not opened with 'w')
    assert other.owner() == f'the service (pid {os.getpid()})'


def test_owner_lock_of_an_older_roto_without_pid(tmp_path):
    (tmp_path / 'live_scan.lock').write_text('')
    assert UTILS.OwnerLock('live_scan', tmp_path).owner() == 'another roto'


def test_owner_status_reads_the_service_status(tmp_path, monkeypatch):
    monkeypatch.setattr(UTILS, 'PROCESS_ROLE', 'services')
    monkeypatch.setattr(CONF, 'SERVICES_STATUS', tmp_path / 'services_status.json')
    owner = UTILS.OwnerLock('price_live_scan', tmp_path)
    assert owner.take()
    other = UTILS.OwnerLock('price_live_scan', tmp_path)
    who = f'the service (pid {os.getpid()})'
    assert other.owner_status() == who  # no status file yet
    UTILS.write_json_atomic(CONF.SERVICES_STATUS, dict(pid=os.getpid(), at=time.time(),
                                                       jobs={'price_live_scan': 'up to date at 9,600,000'}))
    assert other.owner_status() == f'{who}: up to date at 9,600,000'
    UTILS.write_json_atomic(CONF.SERVICES_STATUS, dict(pid=os.getpid(), at=time.time() - 60,
                                                       jobs={'price_live_scan': 'old'}))
    assert other.owner_status() == who  # too old: the service may be gone


# --- events --------------------------------------------------------------------------------------

def test_events_saved_in_order_read_after_an_id_and_trimmed(tmp_path):
    db = tmp_path / 'events.db'
    assert WDB.last_event_id(db) == 0
    last = WDB.add_events([('trade', 10, {'a': 1}), ('cat_minted', 11, {'b': 2})], db)
    assert last == 2
    assert [(e['id'], e['type'], e['height'], e['data']) for e in WDB.events_after(0, db_path=db)] == [
        (1, 'trade', 10, {'a': 1}), (2, 'cat_minted', 11, {'b': 2})]
    assert [e['id'] for e in WDB.events_after(1, db_path=db)] == [2]
    with pytest.raises(ValueError):
        WDB.add_events([('not_a_type', 1, {})], db)
    assert WDB.trim_events(keep_days=0, db_path=db) == 2
    assert WDB.events_after(0, db_path=db) == []
    assert WDB.last_event_id(db) == 2  # ids go on after a trim (AUTOINCREMENT)


def test_row_events_new_and_reverted():
    def data_of(row):
        return row[0], {'v': row[1]}
    events = WDB.row_events('trade', old_rows=[(5, 'a'), (6, 'b')], new_rows=[(6, 'b'), (7, 'c')], data_of=data_of)
    assert events == [('reverted', 5, {'v': 'a', 'of': 'trade'}), ('trade', 7, {'v': 'c'})]


def test_price_live_events_only_near_the_tip(tmp_path):
    conn = PRICE.connect(tmp_path / 'prices.db')
    old = (100, 1, 'offer', None, 'cat1', 'xch', 5, 10, None)
    gone = (101, 1, 'offer', None, 'cat2', 'xch', 5, 10, None)
    conn.executemany("INSERT INTO trades VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [old, gone])
    conn.commit()

    def trade(height, base):
        return dict(height=height, timestamp=1, venue='offer', pool=None, kind='trade',
                    flows={base: 5, 'xch': -10})
    tip = 101 + CONF.EVENT_HEIGHTS - 1  # 100 is just out of the last heights, 101 in
    part = dict(start=90, end=tip + 1, trades=[trade(100, 'cat1'), trade(102, 'cat3'), trade(80, 'cat9')])
    events = PRICE.live_events(conn, part, tip)
    assert [(k, h, d.get('base'), d.get('of')) for k, h, d in events] == [
        ('reverted', 101, 'cat2', 'trade'), ('trade', 102, 'cat3', None)]
    # a catch-up far from the tip sends nothing
    assert PRICE.live_events(conn, dict(start=0, end=50, trades=[trade(10, 'cat4')]), tip) == []
    # a node that brought many blocks at once: still events (more than the 32 heights read again)
    assert [k for k, _, _ in PRICE.live_events(conn, dict(start=150, end=tip + 1, trades=[trade(160, 'cat5')]), tip)] == ['trade']
    conn.close()


def test_tail_live_events_new_run_and_new_cat(tmp_path):
    conn = SCAN.tail_connect(tmp_path / 'tails.db')
    conn.execute("INSERT INTO tails VALUES (2, 'known', 'fp', x'00')")
    conn.commit()

    def run(asset, coin):
        return dict(cat_version=2, asset_id=asset, coin_id=coin, amount=1000, extra_delta=0, eve=True,
                    hidden_puzzle_hash=None)
    tip = 200
    part = dict(start=195, end=201, runs=[(199, run('known', 'c1')), (200, run('new', 'c2'))],
                tails={(2, 'known'): ('fp', b'\x00'), (2, 'new'): ('fp2', b'\x01')})
    events = SCAN.tail_live_events(conn, part, tip)
    assert [(k, h, d['asset_id']) for k, h, d in events] == [
        ('tail_run', 199, 'known'), ('tail_run', 200, 'new'), ('cat_minted', 200, 'new')]
    SCAN.tail_save(conn, part, scanned=False)
    assert SCAN.tail_live_events(conn, part, tip) == []  # read again: nothing new
    conn.close()


# --- the event socket ----------------------------------------------------------------------------

def read_line(f):
    return json.loads(f.readline())


def test_event_server_replays_after_an_id_then_pushes(tmp_path):
    db = tmp_path / 'events.db'
    WDB.add_events([('trade', 1, {'n': 1}), ('trade', 2, {'n': 2})], db)
    server = SERVICES.EventServer(port=0, db_path=db)
    server.POLL = 0.05
    host, port = server.start()
    try:
        with socket.create_connection((host, port), timeout=5) as s:
            f = s.makefile('rwb')
            f.write(b'{"after": 1}\n')
            f.flush()
            assert read_line(f) == {'type': 'hello', 'after': 1}
            assert read_line(f)['data'] == {'n': 2}
            WDB.add_events([('cat_minted', 3, {'n': 3})], db)
            event = read_line(f)
            assert (event['id'], event['type'], event['data']) == (3, 'cat_minted', {'n': 3})

        with socket.create_connection((host, port), timeout=5) as s:  # no first line: only new events
            f = s.makefile('rwb')
            assert read_line(f) == {'type': 'hello', 'after': 3}
    finally:
        server.stop()


# --- the block wake and the daemon reconnection --------------------------------------------------

def test_wake_on_block_wakes_now_and_again(monkeypatch):
    monkeypatch.setattr(SCAN, 'BLOCK_WAKE_AGAIN', 0.05)

    class Scanner:
        def __init__(self):
            self.wake = threading.Event()
    scanners = [Scanner(), Scanner()]
    SCAN.wake_on_block(scanners)({'command': 'block'})
    assert all(s.wake.is_set() for s in scanners)
    for s in scanners:
        s.wake.clear()
    time.sleep(0.2)
    assert all(s.wake.is_set() for s in scanners)


def test_wake_on_the_state_only_when_the_peak_moves(monkeypatch):
    monkeypatch.setattr(SCAN, 'BLOCK_WAKE_AGAIN', 60)  # the second wake is not part of this test

    class Scanner:
        def __init__(self):
            self.wake = threading.Event()
    scanner = Scanner()
    wake = SCAN.wake_on_block([scanner])

    def state(height):
        return {'command': 'get_blockchain_state', 'data': {'blockchain_state': {'peak': {'height': height}}}}
    wake(state(100))
    assert scanner.wake.is_set()
    scanner.wake.clear()
    wake(state(100))  # the same peak again: nothing new
    assert not scanner.wake.is_set()
    wake(state(101))
    assert scanner.wake.is_set()
    scanner.wake.clear()
    wake({'command': 'get_blockchain_state', 'data': {'blockchain_state': None}})  # no state: nothing
    assert not scanner.wake.is_set()


def test_daemon_client_connects_again_after_a_failure(monkeypatch):
    attempts = []
    stop = threading.Event()

    async def fail(self):
        attempts.append(time.time())
        if len(attempts) >= 3:
            stop.set()
        raise ConnectionRefusedError('daemon not up')

    monkeypatch.setattr(SERVICES.DaemonWebSocketClient, '__init__', lambda self, d: setattr(self, 'ws', None))
    monkeypatch.setattr(SERVICES.DaemonWebSocketClient, '__aenter__', fail)
    monkeypatch.setattr(SERVICES.DaemonWebSocketClient, 'RECONNECT_FIRST', 0.01)
    monkeypatch.setattr(SERVICES.DaemonWebSocketClient, 'RECONNECT_MAX', 0.04)
    dispatcher = SERVICES.SocketDispatcher()
    thread = threading.Thread(target=SERVICES.DaemonWebSocketClient.create_and_run_client, args=(dispatcher, stop))
    thread.start()
    thread.join(5)
    assert not thread.is_alive()
    assert len(attempts) == 3
    assert not dispatcher.connected
    assert dispatcher.connection_error == 'daemon not up'


def test_dispatcher_logs_a_failing_callback(monkeypatch):
    logged = []
    monkeypatch.setattr(SERVICES, 'logging', lambda logger, level, text: logged.append((level, text)))
    monkeypatch.setattr(SERVICES.UTILS, 'logging_traceback', lambda name: None)
    done = threading.Event()

    def broken(_data):
        done.set()
        raise RuntimeError('boom')
    dispatcher = SERVICES.SocketDispatcher()
    dispatcher.subscribe(SERVICES.TYPES.DaemonEvent.NEW_BLOCK, broken)
    dispatcher.dispatch({'command': 'block'})
    assert done.wait(2)
    for _ in range(50):
        if logged:
            break
        time.sleep(0.02)
    assert logged and logged[0][0] == 'ERROR' and 'boom' in logged[0][1]


def test_receive_messages_dispatches_and_notes_the_time():
    import asyncio

    class FakeWs:
        def __init__(self, messages):
            self.messages = list(messages)

        def __aiter__(self):
            return self

        async def __anext__(self):
            if not self.messages:
                raise StopAsyncIteration
            return self.messages.pop(0)

    got = threading.Event()
    dispatcher = SERVICES.SocketDispatcher()
    dispatcher.subscribe(SERVICES.TYPES.DaemonEvent.NEW_BLOCK, lambda data: got.set())
    client = SERVICES.DaemonWebSocketClient.__new__(SERVICES.DaemonWebSocketClient)
    client.socket_dispatcher = dispatcher
    client.ws = FakeWs([json.dumps({'command': 'block', 'data': {}})])
    asyncio.run(client.receive_messages())
    assert got.wait(2)
    assert dispatcher.last_message_at is not None


def test_the_service_log_ignores_the_flips_of_a_job_at_work():
    import src.LAUNCHtiller as LAUNCH
    kind = LAUNCH.services_status_kind
    assert kind('scanning blocks 1-2 of 3') == kind('up to date at 9,630,031') == kind('updated at 10:30:01')
    assert kind('scanned by another roto (pid 1)') == kind('scanned by another roto (pid 22)')
    assert kind('error: boom') != kind('up to date at 1')


def test_the_chain_scanner_sends_a_reorg_event(tmp_path, monkeypatch):
    import sqlite3
    node = sqlite3.connect(':memory:')
    node.execute("CREATE TABLE full_blocks (height INTEGER, header_hash BLOB, in_main_chain INTEGER)")
    # the scanner counted 98-100 with blocks a; the node's main chain changed from 99
    node.executemany("INSERT INTO full_blocks VALUES (?, ?, 1)",
                     [(98, b'\xa8'), (99, b'\xb9'), (100, b'\xb0'), (101, b'\xb1')])

    class Node:  # the scanner closes its connection: keep the one of the test open
        def execute(self, *a):
            return node.execute(*a)

        def close(self):
            pass

    class Catalog:
        reset_count = 0
        rolled_back = None

        def scan_state(self):
            return {SCAN.LIVE_SCAN_JOB: dict(start_height=90, last_height=100)}

        def live_block_hashes(self, since):
            return {h: v for h, v in {98: b'\xa8', 99: b'\xa9', 100: b'\xa0'}.items() if h >= since}

        def rollback_live(self, fork, after, reset_count):
            self.rolled_back = (fork, after)
            return True

        def add_scan_result(self, *a):
            return True

    events = []
    monkeypatch.setattr(SCAN, 'node_connection', lambda: Node())
    monkeypatch.setattr(SCAN, 'chain_tip', lambda conn: 101)
    monkeypatch.setattr(SCAN, 'scan_heights', lambda *a: None)
    monkeypatch.setattr(SCAN.WDB, 'add_events', lambda e, *a: events.extend(e))
    scanner = SCAN.ChainPuzzleScanner(Catalog(), 1)
    scanner.owner_lock = UTILS.OwnerLock('live_scan', tmp_path)
    monkeypatch.setattr(scanner, 'fill_reveals', lambda conn: None)  # tests/test_revealed_puzzles.py
    scanner.scan()
    assert scanner.catalog.rolled_back == (99, 100)
    assert events == [('reorg', 99, dict(fork_height=99, depth=2, old_tip=100, new_tip=101,
                                         old_hash='a9', new_hash='b9'))]


# --- the service seen from roto, Splash in the service -------------------------------------------

def test_owner_lock_held_does_not_take_it(tmp_path):
    probe = UTILS.OwnerLock('services', tmp_path)
    assert not probe.held()  # no file yet
    owner = UTILS.OwnerLock('services', tmp_path)
    assert owner.take()
    assert probe.held()
    assert probe.file is None  # the probe did not become the owner
    assert probe.owner_pid() == os.getpid()
    owner.file.close()
    owner.file = None
    assert not probe.held()


def test_roto_starts_the_service_once_and_stops_only_its_own(tmp_path, monkeypatch):
    import subprocess
    import sys
    real_popen = subprocess.Popen

    def fake_popen(args, **kw):  # a process that sleeps in place of the service
        assert args[1:] == ['-m', 'src.LAUNCHtiller', 'services'] and kw['start_new_session']
        return real_popen([sys.executable, '-c', 'import time; time.sleep(30)'], **kw)
    monkeypatch.setattr(SERVICES.subprocess, 'Popen', fake_popen)
    monkeypatch.setattr(SERVICES, 'SERVICE_LOG', tmp_path / 'services.log')
    monkeypatch.setattr(SERVICES.CONF, 'SERVICES_STATUS', str(tmp_path / 'services_status.json'))
    service = SERVICES.ServiceProcess()
    service.lock = UTILS.OwnerLock('services', tmp_path)
    assert not service.started_here()
    assert not service.stop_started()  # nothing started: nothing stopped

    pid = service.ensure()
    assert pid and service.started_here()
    assert service.stop_started()
    assert not service.started_here()

    other = UTILS.OwnerLock('services', tmp_path)  # a service started by someone else
    assert other.take()
    roto = SERVICES.ServiceProcess()
    roto.lock = UTILS.OwnerLock('services', tmp_path)
    assert roto.ensure() is None  # it runs: not started again
    assert not roto.started_here() and not roto.stop_started()


def _service_holding_the_lock(tmp_path, started_by_roto):
    """A process that holds db/services.lock like a service, and writes its status file"""
    import subprocess
    import sys
    code = f"""
import fcntl, json, os, time
f = open({str(tmp_path / 'services.lock')!r}, 'a+')
fcntl.flock(f, fcntl.LOCK_EX)
f.truncate(0); f.write(f'{{os.getpid()}} services'); f.flush()
json.dump(dict(pid=os.getpid(), at=time.time(), jobs={{}}, started_by_roto={started_by_roto}),
          open({str(tmp_path / 'services_status.json')!r}, 'w'))
open({str(tmp_path / 'ready')!r}, 'w').close()
time.sleep(30)
"""
    process = subprocess.Popen([sys.executable, '-c', code])
    end = time.time() + 10
    while not (tmp_path / 'ready').exists() and time.time() < end:
        time.sleep(0.05)
    return process


def test_quit_stops_a_service_an_earlier_roto_started(tmp_path, monkeypatch):
    # roto crashed or was closed, the service it started goes on: the next roto can stop it
    monkeypatch.setattr(SERVICES.CONF, 'SERVICES_STATUS', str(tmp_path / 'services_status.json'))
    process = _service_holding_the_lock(tmp_path, True)
    try:
        roto = SERVICES.ServiceProcess()
        roto.lock = UTILS.OwnerLock('services', tmp_path)
        assert not roto.started_here()
        assert roto.roto_started_pid() == process.pid
        assert roto.stop_started()
        assert process.wait(5) == -15  # SIGTERM
        assert roto.roto_started_pid() is None and not roto.running()
    finally:
        process.kill()


def test_quit_never_stops_a_service_started_by_systemd_or_by_hand(tmp_path, monkeypatch):
    monkeypatch.setattr(SERVICES.CONF, 'SERVICES_STATUS', str(tmp_path / 'services_status.json'))
    process = _service_holding_the_lock(tmp_path, False)
    try:
        roto = SERVICES.ServiceProcess()
        roto.lock = UTILS.OwnerLock('services', tmp_path)
        assert roto.running() and roto.roto_started_pid() is None
        assert not roto.stop_started() and process.poll() is None
    finally:
        process.kill()


def test_started_by_roto_reads_the_environment(monkeypatch):
    monkeypatch.delenv(SERVICES.STARTED_BY_ROTO, raising=False)
    assert not SERVICES.started_by_roto()
    monkeypatch.setenv(SERVICES.STARTED_BY_ROTO, '1')
    assert SERVICES.started_by_roto()


def test_splash_install_reports_its_steps_and_the_download(tmp_path, monkeypatch):
    import hashlib
    import io
    body = b'x' * 600_000
    release = dict(tag_name='v1', assets=[dict(
        name='splash-linux-amd64', size=len(body), browser_download_url='https://example/bin',
        digest='sha256:' + hashlib.sha256(body).hexdigest())])

    class Response(io.BytesIO):
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(request, timeout=None):
        url = request.full_url
        return Response(json.dumps(release).encode() if url == SERVICES.SPLASH_RELEASE_API else body)
    monkeypatch.setattr(SERVICES.urllib.request, 'urlopen', urlopen)
    manager = SERVICES.SplashManager(install_dir=tmp_path / 'splash')
    manager.binary_name = 'splash-linux-amd64'
    monkeypatch.setattr(manager, 'version', lambda path: 'splash 1')
    seen = []
    assert manager.install(lambda step, done, total: seen.append((step, done, total))) == \
        tmp_path / 'splash' / 'splash-linux-amd64'
    steps = [s for s, _, _ in seen]
    assert steps[0] == 'finding the latest release' and steps[-2:] == ['checking the SHA-256', 'installing']
    downloads = [(d, t) for s, d, t in seen if s == 'downloading']
    assert downloads[0] == (0, len(body)) and downloads[-1] == (len(body), len(body)) and len(downloads) > 2


def test_install_progress_text_and_bar():
    import src.SCREENStiller as SCREENS
    assert SCREENS._install_progress_text('installing', None, None) == 'installing...'
    assert SCREENS._install_progress_text('downloading', 2_500_000, 10_000_000) == \
        'downloading: 2.5 of 10.0 MB'
    assert SCREENS._install_progress_text('downloading', 2_500_000, None) == 'downloading: 2.5 MB'
    assert SCREENS._progress_bar(1, 4, 8) == '██░░░░░░  25%'


def test_enter_on_a_screen_with_nothing_to_enter_does_nothing():
    import src.TYPEStiller as TYPES

    class State:
        scopes = {}
        lock = None
    scope = TYPES.Scope('install Splash', None, State())
    scope.exec_child(None)  # it raised TypeError: roto quit on enter in the install screen


def test_splash_job_waits_for_the_user_then_starts_and_retries(tmp_path, monkeypatch):
    monkeypatch.setattr(SERVICES.WDB, 'splash_offer_count', lambda *a: 12)
    settings = {}
    monkeypatch.setattr(SERVICES.CONF, 'load_setting', lambda name, default=None: settings.get(name, default))

    class Manager:
        process = None
        process_binary = None
        binary = None
        starts = 0
        fail = False
        outside = []
        hook_url = 'http://127.0.0.1:58445/offers'

        def start_receiver(self):
            return 58445

        def outside_processes(self):
            return self.outside

        def find_binary(self):  # as SplashManager: only a file that is there
            return self.binary if self.binary is not None and self.binary.exists() else None

        def is_running(self):
            return self.process is not None

        def start(self):
            self.starts += 1
            if self.fail:
                raise RuntimeError('no peers')
            self.process = type('P', (), {'pid': 77})()
            self.process_binary = self.binary
            return 77

        def stop_process(self):
            self.process = self.process_binary = None

    m = Manager()
    job = SERVICES.SplashJob(m)
    m.binary = tmp_path / 'splash'
    m.binary.write_text('x')
    job.round()
    assert job.status.startswith('waiting') and m.starts == 0  # installed, but the user did not agree
    settings[SERVICES.SPLASH_AUTOSTART] = True
    m.fail = True
    job.round()
    assert job.status == 'error: no peers' and m.starts == 1
    job.round()
    assert m.starts == 1  # it waits RETRY seconds before the next start
    job.failed_at = 0
    m.fail = False
    job.round()
    assert job.status == 'running (pid 77) | 12 saved offers' and m.starts == 2
    m.binary.unlink()  # uninstalled from the Splash menu: stopped
    job.round()
    assert m.process is None and job.status.startswith('not installed')


def test_splash_job_uses_a_splash_outside_roto_or_runs_its_own_beside_it(tmp_path, monkeypatch):
    monkeypatch.setattr(SERVICES.WDB, 'splash_offer_count', lambda *a: 3)
    monkeypatch.setattr(SERVICES.CONF, 'load_setting', lambda name, default=None: default)  # never agreed
    manager = SERVICES.SplashManager(install_dir=tmp_path, db_path=tmp_path / 'offers.db', config_dir=tmp_path,
                                     hook_port=0)
    started = []
    monkeypatch.setattr(manager, 'start', lambda: started.append(1) or 88)
    monkeypatch.setattr(manager, 'find_binary', lambda: tmp_path / 'splash')
    job = SERVICES.SplashJob(manager)
    try:
        manager.start_receiver()
        monkeypatch.setattr(manager, 'outside_processes', lambda: [dict(pid=500, hook=manager.hook_url)])
        job.round()
        assert job.status.startswith("using the Splash outside roto (pid 500)") and not started
        monkeypatch.setattr(manager, 'outside_processes', lambda: [dict(pid=501, hook='http://other/app')])
        job.round()
        assert started == [1]  # it posts elsewhere: roto runs its own, without the user's agreement
        assert job.status.endswith('beside the Splash outside roto (pid 501)')
        monkeypatch.setattr(manager, 'outside_processes', lambda: [])
        job2 = SERVICES.SplashJob(manager)
        job2.round()
        assert job2.status.startswith('waiting')  # no trace of Splash: the user decides
    finally:
        manager.stop()


def test_outside_splash_processes_from_proc(tmp_path):
    def proc(pid, *args):
        (tmp_path / str(pid)).mkdir()
        (tmp_path / str(pid) / 'cmdline').write_bytes(b'\0'.join(a.encode() for a in args) + b'\0')
    proc(10, '/usr/bin/splash', '--offer-hook', 'http://127.0.0.1:58445/offers')
    proc(11, '/home/u/.local/share/rototiller/splash/splash-linux-amd64', '--offer-hook=http://x/y')
    proc(12, 'splash', '--identity-file', 'id.json')
    proc(13, 'python3', '/tmp/fakebin/splash')
    proc(14, 'python3', '-m', 'src.LAUNCHtiller', 'services')  # not Splash
    proc(15, '/usr/bin/splashy')  # not Splash
    proc(1, '/sbin/init', 'splash')  # the boot option of the kernel, not Splash (seen 2026-11-27)
    (tmp_path / 'self').mkdir()
    found = SERVICES.outside_splash_processes(tmp_path, exclude={12})
    assert found == [dict(pid=10, hook='http://127.0.0.1:58445/offers'), dict(pid=11, hook='http://x/y'),
                     dict(pid=13, hook=None)]
    assert SERVICES.outside_splash_processes(tmp_path / 'missing') == []


def test_the_offer_hook_listens_without_a_splash_of_roto(tmp_path):
    import urllib.request
    manager = SERVICES.SplashManager(install_dir=tmp_path, db_path=tmp_path / 'offers.db', config_dir=tmp_path,
                                     hook_port=0)
    try:
        port = manager.start_receiver()
        assert manager.start_receiver() == port  # once
        assert manager.hook_url == f"http://127.0.0.1:{port}/offers"
        body = json.dumps({'offer': 'offer1outside'}).encode()
        with urllib.request.urlopen(urllib.request.Request(manager.hook_url, data=body), timeout=3) as r:
            assert r.status == 204
        assert WDB.splash_offer_count(tmp_path / 'offers.db') == 1
    finally:
        manager.stop()


def test_exit_now_ends_at_once_with_daemon_threads(tmp_path):
    import subprocess
    import sys
    code = ("import threading, time\n"
            "import src.UTILStiller as U\n"
            "threading.Thread(target=lambda: time.sleep(60), daemon=True).start()\n"
            "U.exit_now(3)\n")
    started = time.time()
    result = subprocess.run([sys.executable, '-c', code], cwd=os.getcwd(), capture_output=True, timeout=60)
    assert result.returncode == 3
    assert time.time() - started < 30


def test_the_worker_of_a_pool_ends_with_its_process():
    import subprocess
    import sys
    code = ("import multiprocessing as mp, os\n"
            "from concurrent.futures import ProcessPoolExecutor\n"
            "import src.UTILStiller as U\n"
            "if __name__ == '__main__':\n"
            "    pool = ProcessPoolExecutor(1, mp_context=mp.get_context('spawn'),\n"
            "                               initializer=U.end_with_parent, initargs=(os.getpid(),))\n"
            "    print(pool.submit(os.getpid).result(), flush=True)\n"
            "    U.exit_now(0)\n")
    result = subprocess.run([sys.executable, '-c', code], cwd=os.getcwd(), stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=60)
    worker, end = int(result.stdout), time.time() + 10
    while os.path.exists(f'/proc/{worker}'):  # it would wait forever for the next piece of work
        assert time.time() < end
        time.sleep(0.1)


# --- the services screen and the catalog check -----------------------------------------------------

def test_a_job_runs_where_its_status_says():
    import src.SCREENStiller as SCREENS
    assert SCREENS.service_job_place('up to date at 9,665,959', 42) == 'service'
    assert SCREENS.service_job_place('scanned by another roto (pid 7)', 42, own_pid=8) == 'roto 7'
    assert SCREENS.service_job_place('recorded by roto (pid 8)', 42, own_pid=8) == 'this roto'


def test_the_overview_has_every_job_of_the_service_and_the_ones_of_roto():
    import src.SCREENStiller as SCREENS
    service = {'pid': 42, 'at': 1_000, 'jobs': {'live_scan': 'up to date', 'catalog': '8 sources to build'}}
    rows = SCREENS.services_overview_rows(service, [['CAT names', 'this roto', 'up to date']], now=1_010)
    assert ['live puzzle scanner', 'service', 'up to date'] in rows
    assert ['catalog check', 'service', '8 sources to build'] in rows
    assert rows[-1] == ['CAT names', 'this roto', 'up to date']
    gone = SCREENS.services_overview_rows(service, [], now=1_000 + SCREENS.SERVICE_STATUS_FRESH + 1)
    assert len(gone) == len(SCREENS.SERVICE_JOB_LABELS) and all(r[2] == 'no service running' for r in gone)


def test_the_catalog_says_what_to_build_and_assemble():
    import src.PUZZLEtiller as PUZ
    import src.SCREENStiller as SCREENS
    status = {'sources': [{'name': 'b', 'state': 'built', 'repo': 'b'},
                          {'name': 'z', 'state': 'new commits upstream', 'repo': 'z'},
                          {'name': 'a', 'state': 'entry or engine changed', 'repo': 'a'}],
              'assemble': None, 'checked_at': 1}
    assert PUZ.catalog_to_build(status) == ['z', 'a']
    assert PUZ.catalog_summary(status) == '2 sources to build'
    assert [r[0] for r in SCREENS.catalog_source_rows(status)] == ['a', 'z', 'b']  # to build first
    status = dict(status, sources=[{'name': 'b', 'state': 'built'}], assemble='new builds: b')
    assert PUZ.catalog_summary(status) == 'to assemble: new builds: b'
    assert PUZ.catalog_summary(None) == 'not checked yet'


def test_an_offline_check_keeps_the_upstream_state_while_the_build_is_the_same(tmp_path, monkeypatch):
    import json
    import subprocess
    import src.CONFtiller as CONF
    import src.PUZZLEtiller as PUZ
    monkeypatch.setattr(CONF, 'CATALOG_STATUS', tmp_path / 'catalog_status.json')
    (tmp_path / 'catalog_status.json').write_text(json.dumps({'upstream_at': 5, 'sources': [
        {'name': 'a', 'state': 'new commits upstream', 'build': 'x'},
        {'name': 'b', 'state': 'new commits upstream', 'build': 'old'}]}))
    offline = {'sources': [{'name': 'a', 'state': 'built', 'build': 'x'}, {'name': 'b', 'state': 'built', 'build': 'new'}],
               'assemble': None, 'checked_at': 9}
    monkeypatch.setattr(subprocess, 'run', lambda *a, **k: subprocess.CompletedProcess(a, 0, json.dumps(offline), ''))
    status = PUZ.check_catalog(upstream=False)
    assert [s['state'] for s in status['sources']] == ['new commits upstream', 'built']  # b was built since
    assert status['upstream_at'] == 5


def test_needs_first_start_setup(tmp_path, monkeypatch):
    settings = tmp_path / 'settings.json'
    monkeypatch.setattr(CONF, 'SETTINGS_FILE', settings)
    # brand-new empty folder: needs setup
    assert SERVICES.needs_first_start_setup(db_folder=tmp_path, settings_file=settings) is True
    # existing service DB: does not interrupt startup
    (tmp_path / 'DBiller_puzzles.db').write_text('')
    assert SERVICES.needs_first_start_setup(db_folder=tmp_path, settings_file=settings) is False
    (tmp_path / 'DBiller_puzzles.db').unlink()
    # existing settings.json: does not interrupt startup
    settings.write_text('{}')
    assert SERVICES.needs_first_start_setup(db_folder=tmp_path, settings_file=settings) is False
    # explicit services_configured=True
    settings.unlink()
    monkeypatch.setattr(CONF, 'load_setting', lambda k, d=None: True if k == SERVICES.SERVICES_CONFIGURED else d)
    assert SERVICES.needs_first_start_setup(db_folder=tmp_path, settings_file=settings) is False


def test_splash_job_stops_running_splash_when_autostart_disabled(tmp_path, monkeypatch):
    settings = {SERVICES.SPLASH_AUTOSTART: True}
    monkeypatch.setattr(SERVICES.CONF, 'load_setting', lambda name, default=None: settings.get(name, default))
    monkeypatch.setattr(SERVICES.WDB, 'splash_offer_count', lambda *a: 5)

    class Manager:
        hook_url = 'http://127.0.0.1:58445/offers'
        process = type('P', (), {'pid': 99})()
        process_binary = tmp_path / 'splash'

        def start_receiver(self):
            return 58445

        def outside_processes(self):
            return []

        def is_running(self):
            return self.process is not None

        def find_binary(self):
            return self.process_binary

        def stop_process(self):
            self.process = self.process_binary = None

    m = Manager()
    m.process_binary.write_text('x')
    job = SERVICES.SplashJob(m)
    job.round()
    assert job.status.startswith('running (pid 99)')
    settings[SERVICES.SPLASH_AUTOSTART] = False
    job.round()
    assert m.process is None
    assert job.status.startswith('waiting')


def test_service_process_restart_and_stop_respect_ownership():
    svc = SERVICES.ServiceProcess()
    events = []
    svc.running = lambda: True
    svc.roto_started_pid = lambda: None  # started outside roto
    assert 'outside roto' in svc.stop_service()
    assert 'outside roto' in svc.restart()

    svc.roto_started_pid = lambda: 123
    svc.stop_started = lambda: events.append('stop') or True
    svc.ensure = lambda: events.append('start') or 456
    assert svc.restart() == 'service restarted (pid 456)'
    assert events == ['stop', 'start']


def test_catalog_job_stop_terminates_running_process(tmp_path):
    import subprocess
    import sys
    import src.PUZZLEtiller as PUZ

    job = PUZ.CatalogJob()
    job.process = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], start_new_session=True)
    assert job.running()
    assert job.stop() == 'catalog job stopped'
    assert not job.running()


def test_setup_toggle_service_dependencies():
    import src.SCREENStiller as SCREENS

    sel = {key: False for key, *_ in SCREENS.SETUP_SERVICES}
    # enabling Splash or Scout automatically enables background service
    sel = SCREENS.setup_toggle_service(sel, SERVICES.SPLASH_AUTOSTART)
    assert sel[SERVICES.SPLASH_AUTOSTART] is True
    assert sel[SERVICES.SERVICE_BACKGROUND] is True
    sel = SCREENS.setup_toggle_service(sel, 'scout_on')
    assert sel['scout_on'] is True
    assert sel[SERVICES.SERVICE_BACKGROUND] is True
    # disabling background service turns off Splash and Scout
    sel = SCREENS.setup_toggle_service(sel, SERVICES.SERVICE_BACKGROUND)
    assert sel[SERVICES.SERVICE_BACKGROUND] is False
    assert sel[SERVICES.SPLASH_AUTOSTART] is False
    assert sel['scout_on'] is False
    # sanity: all wizard entries have full tuple shapes
    assert len(SCREENS.SETUP_SERVICES) == 6
    assert len(SCREENS.SETUP_SCANS) == 3


def test_service_status_tag_classification():
    import src.SCREENStiller as SCREENS

    cases = [
        ('running (pid 77) | 12 saved offers', 'ok'),
        ('connected', 'ok'),
        ('up to date at 9,600,000', 'ok'),
        ('running since 12:00 (reason)', 'working'),
        ('running (new catalog)', 'working'),
        ('scanning block 123', 'working'),
        ('filling (new puzzles)', 'working'),
        ('2 sources to build', 'update'),
        ('to assemble: new builds: a', 'update'),
        ('to make again: new unknown mods', 'update'),
        ('waiting: start it in services, network services', 'off'),
        ('waiting: open the Splash screen to start it', 'off'),
        ('waiting (pid 9): the next round at 15:00', 'waiting'),
        ('not checked yet', 'waiting'),
        ('disabled in setup', 'off'),
        ('no service running', 'off'),
        ('not installed: install it in services, network services', 'off'),
        ('error: no peers', 'error'),
        ('not connected: starting', 'error'),
        ('did not run, see logs/x.log', 'error'),
    ]
    for status, expected in cases:
        assert SCREENS.service_status_tag(status) == expected, status


def test_puzzle_index_symbols_present():
    import src.SCREENStiller as SCREENS

    assert SCREENS.PUZZLE_INDEX_RELOAD > 0
    assert SCREENS.PUZZLE_INDEX_LEGEND == ['job', 'state', 'last run', 'result']
    assert callable(SCREENS.puzzle_index_rows)
    assert 'the service: puzzle cache' in SCREENS.INDEX_ROW_JOBS


def test_the_scanned_puzzles_are_loaded_with_the_live_scanners_off(monkeypatch):
    """all puzzles was empty when the user turned the live scanners off, with the puzzles in the DB"""
    import src.SCANtiller as SCAN
    calls = []
    monkeypatch.setattr(SERVICES, 'service_enabled', lambda key, default=True: False)
    monkeypatch.setattr(SCAN, 'CATALOG', SimpleNamespace(load=lambda: calls.append('load')))
    watcher = SimpleNamespace(thread=None)
    watcher.start = lambda: setattr(watcher, 'thread', 'started')
    monkeypatch.setattr(SCAN, 'CATALOG_WATCHER', watcher)
    monkeypatch.setattr(SCAN, 'start_scanners', lambda: calls.append('scanners'))
    monkeypatch.setattr(SERVICES.WDB.REORG_SCANNER, 'start', lambda: None)
    SERVICES.start_enabled_services()
    SCAN.open_catalog()  # once
    assert calls == ['load']
