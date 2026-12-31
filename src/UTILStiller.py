import json
import os
import threading
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path

from chia.util.bech32m import decode_puzzle_hash, encode_puzzle_hash
from chia_rs.sized_bytes import bytes32
from chia.util.hash import std_hash
from chia_rs.sized_ints import uint16, uint32, uint64, uint128
from clvm.casts import int_to_bytes

import src.CONFtiller as CONF

##############################################################################
########### varius
def print_json(dict):
    pass


def parseFloatJsonValue(dic, key):
    """Filter out non valid float values"""
    try:
        return float(dic[key])
    except:
        return None


# EXPLORING: services (internal/services.md)
PROCESS_ROLE = 'roto'  # written in the owner locks: 'services' in the headless process (LAUNCHtiller services)


def exit_now(code: int = 0, logger=None, wait: float = 2):
    """End the process at once, after its cleanup, without the interpreter's finalization: a
    daemon thread inside a Rust call (chia_rs, reading a block) aborts the whole process when the
    finalization stops it (Python 3.12 ends it with pthread_exit, which cannot unwind through the
    PyO3 frames: SIGABRT, seen 2026-11-27). The log queue is written first (up to wait seconds);
    the atexit functions do not run: call what they do before"""
    flush_log(logger, wait)
    os._exit(code)


def end_with_parent(parent: int):
    """In a worker process (the initializer of a pool, with os.getpid() of the process that makes it): it
    ends when that process is gone. roto and the service end with os._exit (exit_now), or killed, which
    does not stop a pool: its processes would stay, waiting"""
    def watch():
        while os.getppid() == parent:
            time.sleep(1)
        os._exit(0)
    threading.Thread(target=watch, daemon=True, name="the end of the parent").start()


def flush_log(logger=None, wait: float = 2):
    """Write the log queue (up to wait seconds) and flush stdout and stderr: before exit_now, or
    before the process is replaced (os.execv, the ctrl-r reload of the rototiller script)"""
    import sys
    logger = logger or CONF.debug_logger
    end = time.time() + wait
    while logger.queue.unfinished_tasks and time.time() < end:
        time.sleep(0.05)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:
            pass


def write_json_atomic(path, obj):
    """Write a JSON file in one step (a temporary file renamed over it): a reader never sees half of it"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + f'.{os.getpid()}.part')
    part.write_text(json.dumps(obj, sort_keys=True))
    os.replace(part, path)


def service_status(job: str):
    """(pid of the service, status of its job) from CONF.SERVICES_STATUS, written by the service
    every few seconds; None when the file is missing, older than 30 s or has no such job"""
    try:
        state = json.loads(Path(CONF.SERVICES_STATUS).read_text())
        if time.time() - state['at'] < 30 and state['jobs'].get(job):
            return state['pid'], state['jobs'][job]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


class OwnerLock:
    """The owner of a job that one process at a time does on the DBs (a live scanner, the chia
    log archive): an flock on db/runtime/<name>.lock, which goes with the process when it ends. The
    others try again at each round, so a job goes on in roto when the service stops, and the
    other way round. The owner writes its pid and role in the file, for the status lines"""

    def __init__(self, name: str, folder=None):
        self.path = Path(folder or (CONF.DB_FOLDER / 'runtime')) / f'{name}.lock'
        self.file = None

    def take(self) -> bool:
        """True while this process owns the job"""
        if self.file is not None:
            return True
        try:
            import fcntl
        except ImportError:
            return True  # no flock (Windows): one process is assumed
        self.path.parent.mkdir(parents=True, exist_ok=True)
        f = open(self.path, 'a+')  # not 'w': the owner's pid stays when the lock is refused
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        f.seek(0)
        f.truncate()
        f.write(f'{os.getpid()} {PROCESS_ROLE}\n')
        f.flush()
        self.file = f  # kept open: the lock goes with the process
        return True

    def release(self):
        """Let the job go before the process ends (a lock for one piece of work)"""
        if self.file is not None:
            self.file.close()  # closing the file drops the flock
            self.file = None

    def held(self) -> bool:
        """Whether another process holds the lock now (it is tried and let go at once: this
        process does not become the owner)"""
        if self.file is not None:
            return False
        try:
            import fcntl
        except ImportError:
            return False
        if not self.path.exists():
            return False
        with open(self.path, 'a+') as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return True
            fcntl.flock(f, fcntl.LOCK_UN)
        return False

    def owner_pid(self):
        """The pid written by the owner, None when there is none"""
        try:
            pid = self.path.read_text().split(' ', 1)[0].strip()
        except OSError:
            return None
        return int(pid) if pid.isdigit() else None

    def owner(self) -> str:
        """Who has the job, for a status line: 'the service (pid 123)', 'another roto (pid 123)'
        or 'another roto' (an older roto writes no pid)"""
        try:
            pid, _, role = self.path.read_text().strip().partition(' ')
        except OSError:
            pid, role = '', ''
        who = 'the service' if role == 'services' else 'another roto'
        return f'{who} (pid {pid})' if pid.isdigit() else who

    def owner_status(self) -> str:
        """The owner and, when it is the service, the status of the job there (CONF.SERVICES_STATUS,
        written by the service every few seconds): 'the service (pid 123): up to date at 9,600,000'"""
        who = self.owner()
        status = service_status(self.path.stem)
        if status is not None and f"(pid {status[0]})" in who:
            return f'{who}: {status[1]}'
        return who


#############################################################################
########## debugging

##############################################################################
########### memory report: what a process holds and why (measure before reducing)

MEMORY_REPORT_DIR = Path('logs')
MEMORY_REPORT_SIGNAL = 10  # SIGUSR1 on Linux (signal.SIGUSR1; a number here: no signal module on every OS)


def _proc_status() -> dict:
    """/proc/self/status: field -> its value (text); {} without /proc"""
    try:
        return {k: v.strip() for k, _, v in (l.partition(':') for l in open('/proc/self/status'))}
    except OSError:
        return {}


MALLOC_ARENAS = 2  # limit_malloc_arenas: for the long-lived processes, the service and roto


def limit_malloc_arenas(n: int = MALLOC_ARENAS) -> bool:
    """At most n malloc arenas in this process (glibc mallopt M_ARENA_MAX, as MALLOC_ARENA_MAX=n
    would). glibc gives a thread its own arena (up to 8 per core): each keeps the memory it
    freed, and in the service 17 threads held ~257 MB that way (2026-12-20). Python allocates
    under the GIL, so threads seldom wait for an arena. Call it at the start, before the threads:
    an arena made before stays. False outside glibc"""
    import ctypes
    try:
        return bool(ctypes.CDLL('libc.so.6').mallopt(-8, n))  # -8: M_ARENA_MAX
    except (OSError, AttributeError):
        return False


def malloc_arenas():
    """glibc's malloc_info: (arenas, held, free, mmapped) in bytes, the arenas (one per thread
    that allocated, up to 8 per core) and what they took from the system, the part of it free
    inside them (kept by the process, not given back) and the big blocks mapped apart; None
    outside glibc"""
    import ctypes
    import tempfile
    import xml.etree.ElementTree as ET
    try:
        libc = ctypes.CDLL('libc.so.6')
        libc.fopen.restype = ctypes.c_void_p
        libc.fopen.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        libc.malloc_info.argtypes = [ctypes.c_int, ctypes.c_void_p]
        libc.fclose.argtypes = [ctypes.c_void_p]
    except (OSError, AttributeError):
        return None
    with tempfile.NamedTemporaryFile(suffix='.xml') as tmp:
        fp = libc.fopen(tmp.name.encode(), b'w')
        if not fp:
            return None
        libc.malloc_info(0, fp)
        libc.fclose(fp)
        root = ET.parse(tmp.name).getroot()
    heaps = root.findall('heap')
    held = sum(int(s.get('size')) for h in heaps for s in h.findall('system') if s.get('type') == 'current')
    free = sum(int(t.get('size')) for h in heaps for t in h.findall('total') if t.get('type') in ('fast', 'rest'))
    mmapped = sum(int(t.get('size')) for t in root.findall('total') if t.get('type') == 'mmap')
    return len(heaps), held, free, mmapped


def deep_size(obj, limit: int = 2_000_000) -> int:
    """The bytes of obj and of everything its dicts, lists, tuples and sets hold (each object
    counted once), at most limit objects: an estimate for the structures of a memory report"""
    import sys
    seen, todo, total = set(), [obj], 0
    while todo and len(seen) < limit:
        o = todo.pop()
        if id(o) in seen:
            continue
        seen.add(id(o))
        total += sys.getsizeof(o)
        if isinstance(o, dict):
            todo.extend(o.keys())
            todo.extend(o.values())
        elif isinstance(o, (list, tuple, set, frozenset)):
            todo.extend(o)
    return total


def memory_report(role: str, structures=None) -> Path:
    """Write what this process holds in logs/memory_<role>_<pid>_<time>.txt and return its path:
    the process (RSS, peak, swap, threads), glibc's arenas (malloc_arenas), the Python objects by
    type (shallow sizes, the 25 biggest types), the sizes of the structures of structures() (name
    -> object, deep_size), and, in a process started with PYTHONTRACEMALLOC=1, the 30 lines that
    allocated the most. Takes a few seconds (it looks at every object)"""
    import gc
    import sys
    import tracemalloc
    mb = lambda n: f"{n / 1e6:,.1f} MB"
    lines = [f"memory of {role}, pid {os.getpid()}, {datetime.now():%Y-%m-%d %H:%M:%S}", '']
    status = _proc_status()
    lines += ['== the process'] + [f"{k:8} {status.get(k, '?')}" for k in ('VmRSS', 'VmHWM', 'VmSwap', 'Threads')] + ['']
    arenas = malloc_arenas()
    if arenas:
        n, held, free, mmapped = arenas
        lines += ['== malloc (glibc)', f"{n} arenas hold {mb(held)}, of which {mb(free)} is free inside them "
                  f"(kept, not given back to the system); {mb(mmapped)} in big blocks mapped apart", '']
    by_type = {}
    objects = gc.get_objects()
    for o in objects:
        t = type(o).__name__
        count, size = by_type.get(t, (0, 0))
        by_type[t] = (count + 1, size + sys.getsizeof(o))
    total = sum(size for _, size in by_type.values())
    lines += [f"== Python objects the collector follows: {len(objects):,}, {mb(total)} (their own size; "
              "strings, bytes and numbers inside them are counted in the structures below)"]
    lines += [f"{t:32} {count:>10,} {mb(size):>12}" for t, (count, size)
              in sorted(by_type.items(), key=lambda kv: -kv[1][1])[:25]] + ['']
    del objects
    if structures is not None:
        lines.append('== structures (with what they hold)')
        try:
            for name, obj in structures().items():
                lines.append(f"{name:40} {len(obj) if hasattr(obj, '__len__') else '':>10} {mb(deep_size(obj)):>12}")
        except Exception:
            lines.append(traceback.format_exc())
        lines.append('')
    if tracemalloc.is_tracing():
        stats = tracemalloc.take_snapshot().statistics('lineno')
        lines += [f"== the lines that allocated the most (tracemalloc: {mb(sum(s.size for s in stats))} traced)"]
        def short(path):  # site-packages/x, lib/python3.12/x, the checkout's own files relative to it
            for cut in ('site-packages/', '/lib/python3.', os.getcwd() + '/'):
                if cut in path:
                    path = path.split(cut)[-1]
                    return path.split('/', 1)[-1] if cut == '/lib/python3.' else path
            return path
        lines += [f"{mb(s.size):>12} {s.count:>10,}  {short(s.traceback[0].filename)}:{s.traceback[0].lineno}"
                  for s in stats[:30]]
    else:
        lines.append("(no tracemalloc: start the process with PYTHONTRACEMALLOC=1 for the lines that allocate)")
    MEMORY_REPORT_DIR.mkdir(exist_ok=True)
    path = MEMORY_REPORT_DIR / f"memory_{role}_{os.getpid()}_{datetime.now():%Y%m%d-%H%M%S}.txt"
    path.write_text('\n'.join(lines) + '\n')
    return path


def on_memory_report_signal(role: str, structures=None):
    """Write a memory report (memory_report) when the process gets MEMORY_REPORT_SIGNAL, in a thread:
    `python -m src.LAUNCHtiller memory_report` sends it. Call it from the main thread"""
    import signal
    import threading
    if not hasattr(signal, 'SIGUSR1'):
        return
    signal.signal(signal.SIGUSR1, lambda *_: threading.Thread(
        target=memory_report, args=(role, structures), name='memory_report', daemon=True).start())


def catches_memory_report_signal(pid: int):
    """True when process pid catches MEMORY_REPORT_SIGNAL (SigCgt of /proc/<pid>/status), False
    when it does not (the signal would end it: a process started before memory reports), None
    without /proc"""
    try:
        for line in open(f'/proc/{pid}/status'):
            if line.startswith('SigCgt:'):
                return bool(int(line.split()[1], 16) >> (MEMORY_REPORT_SIGNAL - 1) & 1)
    except OSError:
        return None
    return None


def logging_traceback(prefix=''):
    t_back = traceback.format_exc().split('\n')
    for n, i in enumerate(t_back):
        CONF.logging(CONF.debug_logger, "DEBUG", f"{prefix} - i{n}-{i}")


############################################
########### chia utility
def ensure_bytes32(value):
    if isinstance(value, bytes32):
        return value
    if isinstance(value, bytes):
        return bytes32(value)
    if isinstance(value, str):
        if value.startswith("0x"):
            value = value[2:]
        return bytes32.from_hexstr(value)
    raise f"{value} is not a valid bytes32 or a 64 chars string"

def is_bytes32(value):
    if isinstance(value, bytes32):
        return True
    if isinstance(value, bytes) and len(value) == 32:
        return True
    if isinstance(value, str):
        if value.startswith('0x'):
            value = value[2:]
        if len(value) == 64:
            return all(c in '0123456789abcdefABCDEF' for c in value)
    return False


def ensure_int_to_bytes(value):
    if isinstance(value, bytes):
        return value
    if isinstance(value, int):
        return int_to_bytes(value)
    raise f"{value} is not a valid int or int in bytes form"


def calc_coin_id(parent_coin_info: str, puzzle_hash: str, amount: uint64):
    parent_coin_info = ensure_bytes32(parent_coin_info)
    puzzle_hash = ensure_bytes32(puzzle_hash)
    amount = ensure_int_to_bytes(amount)
    return std_hash(parent_coin_info + puzzle_hash + amount)

##############################################################################
########### binary search
def binary_search(lst, target):

    low = 0
    high = len(lst)

    while low < high:
        mid = (high + low) // 2
        if lst[mid] == target:
            return mid
        elif lst[mid] < target:
            low = mid + 1
        else:
            high = mid
    return -1


def binary_search_l(lst, target):
    low = 0
    high = len(lst)

    while low < high:
        mid = (high + low) // 2
        if lst[mid] < target:
            low = mid + 1
        else:
            high = mid
    return high


def binary_search_r(lst, target):
    low = 0
    high = len(lst)

    while low < high:
        mid = (high + low) // 2
        if lst[mid] <= target:
            low = mid + 1
        else:
            high = mid
    return high

#####################################################


### numbers
def classify_number(s: str):
    if not isinstance(s, str) or not s:
        return "invalid"

    # decimal int (no prefix)
    if s.isdigit():
        return "int"

    # hex (with or without 0x)
    t = s.removeprefix("0x").removeprefix("0X")
    if t and all(c in "0123456789abcdefABCDEF" for c in t):
        return "hex"

    return "invalid"


def string_to_bytes32(value):
    """convert an address or an hex string to a bytes32 """
    lenght = 32
    if isinstance(value, bytes) and len(value) == lenght:
        return bytes32(value)
    if isinstance(value, bytes32):
        return value
    if isinstance(value, str):
        # hex (with or without 0x)
        if value.startswith('0x') or value.startswith('0X'):
            value = value.removeprefix("0x").removeprefix("0X")
        if value and len(value) == lenght * 2 and all(c in "0123456789abcdefABCDEF" for c in value):
            return bytes32.fromhex(value)
        if value.startswith(CONF.ADD_PREFIX):
            try:
                value = decode_puzzle_hash(value)
            except:
                return None
            return value

    return None


# the bech32m prefixes of the ids of the singletons: each encodes the launcher id
SINGLETON_ID_PREFIXES = {'nft': 'NFT', 'did:chia:': 'DID'}


def singleton_id_to_launcher(value: str):
    """(puzzle type, launcher id) of an NFT id (nft1…) or a DID id (did:chia:1…), else None"""
    if not isinstance(value, str):
        return None
    value = value.strip()
    for prefix, puzzle_type in SINGLETON_ID_PREFIXES.items():
        if value.startswith(prefix + '1'):
            try:
                return puzzle_type, decode_puzzle_hash(value)
            except Exception:
                return None
    return None


def launcher_to_singleton_id(launcher_id: bytes, puzzle_type: str) -> str:
    """The NFT id (nft1…) or DID id (did:chia:1…) of a launcher id, else the launcher id in hex"""
    prefix = next((p for p, t in SINGLETON_ID_PREFIXES.items() if t == puzzle_type), None)
    if prefix is None:
        return f"0x{bytes(launcher_id).hex()}"
    return encode_puzzle_hash(bytes32(launcher_id), prefix)


def trim_log(path, max_bytes: int, keep_bytes: int) -> int:
    """Past max_bytes, keep only the last keep_bytes of a log (from a line start), in place: a
    process that writes it in append mode goes on at its new end. Returns the bytes removed"""
    path = Path(path)
    try:
        size = path.stat().st_size
    except OSError:
        return 0
    if size <= max_bytes:
        return 0
    with open(path, 'r+b') as f:
        f.seek(size - keep_bytes)
        tail = f.read(keep_bytes)
        start = tail.find(b'\n')
        tail = tail[start + 1:] if start >= 0 else tail
        f.seek(0)
        f.write(tail)
        f.truncate()
    return size - len(tail)


def truncate(n, decimals=0):
    """You can use negative to truncate on the left side"""
    multiplier = 10**decimals
    return int(n * multiplier) / multiplier


def humanizer(num: int, suffixes: list[str]) -> str:

    magnitude = 0

    while abs(num) >= 1000 and magnitude < len(suffixes) - 1:
        num /= 1000.0
        magnitude += 1

    # format with 3 significant digits
    return f"{num:.3g}{suffixes[magnitude]}"


def human_amount(amount: int) -> str:
    """show amount in xch or mojo according to the size; the decimals are cut, never rounded
    (49.9999 XCH is 49.999<>, not 50)"""
    padding = len(f"{10_000_000:_}")
    value = None
    digit_precision = 1_000
    int_part, dec_part = divmod(int(amount), CONF.XCH_MOJO)

    padding = padding - len(f"{int_part:_}")

    if int_part > 0 and dec_part == 0:
        value = f"{' ' * padding}{int_part:_}"
    elif int_part > 0 or dec_part >= (CONF.XCH_MOJO // digit_precision):
        value = f"{' ' * padding}{xch_cut(amount, 3)}".rstrip('0').rstrip('.')
        # <>: decimals hidden after the 3rd (it was added to every amount with decimals)
        if dec_part % (CONF.XCH_MOJO // digit_precision):
            value += '<>'
    # mojo case
    else:
        padding = len(f'{100_000_000:_} \u03C9') + 1
        padding = padding - len(f'{amount:_}')
        value = f"{' ' * padding}{amount:_} \u03C9"

    return value


def xch_cut(amount: int, decimals: int, sep: str = '_') -> str:
    """An amount of mojos in XCH with `decimals` decimals, the others cut (never rounded up:
    49.99999 XCH with 4 decimals is 49.9999); `sep` between the thousands ('_' or ',')"""
    int_part, dec_part = divmod(int(amount), CONF.XCH_MOJO)
    whole = f"{int_part:_}".replace('_', sep)
    if decimals <= 0:
        return whole
    digits = f"{dec_part:012d}"[:decimals]
    return f"{whole}.{digits}"


def xch_amount(amount: int) -> str:
    """Show exact XCH amount with all decimal digits, no rounding, no padding."""
    mojos = int(amount)
    one_xch = CONF.XCH_MOJO

    xch_whole = mojos // one_xch
    xch_remainder = mojos % one_xch

    if xch_remainder == 0:
        return f"{xch_whole}"

    remainder_str = f"{xch_remainder:012d}".rstrip("0")
    return f"{xch_whole}.{remainder_str}"


def human_mojo(num: int) -> str:
    # suffixes
    suffixes = ['', 'K', 'M', 'B', 'XCH']
    return humanizer(num, suffixes)


def human_int(num: int) -> str:
    # suffixes
    suffixes = ['', 'K', 'M', 'B', 'T']
    return humanizer(num, suffixes)


def human_bytes(num: int) -> str:
    # suffixes
    suffixes = [' B', ' KB', ' MB', ' GB', ' TB']
    return humanizer(num, suffixes)


# TODO: keep only one
def timestamp_to_date(timestamp):
    return datetime.fromtimestamp(int(timestamp)).strftime('%Y-%m-%d %H:%M:%S')


# TODO: keep only one
def convert_ts_to_date(ts):
    """Convert a timestamp to a date, with ts in milliseconds"""
    return datetime.fromtimestamp(ts/1000).strftime('%Y-%m-%d %H:%M:%S')


def mm_ss(seconds) -> str:
    """Seconds as minutes and seconds, like 10m03s, or 38s under a minute"""
    m, s = divmod(max(0, int(round(seconds))), 60)
    return f"{m}m{s:02d}s" if m > 0 else f"{s}s"


def time_ago(ts):
    now = datetime.now()
    delta = now - ts
    seconds = int(delta.total_seconds())

    y, rem = divmod(seconds, 31536000)  # 365 * 24 * 60 * 60
    m, rem = divmod(rem, 2592000)       # 30 * 24 * 60 * 60
    d, rem = divmod(rem, 86400)         # 24 * 60 * 60
    h, rem = divmod(rem, 3600)          # 60 * 60
    mi, s = divmod(rem, 60)

    if y > 0:
        return f"{y}y {m}m ago"
    elif m > 0:
        return f"{m}m {d}d ago"
    elif d > 0:
        return f"{d}d {h}h ago"
    elif h > 0:
        return f"{h}h {mi}m ago"
    elif mi > 2:
        return f"{mi}m ago"
    elif mi > 0:
        return f"{mi}m {s}s ago"
    else:
        return f"{s}sec ago"


#############################################
############## timer #######################

class Timer:
    def __init__(self, name='lapper', tag='t'):
        self.name = name
        self.tag = tag
        self.times = {}
        self.count = 0
        self.timestamps = []
        self.worst_times = {}
        self.init = False

    def start(self):
        if not self.init:
            self.times = {}
            self.count = 0
            self.timestamps = []
        else:
            #raise "timer already initialized"
            # TODO: add logging message. This should happen only when coming back to a running screen
            # where the timer where not stopped
            pass


        self.timestamps.append(time.perf_counter())
        self.init = True

    def clocking(self, tag=None):
        lap = time.perf_counter()
        if tag is None:
            tag = f'{self.tag}_{self.count}'

        self.times[tag] = lap - self.timestamps[-1]
        self.timestamps.append(lap)
        self.count += 1

    def end(self):
        if len(self.worst_times) != 0:
            for key, value in self.times.items():
                if key in self.worst_times:
                    self.worst_times[key] = max(value, self.worst_times[key])
                else:
                    self.worst_times[key] = value
        else:
            self.worst_times = self.times
        self.init = False

    def __str__(self):
        text = f"{self.name} timing:\n"
        for tag, t in self.worst_times.items():
            if tag in self.times:
                last_t = f"{self.times[tag]:5f}"
            else:
                last_t = "none"

            text = f"{text}  -{tag}: {last_t} - worst: {t:5f}\n"
        return text


if '__main__' == __name__:
    # test
    ll = [2,4,8,9,13,49,49,49,78,90]
    target = 13
    r = binary_search(ll, target)
    if r == 4:
        print(f"binary search ok for {target}")

    target = 2
    r = binary_search(ll, target)
    if r == 0:
        print(f"binary search ok for {target}")

    target = 90
    r = binary_search(ll, target)
    if r == len(ll) - 1:
        print(f"binary search ok for {target}")

    target = 33
    r = binary_search(ll, target)
    if r == -1:
        print(f"binary search ok for {target} not in the list")

    target = 22
    r = binary_search_l(ll, target)
    print(f' for {target} the insert idx is {r}')
    print(ll)
    cc = ll.copy()
    cc.insert(r, target)
    print(cc)
    if r == 5:
        print('ok for', target)
    else:
        print('error with ', target)

    target = 1
    r = binary_search_l(ll, target)
    print(f' for {target} the insert idx is {r}')
    print(ll)
    cc = ll.copy()
    cc.insert(r, target)
    print(cc)
    if r == 0:
        print('ok for', target)
    else:
        print('error with ', target)

    target = 110
    r = binary_search_l(ll, target)
    print(f' for {target} the insert idx is {r}')
    print(ll)
    cc = ll.copy()
    cc.insert(r, target)
    print(cc)
    if r == len(ll):
        print('ok for', target)
    else:
        print('error with ', target)


    target = 49
    r = binary_search_l(ll, target)
    print(f' for {target} the insert idx is {r}')
    print(ll)
    cc = ll.copy()
    cc.insert(r, target + 1)
    print(cc)
    if r == 5:
        print('ok for', target)
    else:
        print('error with left', target)

    target = 49
    r = binary_search_r(ll, target)
    print(f' for {target} the insert idx is {r}')
    print(ll)
    cc = ll.copy()
    cc.insert(r, target + 1)
    print(cc)
    if r == 8:
        print('ok for', target)
    else:
        print('error with right ', target)


    ## test time ago

    print(time_ago(datetime.now() - timedelta(days=400)))     # 1y 1m ago
    print(time_ago(datetime.now() - timedelta(days=40)))      # 1m 10d ago
    print(time_ago(datetime.now() - timedelta(hours=26)))     # 1d 2h ago
    print(time_ago(datetime.now() - timedelta(minutes=90)))   # 1h 30m ago
    print(time_ago(datetime.now() - timedelta(seconds=75)))   # 1m 15s ago
    print(time_ago(datetime.now() - timedelta(seconds=12)))   # 12s ago


# ---------------------------------------------------------------- the filter text (ELEMENTS.FILTER_HELP)
# here, not in ELEMENTStiller: the processes of the log search (CHIALOG.search_piece) use it without the UI

def parse_filter(query: str) -> list:
    """The groups of a filter text (FILTER_HELP): a list of groups, each a list of (negated, text),
    casefolded. An unclosed quote runs to the end; a lone - is ignored; empty groups are dropped"""
    groups, group = [], []
    i, n = 0, len(query)
    while i < n:
        ch = query[i]
        if ch.isspace():
            i += 1
            continue
        if ch == '|':
            if group:
                groups.append(group)
            group = []
            i += 1
            continue
        negated = ch == '-'
        if negated:
            i += 1
        if i < n and query[i] == '"':
            end = query.find('"', i + 1)
            end = n if end == -1 else end
            text = query[i + 1:end]
            i = end + 1
        else:
            start = i
            while i < n and not query[i].isspace() and query[i] not in '|"':
                i += 1
            text = query[start:i]
        if text:
            group.append((negated, text.casefold()))
    if group:
        groups.append(group)
    return groups


def filter_match(groups: list, texts) -> bool:
    """Whether the texts (a string or a list of strings) match the parsed filter (parse_filter): a
    word is found when it is in one of the texts. No groups: everything matches"""
    if not groups:
        return True
    if isinstance(texts, str):
        texts = [texts]
    texts = [t.casefold() for t in texts]
    for group in groups:
        if all(any(text in t for t in texts) != negated for negated, text in group):
            return True
    return False
