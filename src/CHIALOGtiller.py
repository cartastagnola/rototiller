"""Archive of the chia log.

chia keeps only log_maxfilesrotation rotated files (7 of 50 MB by default, a few weeks), so each
rotated file (debug.log.1, debug.log.2, ...) is copied in ARCHIVE_DIR, gzip compressed (about 6x
smaller), and named by the time of its first line: a file that chia renamed (.1 -> .2) has the
same name in the archive, so it is copied once. The current debug.log is archived after chia
rotates it. The archive is plain gzip: zcat, zgrep, zless read it.

LogTail follows the current debug.log like `tail -F`, for the live log screen.
"""

import collections
import gzip
import os
import re
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path

import src.CONFtiller as CONF
import src.UTILStiller as UTILS
from src.CONFtiller import debug_logger, logging

CHIA_LOG = str(Path(CONF.DEFAULT_ROOT_PATH) / CONF.config.get('logging', {}).get('log_filename', 'log/debug.log'))
CHIA_LOG_PATHS = [CHIA_LOG] + [f"{CHIA_LOG}.{i}" for i in range(1, 21)]  # the newest first
ARCHIVE_DIR = CONF.DB_FOLDER / 'chia_log'
ARCHIVE_EVERY = 3600  # seconds between two checks for new rotated files

LINE_TIME = re.compile(rb'^(\d{4}-\d\d-\d\d)T(\d\d):(\d\d):(\d\d)(?:\.(\d{3}))?')


class ArchiveState:
    """What the archive holds, for the screens; updated by archive_rotated"""
    files = 0
    size = 0  # bytes, compressed
    oldest = None  # name of the oldest archive
    last_run = None
    error = None
    owner = None  # who archives when it is another process (the service), for the screens


OWNER_LOCK = UTILS.OwnerLock('chia_log_archive')  # EXPLORING: services (internal/services.md)


def archive_name(path) -> str:
    """debug_2026-10-20T01-09-27.353.log.gz, from the time of the first line; None without it"""
    with open(path, 'rb') as f:
        match = LINE_TIME.match(f.readline())
    if match is None:
        return None
    day, h, m, s, ms = match.groups()
    return f"debug_{day.decode()}T{h.decode()}-{m.decode()}-{s.decode()}.{(ms or b'000').decode()}.log.gz"


def update_state(folder=ARCHIVE_DIR):
    files = sorted(Path(folder).glob('debug_*.log.gz')) if Path(folder).exists() else []
    ArchiveState.files = len(files)
    ArchiveState.size = sum(f.stat().st_size for f in files)
    ArchiveState.oldest = files[0].name if files else None


def archive_rotated(paths=CHIA_LOG_PATHS, folder=ARCHIVE_DIR):
    """Copy the rotated log files that are not in the archive yet; return the new archives"""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    new = []
    for path in paths[1:]:
        if not os.path.exists(path):
            continue
        name = archive_name(path)
        if name is None or (folder / name).exists():
            continue
        dest = folder / name
        part = folder / (name + '.part')
        with open(path, 'rb') as src, gzip.open(part, 'wb', compresslevel=6) as out:
            shutil.copyfileobj(src, out, 1 << 20)
            stat = os.fstat(src.fileno())  # chia can rename the file meanwhile
        os.utime(part, (stat.st_atime, stat.st_mtime))
        os.replace(part, dest)
        new.append(dest)
        logging(debug_logger, "DEBUG", f"chia log archive: {path} -> {dest}")
    update_state(folder)
    ArchiveState.last_run = time.time()
    return new


def archive_loop():
    while True:
        try:
            if OWNER_LOCK.take():
                ArchiveState.owner = None
                archive_rotated()
            else:  # another process archives: only count what it wrote
                ArchiveState.owner = OWNER_LOCK.owner()
                update_state(ARCHIVE_DIR)
            ArchiveState.error = None
        except Exception as e:
            ArchiveState.error = str(e)
            logging(debug_logger, "ERROR", f"chia log archive: {e}")
        time.sleep(ARCHIVE_EVERY)


def start_archive_thread():
    thread = threading.Thread(target=archive_loop, daemon=True)
    thread.setName("chia log archive")
    thread.start()
    return thread


PEAK_LINE = re.compile(rb'Updated peak to height (\d+),.* forked at (\d+),')
REORG_LOOKAHEAD = 5000  # lines after the orphaned tip where the reorg line is looked for
REORG_LOG_WINDOW = 120  # seconds of log kept before the tip line and after the reorg line
REORG_LOG_MAX = 2000  # most lines kept on each side


def log_sources(paths=CHIA_LOG_PATHS, folder=ARCHIVE_DIR) -> list:
    """The whole chia log as files, oldest first: the archive files that chia no longer has, then
    chia's files (an archive named like one of chia's rotated files is a copy of it)"""
    plain = [p for p in reversed(list(paths)) if os.path.exists(p)]
    copies = {archive_name(p) for p in plain if p != paths[0]}
    archived = sorted(Path(folder).glob('debug_*.log.gz')) if Path(folder).exists() else []
    return [str(a) for a in archived if a.name not in copies] + plain


def read_log_file(path: str) -> bytes:
    if path.endswith('.gz'):
        with gzip.open(path, 'rb') as f:
            return f.read()
    with open(path, 'rb') as f:
        return f.read()


def line_time(line: bytes):
    """Time (epoch) of a log line, None for a line without it (e.g. of a traceback)"""
    m = LINE_TIME.match(line)
    if m is None:
        return None
    end = 23 if m.group(5) else 19
    try:
        return datetime.fromisoformat(line[:end].decode()).timestamp()
    except ValueError:
        return None


def reorg_log_window(blocks: list, sources: list = None,
                     window: float = REORG_LOG_WINDOW, max_lines: int = REORG_LOG_MAX):
    """The chia log lines around a reorg. blocks: the header hashes of the blocks of the fork
    (ReorgScanner.fork_blocks). A block is logged when it becomes the peak ('Updated peak to
    height H, ..., hh <hash>'); after the last block of the fork that did (not always its tip: the
    node can switch at the tip's height), the next peak line forked under it ('forked at F',
    F < H) is the switch to the other chain. sources: the log files, oldest first (log_sources),
    searched as one stream from the newest. Return {'file': name of the file of the peak line,
    'lines': [(time, service, level, message)] from window seconds before the peak line to window
    seconds after the reorg line, 'peak': index of the peak line, 'reorg': index of the reorg line
    or None, 'marked': the indexes of the lines of the reorg, the ones that name a block of the
    fork (it becomes the peak, why it is dropped) and the reorg line}, or None when no block of
    the fork is in the log (never the peak of the node, e.g. a block that lost the race, or older
    than the log)"""
    sources = log_sources() if sources is None else sources
    hashes = [h.hex().encode() for h in blocks]
    needles = [b'hh ' + h for h in hashes]
    cache = {}

    def lines_of(i, content=None):
        if i not in cache:
            lines = (read_log_file(sources[i]) if content is None else content).split(b'\n')
            if lines and not lines[-1]:
                lines.pop()
            cache[i] = lines
        return cache[i]

    def step(pos, d):
        """The line before (d=-1) or after (d=1) pos (file index, line index); None at the ends"""
        i, k = pos[0], pos[1] + d
        while 0 <= i < len(sources):
            n = len(lines_of(i))
            if 0 <= k < n:
                return i, k
            if k < 0:
                i -= 1
                if i >= 0:
                    k += len(lines_of(i))
            else:
                i, k = i + 1, k - n
        return None

    tip = None  # the last line where a block of the fork became the peak
    for i in reversed(range(len(sources))):
        content = read_log_file(sources[i])
        at = max(content.rfind(n) for n in needles)
        if at >= 0:
            tip = (i, content.count(b'\n', 0, at))
            lines_of(i, content)
            break
    if tip is None:
        return None

    text = lambda pos: lines_of(pos[0])[pos[1]]
    peak = PEAK_LINE.search(text(tip))
    tip_height = int(peak.group(1)) if peak else 0
    reorg, pos = None, tip
    for _ in range(REORG_LOOKAHEAD):
        pos = step(pos, 1)
        if pos is None:
            break
        m = PEAK_LINE.search(text(pos))
        if m and int(m.group(2)) < tip_height:
            reorg = pos
            break

    before = []
    t_low = (line_time(text(tip)) or 0) - window
    pos = tip
    while len(before) < max_lines:
        pos = step(pos, -1)
        if pos is None:
            break
        t = line_time(text(pos))
        if t is not None and t < t_low:
            break
        before.append(pos)
    before.reverse()
    # every line from the tip to the reorg line, then the window after the last of them
    last = reorg or tip
    t_high = (line_time(text(last)) or 0) + window
    after, pos, passed, extra = [], tip, reorg is None, 0
    while True:
        pos = step(pos, 1)
        if pos is None:
            break
        if passed:
            t = line_time(text(pos))
            if (t is not None and t > t_high) or extra >= max_lines:
                break
            extra += 1
        after.append(pos)
        passed = passed or pos == last
    positions = before + [tip] + after

    rows, level, marked = [], '', set()
    for i, p in enumerate(positions):
        raw = text(p)
        if p == reorg or any(h in raw for h in hashes):
            marked.add(i)
        row = parse_log_line(raw.decode('utf-8', 'replace').rstrip('\r'), level)
        level = row[2]
        rows.append(row)
    return {'file': os.path.basename(sources[tip[0]]), 'lines': rows, 'peak': len(before),
            'reorg': positions.index(reorg) if reorg is not None else None, 'marked': marked}


LOG_TAIL_KEEP = 2000  # lines kept by the live log
LOG_TAIL_START_BYTES = 256 * 1024  # read from the end of the file when the live log opens
LOG_TAIL_POLL = 0.5  # seconds between two reads of the file
LOG_TAIL_IDLE = 5  # the thread stops when the screen has not asked for lines for this long
# time version service logger: LEVEL message (some loggers are padded with spaces before the ':')
LOG_LINE = re.compile(r'^\d{4}-\d\d-\d\dT(\S+) \S+ (\S+) \S+?\s*: ([A-Z]+)\s+(.*)$')


def parse_log_line(text: str, level: str = '') -> tuple:
    """(time, service, level, message) of a chia log line. A line without the header (a line of a
    traceback) has only its message and the level of the line before it"""
    m = LOG_LINE.match(text)
    if m:
        return m.group(1), m.group(2), m.group(3), m.group(4)
    return '', '', level, text


class LogTail:
    """Follows a log file like `tail -F`: a thread reads the new lines every LOG_TAIL_POLL, opens
    the new file when chia rotates it (or reads again from the start when it is truncated), and
    keeps the last LOG_TAIL_KEEP lines, parsed. The screen calls want() every frame: the thread
    starts on the first call and stops LOG_TAIL_IDLE seconds after the last one"""

    def __init__(self, path: str = CHIA_LOG, keep: int = LOG_TAIL_KEEP):
        self.path = path
        self.lines = collections.deque(maxlen=keep)  # (time, service, level, message)
        self.count = 0  # lines read since the start, to count the new lines of a paused view
        self.error = None
        self.lock = threading.Lock()
        self.thread = None
        self.last_wanted = 0.0

    def want(self):
        self.last_wanted = time.time()
        if self.thread is None or not self.thread.is_alive():
            self.thread = threading.Thread(target=self._run, daemon=True, name="following the chia log")
            self.thread.start()

    def snapshot(self):
        """(lines, count): a copy of the lines kept, and the count of lines read"""
        with self.lock:
            return list(self.lines), self.count

    def _add(self, raw_lines):
        with self.lock:
            level = self.lines[-1][2] if self.lines else ''
            for raw in raw_lines:
                row = parse_log_line(raw.decode('utf-8', 'replace').rstrip('\r'), level)
                level = row[2]
                self.lines.append(row)
            self.count += len(raw_lines)

    def _run(self):
        f = None
        inode = None
        partial = b''
        first_open = not self.lines  # back after a pause: go on from the start of the file
        while time.time() - self.last_wanted < LOG_TAIL_IDLE:
            try:
                st = os.stat(self.path)
                if f is not None and st.st_ino != inode:
                    # rotated: the rest of the old file, then the new one from its start
                    partial += f.read()
                    f.close()
                    f = None
                if f is None:
                    f = open(self.path, 'rb')
                    inode = st.st_ino
                    if first_open and st.st_size > LOG_TAIL_START_BYTES:
                        f.seek(st.st_size - LOG_TAIL_START_BYTES)
                        f.readline()  # the first line is cut
                    first_open = False
                elif st.st_size < f.tell():
                    f.seek(0)  # truncated
                    partial = b''
                chunk = f.read()
                if chunk:
                    parts = (partial + chunk).split(b'\n')
                    partial = parts.pop()
                    self._add(parts)
                self.error = None
            except FileNotFoundError:
                self.error = f"{self.path} not found, waiting for it"
                if f is not None:
                    f.close()
                    f = None
                first_open = False
            except Exception as e:
                logging(debug_logger, "ERROR", f"LogTail: {e}")
                self.error = f"reading the log: {e}"
            time.sleep(LOG_TAIL_POLL)
        if f is not None:
            f.close()


LIVE_LOG = LogTail()
