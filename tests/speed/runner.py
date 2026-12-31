"""Measures the screens of roto: how long each takes to show its data and how much CPU it uses.

python -m tests.speed.runner [NAME ...] [--batch] [--json FILE] [--size 200x50] [--timeout S]

Each scenario (scenarios.py) runs in a new roto, in a terminal of its own, on a copy of db/: the
real databases are only read, for the copy. The locks of the service are held here, so the roto under
test does what one does while the service runs. The node must be running."""
import argparse
import fcntl
import json
import os
import pty
import resource
import shutil
import signal
import sqlite3
import struct
import subprocess
import sys
import termios
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# not in the repo: a folder synced with other computers (Syncthing) would send them the copy of db/. On the
# disk of the repo (btrfs, xfs) the copy shares its blocks
WORK = Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache') / 'rototiller_screen_speed'


MEMORY_LIMIT = 12 << 30  # bytes: a roto under test that asks for more gets a MemoryError, not all of the computer's


def lock_names() -> list:
    """The locks of the live jobs: the names in the code"""
    import re
    names = set()
    for path in (ROOT / 'src').glob('*.py'):
        text = path.read_text()
        names |= set(re.findall(r"self\.owner_lock = UTILS\.OwnerLock\('(\w+)'\)", text))
        names |= set(re.findall(r"^(?:LIVE_SCAN_LOCK|SERVICE_LOCK) = '(\w+)'", text, re.M))
        names |= set(re.findall(r"^OWNER_LOCK = UTILS\.OwnerLock\('(\w+)'\)", text, re.M))
    return sorted(names - {'cache_queue'})  # roto itself owns the cache of the addresses


def copy_file(source: Path, target: Path):
    subprocess.run(['cp', '--reflink=auto', str(source), str(target)], check=True)


def snapshot(target: Path):
    """A copy of db/ as it is now. An open read keeps the WAL of each database from starting again
    while its two files are copied"""
    target.mkdir(parents=True)
    for source in sorted((ROOT / 'db').iterdir()):
        if source.name.endswith(('.lock', '-wal', '-shm')) or 'compare' in source.name \
                or source.name in ('DBiller_trees.db', 'dev_reload.json', 'runtime'):
            continue
        if source.is_dir():
            subprocess.run(['cp', '-r', '--reflink=auto', str(source), str(target / source.name)], check=True)
        elif source.suffix == '.db':
            conn = sqlite3.connect(f'file:{source}?mode=ro', uri=True)
            conn.execute('begin')
            conn.execute('select count(*) from sqlite_master').fetchone()
            copy_file(source, target / source.name)
            wal = Path(f'{source}-wal')
            if wal.exists():
                copy_file(wal, target / wal.name)
            conn.close()
        else:
            copy_file(source, target / source.name)


class prepared:
    """The folder the rotos under test run in, one after the other: the code and the resources of the
    repo, one copy of db/ for all of them (it takes half a minute, most of it for the address cache).
    It is removed at the end. A first roto, not measured, does the work the copy left to do"""
    def __enter__(self) -> Path:
        shutil.rmtree(WORK, ignore_errors=True)
        snapshot(WORK / 'db')
        for name in ('resources', 'config.yaml'):  # the code: PYTHONPATH, the saved classifications depend on its path
            if (ROOT / name).exists():
                (WORK / name).symlink_to(ROOT / name)
        (WORK / 'logs').mkdir()
        # the classifications of the puzzles for the code as it is now: the service saves them
        subprocess.run([sys.executable, '-m', 'src.LAUNCHtiller', 'puzzle_cache'], cwd=WORK, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, env={**os.environ, 'PYTHONPATH': str(ROOT)})
        run({'name': 'warm up', 'open': 'screen', 'args': {'screen': 'screen_main_menu'}}, WORK)
        return WORK

    def __exit__(self, *_):
        shutil.rmtree(WORK, ignore_errors=True)


class without:
    """The databases a scenario starts without (`empty`), put back after it"""
    def __init__(self, folder: Path, names):
        self.db, self.aside, self.names = folder / 'db', folder / 'aside', list(names)
        if any('cached_blockchain' in name for name in names):
            self.names.append('user/address_watchlist.csv')  # its addresses would be built first

    def __enter__(self):
        self.aside.mkdir(exist_ok=True)
        for name in self.names:
            for path in self.db.glob(f'{name}*'):
                target = self.aside / path.relative_to(self.db)
                target.parent.mkdir(parents=True, exist_ok=True)
                path.rename(target)

    def __exit__(self, *_):
        for name in self.names:
            for path in self.db.glob(f'{name}*'):
                path.unlink()
        for path in sorted(self.aside.rglob('*')):
            if path.is_file():
                target = self.db / path.relative_to(self.aside)
                target.parent.mkdir(parents=True, exist_ok=True)
                path.rename(target)


def run(scenario: dict, folder: Path, size=(200, 50), timeout=90) -> dict:
    """One scenario in a new roto: what the probe measured. folder: of `prepared`"""
    with without(folder, scenario.get('empty', ())):
        return run_probe([scenario], folder, size, timeout)[0]


def run_batch(scenarios: list, folder: Path, size=(200, 50), timeout=90):
    """--batch: the scenarios in one roto, one after the other, a new roto only after one that failed; the
    ones that start without a database in a roto of their own, at the end. Yields the results of each roto"""
    left = [s for s in scenarios if not s.get('empty')]
    while left:
        results = run_probe(left, folder, size, timeout)
        left = left[len(results):]
        yield results
    for scenario in scenarios:
        if scenario.get('empty'):
            yield [run(scenario, folder, size, timeout)]


def run_probe(scenarios: list, folder: Path, size, timeout) -> list:
    """The scenarios in one new roto: their results, up to the first one that failed"""
    held = []
    runtime = folder / 'db' / 'runtime'  # where UTILS.OwnerLock has them
    runtime.mkdir(exist_ok=True)
    for name in lock_names():
        lock = open(runtime / f'{name}.lock', 'w')
        fcntl.flock(lock, fcntl.LOCK_EX)
        lock.write(f'{os.getpid()} speed test\n')
        lock.flush()
        held.append(lock)
    (folder / 'scenario.json').write_text(json.dumps(scenarios))
    env = {k: v for k, v in os.environ.items() if not k.startswith('TMUX')}
    env.update(TERM='xterm-256color', COLORTERM='truecolor', PYTHONPATH=str(ROOT))
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', size[1], size[0], 0, 0))
    out = folder / 'result.json'
    out.unlink(missing_ok=True)
    process = subprocess.Popen([sys.executable, '-m', 'tests.speed.probe', 'scenario.json', str(out), str(timeout)],
                               stdin=slave, stdout=slave, stderr=slave, cwd=folder, env=env, start_new_session=True)
    resource.prlimit(process.pid, resource.RLIMIT_DATA, (MEMORY_LIMIT, MEMORY_LIMIT))
    os.close(slave)
    said = bytearray()

    def drain():  # the terminal: it reads what roto draws
        try:
            while True:
                data = os.read(master, 65536)
                if not data:
                    break
                said.extend(data)
                del said[:-4000]
        except OSError:
            pass
    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    try:
        process.wait(timeout=120 + sum((timeout + 5) * (len(s.get('steps', [])) + 1) for s in scenarios))
    except subprocess.TimeoutExpired:
        pass
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)  # the group of this roto only
        except ProcessLookupError:
            pass
        process.wait()
        for lock in held:
            lock.close()
    results = json.loads(out.read_text()) if out.exists() else []
    if len(results) < len(scenarios) and not (results and results[-1]['error']):
        results.append({'name': scenarios[len(results)]['name'], 'phases': [],
                        'error': said.decode('utf8', 'replace')[-1500:] or 'no result'})
    reader.join(2)
    os.close(master)
    return results


def over_limits(result: dict, limit: dict) -> list:
    """What a scenario takes over its limits, as text"""
    if result.get('error'):
        return [f"error: {result['error'].strip().splitlines()[-1]}"]
    out = []
    for phase in result['phases']:
        for key, most in limit.items():
            value = phase.get(key)
            if value is not None and value > most:
                out.append(f"{phase['phase']}: {key} {value:.1f} > {most}")
        if phase['timed_out']:
            out.append(f"{phase['phase']}: never at rest")
    return out


HEADER = (f"{'screen':<28}{'step':<11}{'open':>8}{'most':>8}{'all':>8}{'longest':>9}{'frame':>8}{'draw':>6}{'other':>6}"
          f"{'work':>8}  loading in the background")


def lines(result: dict) -> list:
    out = []
    if result.get('error'):
        out.append(f"{result['name']:<28}ERROR {result['error'].strip().splitlines()[-1][:120]}")
    for phase in result['phases']:
        threads = ', '.join(f"{name} {b:.1f}s" for name, (a, b) in
                            sorted(phase['threads'].items(), key=lambda t: -t[1][1])[:4])
        note = (' NEVER AT REST' if phase['timed_out'] else '') + \
            (f" (still says {phase['unfinished']!r})" if phase['unfinished'] else '')
        most = phase['most_s'] if phase['most_s'] is not None else 0
        out.append(f"{result['name'] if phase['phase'] == 'open' else '':<28}{phase['phase']:<11}"
                   f"{phase['first_ms'] or 0:>6.0f}ms{most:>7.2f}s{phase['all_s']:>7.2f}s"
                   f"{phase['longest_frame_ms']:>7.0f}ms{phase['frame_ms'] or 0:>6.1f}ms"
                   f"{phase['drawing_percent'] or 0:>5.0f}%{phase['others_percent'] or 0:>5.0f}%{phase['background_cpu_s']:>7.1f}s  {threads}{note}")
    return out


def profile_lines(result: dict) -> list:
    """--profile: for each thread, the functions with the share of its samples they were in (they contain each
    other), then the lines it was at. A thread that waits (the database, the node) is on the line that waits"""
    out = []
    for item in result.get('profile') or []:
        if item['seconds'] < 0.3:
            continue
        out.append(f"  {item['part']} | {item['thread']} | {item['seconds']:.1f} s")
        out += [f"      {share:>3}%  {name}" for share, name in item['functions'] if share >= 5]
        out += [f"        at {share:>3}%  {name}" for share, name in item['lines'] if share >= 5]
    return out


def main():
    from tests.speed.scenarios import SCENARIOS
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('names', nargs='*', help='the scenarios (all): a name, or the start of one')
    parser.add_argument('--json', help='save every measure in this file')
    parser.add_argument('--size', default='200x50')
    parser.add_argument('--timeout', type=float, default=90, help='s to wait for the data of a step')
    parser.add_argument('--profile', action='store_true', help='where the time goes: the functions and the lines')
    parser.add_argument('--batch', action='store_true', help='all the screens in one roto, as in normal use: a '
                                                             'screen finds what the ones before it loaded')
    a = parser.parse_args()
    if a.batch and a.profile:
        parser.error('--profile needs a roto for each screen: not with --batch')
    chosen = [s for s in SCENARIOS if not a.names or any(s['name'].startswith(n) for n in a.names)]
    if not chosen:
        parser.error('no such scenario: ' + ', '.join(s['name'] for s in SCENARIOS))
    size = tuple(int(n) for n in a.size.split('x'))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))  # stopped: the copy is removed too
    results = []
    with prepared() as folder:
        print(HEADER, flush=True)
        rotos = run_batch(chosen, folder, size, a.timeout) if a.batch else \
            ([run({**scenario, 'profile': a.profile}, folder, size, a.timeout)] for scenario in chosen)
        for done in rotos:
            results += done
            for result in done:
                print('\n'.join(lines(result) + profile_lines(result)), flush=True)
            if a.json:
                Path(a.json).write_text(json.dumps(results))


if __name__ == '__main__':
    main()
