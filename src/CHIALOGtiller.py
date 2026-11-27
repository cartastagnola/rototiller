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
