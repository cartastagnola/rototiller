"""Archive of the chia log, and the whole log as one list of lines.

chia keeps only log_maxfilesrotation rotated files (7 of 50 MB by default, a few weeks), so each
rotated file (debug.log.1, debug.log.2, ...) is copied in ARCHIVE_DIR, gzip compressed (about 6x
smaller), and named by the time of its first line: a file that chia renamed (.1 -> .2) has the
same name in the archive, so it is copied once. The current debug.log is archived after chia
rotates it. An archive is gzip members of about PIECE_BYTES each, cut at the end of a line, so a
part of it can be read alone; its index (<name>.idx, JSON) has the offset, size, lines and time of
each member. It is still plain gzip: zcat, zgrep, zless read it.

LogLoader is the whole log (the archive, then chia's files) as pieces of about PIECE_BYTES, for a
table that loads them as it scrolls, like WDB.DataChunkLoader; find_reorg finds the lines of a
reorg in it, LogSearch a filter in all of it (in processes). LogTail follows the current debug.log like `tail -F`, for the live log screen.
"""

import bisect
import collections
import gzip
import json
import os
import re
import threading
import time
import zlib
import zstd
from array import array
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import src.CONFtiller as CONF
import src.HEATMAPtiller as HEAT
import src.UTILStiller as UTILS
from src.CONFtiller import debug_logger, logging

CHIA_LOG = str(Path(CONF.DEFAULT_ROOT_PATH) / CONF.config.get('logging', {}).get('log_filename', 'log/debug.log'))
CHIA_LOG_PATHS = [CHIA_LOG] + [f"{CHIA_LOG}.{i}" for i in range(1, 21)]  # the newest first
ARCHIVE_DIR = CONF.DB_FOLDER / 'chia_log'
ARCHIVE_EVERY = 3600  # seconds between two checks for new rotated files
PIECE_BYTES = 1 << 20  # text of a gzip member of the archive, and of a piece of the LogLoader

LINE_TIME = re.compile(rb'^(\d{4}-\d\d-\d\d)T(\d\d):(\d\d):(\d\d)(?:\.(\d{3}))?')
ANY_LINE_TIME = re.compile(LINE_TIME.pattern, re.M)  # at the start of any line of a text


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


def first_time(text: bytes):
    """Time of the first line of text that has one (a piece can start in a traceback)"""
    m = ANY_LINE_TIME.search(text)
    return line_time(text[m.start():m.start() + 23]) if m else None


def index_path(path) -> str:
    return f"{path}.idx"


def read_index(path):
    """The members of an archive [[offset, size, lines, time of its first line with one], ...],
    None without an index"""
    try:
        with open(index_path(path)) as f:
            return json.load(f)['members']
    except (OSError, ValueError, KeyError):
        return None


def write_members(src, out, piece_bytes: int = PIECE_BYTES) -> list:
    """Write the text of the file src in out as gzip members of about piece_bytes, cut at the end
    of a line; return the index of the members"""
    members = []
    rest = b''
    while True:
        block = src.read(piece_bytes)
        data = rest + block
        if not data:
            break
        if block:
            cut = data.rfind(b'\n') + 1
            if cut == 0:  # one line longer than a piece: wait for its end
                rest = data
                continue
            data, rest = data[:cut], data[cut:]
        else:
            rest = b''
        packed = gzip.compress(data, compresslevel=6, mtime=0)
        # a member without any time (in a traceback): the time of the one before
        t = first_time(data) or (members[-1][3] if members else None)
        members.append([out.tell(), len(packed), data.count(b'\n'), t])
        out.write(packed)
    return members


def write_archive(src, dest: Path, stat=None, piece_bytes: int = PIECE_BYTES):
    """Write the text of the file src as the archive dest and its index, each in a .part file
    first (named after the process: another one can write the same archive)"""
    part = Path(f"{dest}.{os.getpid()}.part")
    index_part = Path(f"{index_path(dest)}.{os.getpid()}.part")
    with open(part, 'wb') as out:
        members = write_members(src, out, piece_bytes)
    with open(index_part, 'w') as f:
        json.dump({'members': members}, f)
    if stat is not None:
        os.utime(part, (stat.st_atime, stat.st_mtime))
    os.replace(part, dest)
    os.replace(index_part, index_path(dest))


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
        with open(path, 'rb') as src:
            write_archive(src, dest, os.fstat(src.fileno()))  # chia can rename the file meanwhile
        new.append(dest)
        logging(debug_logger, "DEBUG", f"chia log archive: {path} -> {dest}")
    for part in folder.glob('*.part'):  # left by a process stopped while it wrote
        if time.time() - part.stat().st_mtime > 3600:
            part.unlink(missing_ok=True)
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


def log_sources(paths=CHIA_LOG_PATHS, folder=ARCHIVE_DIR) -> list:
    """The whole chia log as files, oldest first: the archive files that chia no longer has, then
    chia's files (an archive named like one of chia's rotated files is a copy of it)"""
    plain = [p for p in reversed(list(paths)) if os.path.exists(p)]
    copies = {archive_name(p) for p in plain if p != paths[0]}
    archived = sorted(Path(folder).glob('debug_*.log.gz')) if Path(folder).exists() else []
    return [str(a) for a in archived if a.name not in copies] + plain


# ---------------------------------------------------------------- the whole log, in pieces

AVG_LINE_BYTES = 250  # to guess the lines of a piece of chia's files not read yet (the scroll bar)
LOADER_NEAR = 2  # pieces kept loaded on each side of the one of the cursor
REORG_LOOKAHEAD = 5000  # lines after the last peak of the fork where the reorg line is looked for
REORG_SEARCH = 30 * 60  # seconds around the block time of a fork where its lines are looked for
PEAK_LINE = re.compile(rb'Updated peak to height (\d+),.* forked at (\d+),')


@dataclass(eq=False)
class LogPiece:
    """A part of the log, whole lines. kind: 'plain' bytes of one of chia's files (lines guessed
    until it is read), 'member' a gzip member of an archive (lines from its index)"""
    source: int
    offset: int
    size: int
    lines: int
    time: float = None  # of its first line
    kind: str = 'plain'
    exact: bool = False


class LogLoader:
    """The whole chia log as one list of lines, oldest first (log_sources), in pieces of about
    piece_bytes: the archive members and parts of chia's files (an archive without an index is
    left out). The lines of a part of chia's files are guessed until it is read, so the total is
    near (the scroll bar), and a
    line keeps its place: the cursor is the anchor, a piece and a line in it, and anchor_index()
    gives it again after the lines before it changed. The interface of WDB.DataChunkLoader for
    create_table: total_row_count, get_items_hot_chunks(), update_offset(). The piece of the
    cursor is read when the cursor gets there, the LOADER_NEAR ones on each side in a thread.
    chia's files stay open: chia renames them when it rotates, the open files keep their lines"""

    def __init__(self, paths=CHIA_LOG_PATHS, folder=ARCHIVE_DIR, piece_bytes: int = PIECE_BYTES):
        self.lock = threading.RLock()
        self.piece_bytes = piece_bytes
        self.sources = log_sources(paths, folder)
        self.files = {}  # source -> open file, chia's files
        self.inodes = {}  # source -> inode of chia's files: the search finds them after a rotation
        self.rows = collections.OrderedDict()  # piece -> its rows [time, service, level, message]
        self.pieces = []
        for i, path in enumerate(self.sources):
            self.pieces += self._source_pieces(i, path)
        # a piece without a time (an index written without it, a file that starts in a traceback):
        # the time of the piece before, else find_reorg could not leave it out of its window
        for before, piece in zip(self.pieces, self.pieces[1:]):
            if piece.time is None:
                piece.time = before.time
        self.version = 0  # +1 when the pieces or their lines change
        self._starts = None  # (version, the index of the first line of each piece)
        self._hot = None  # (version, piece, rows, first index)
        self.anchor = (self.pieces[-1], 0) if self.pieces else None
        self.given = None  # the index anchor_index gave last: update_offset reads the cursor against it
        self.marked = set()  # (piece, line): lines a screen shows on white
        self.thread = None

    # -- the pieces

    def _source_pieces(self, i: int, path: str) -> list:
        if path.endswith('.gz'):
            members = read_index(path)
            if members is None:
                logging(debug_logger, "DEBUG", f"LogLoader: {os.path.basename(path)} has no index, left out")
                return []
            return [LogPiece(i, off, size, lines, t, 'member', True) for off, size, lines, t in members if lines]
        f = open(path, 'rb')
        self.files[i] = f
        self.inodes[i] = os.fstat(f.fileno()).st_ino
        return self._split(i, f, os.fstat(f.fileno()).st_size, 'plain')

    def _split(self, i: int, f, size: int, kind: str) -> list:
        """The pieces of one of chia's files"""
        pieces, pos = [], 0
        while pos < size:
            end = pos + self.piece_bytes
            if end < size:
                f.seek(end)
                f.readline()  # to the end of the line
                end = min(f.tell(), size)
            else:
                end = size
            f.seek(pos)
            start = f.read(min(end - pos, 1 << 16))  # its first line with a time is near its start
            t = first_time(start) or (pieces[-1].time if pieces else None)  # in a traceback: the one before
            pieces.append(LogPiece(i, pos, end - pos, max((end - pos) // AVG_LINE_BYTES, 1), t, kind))
            pos = end
        return pieces

    def _text(self, piece: LogPiece) -> bytes:
        """The bytes of a piece"""
        if piece.kind == 'plain':
            with self.lock:
                f = self.files[piece.source]
                f.seek(piece.offset)
                return f.read(piece.size)
        with open(self.sources[piece.source], 'rb') as f:
            f.seek(piece.offset)
            return zlib.decompress(f.read(piece.size), 31)

    def load(self, piece: LogPiece) -> list:
        """The rows of a piece, read when it is not loaded; its lines are then exact"""
        with self.lock:
            if piece in self.rows:
                self.rows.move_to_end(piece)
                return self.rows[piece]
        rows, level = [], ''
        lines = self._text(piece).split(b'\n')
        if lines and not lines[-1]:
            lines.pop()
        for raw in lines:
            row = parse_log_line(raw.decode('utf-8', 'replace').rstrip('\r'), level)
            level = row[2]
            rows.append(list(row))
        if not rows:
            rows.append(['', '', '', ''])
        with self.lock:
            self.rows[piece] = rows
            if piece.lines != len(rows) or not piece.exact:
                piece.lines, piece.exact = len(rows), True
                self.version += 1
                if self.anchor and self.anchor[0] is piece:
                    self.anchor = (piece, min(self.anchor[1], piece.lines - 1))
            self._evict()
        return rows

    def _evict(self):
        if self.anchor is None:
            return
        k = self.pieces.index(self.anchor[0]) if self.anchor[0] in self.pieces else 0
        near = set(self.pieces[max(k - LOADER_NEAR - 1, 0):k + LOADER_NEAR + 2])
        near |= {p for p, _ in self.marked}
        for piece in [p for p in self.rows if p not in near]:
            del self.rows[piece]

    # -- the lines

    def starts(self) -> list:
        with self.lock:
            if self._starts is None or self._starts[0] != self.version:
                starts, n = [], 0
                for p in self.pieces:
                    starts.append(n)
                    n += p.lines
                starts.append(n)
                self._starts = (self.version, starts)
            return self._starts[1]

    @property
    def total_row_count(self) -> int:
        return self.starts()[-1]

    def index_of(self, piece: LogPiece, line: int) -> int:
        with self.lock:
            return self.starts()[self.pieces.index(piece)] + line

    def locate(self, index: int):
        """(piece, line) of the line at index"""
        with self.lock:
            starts = self.starts()
            if not self.pieces:
                return None
            k = min(max(bisect.bisect_right(starts, index) - 1, 0), len(self.pieces) - 1)
            return self.pieces[k], min(max(index - starts[k], 0), self.pieces[k].lines - 1)

    def anchor_index(self) -> int:
        """The index of the anchor line now (the lines before it can have changed); update_offset
        reads the cursor against it"""
        self.given = self.index_of(*self.anchor) if self.anchor else 0
        return self.given

    def marked_rows(self) -> set:
        with self.lock:
            return {self.index_of(p, line) for p, line in self.marked if p in self.pieces}

    def update_offset(self, index: int):
        """The cursor is at index: its piece is read now, the ones near it in a thread. index is
        read against the last anchor_index: the same, the cursor did not move and the anchor stays
        (a piece read meanwhile can have changed the index of its line); else the anchor moves by
        the difference, from its line"""
        if not self.pieces:
            return
        given = self.given
        if given is None or self.anchor is None or self.anchor[0] not in self.pieces:
            piece, line = self.locate(index)
        elif index == given:
            piece, line = self.anchor
        else:
            piece, line = self.locate(self.index_of(*self.anchor) + index - given)
        with self.lock:
            self.anchor = (piece, line)
        self.given = self.index_of(piece, line)
        if self.anchor[0] not in self.rows:
            self.load(self.anchor[0])
        self._preload()

    def _near(self) -> list:
        with self.lock:
            k = self.pieces.index(self.anchor[0])
            near = []
            for d in range(1, LOADER_NEAR + 1):
                near += [self.pieces[i] for i in (k + d, k - d) if 0 <= i < len(self.pieces)]
            return [p for p in near if p not in self.rows]

    def _preload(self):
        if self.thread is not None and self.thread.is_alive():
            return
        if not self._near():
            return

        def run():
            while True:
                todo = self._near()
                if not todo:
                    return
                try:
                    self.load(todo[0])
                except Exception as e:
                    logging(debug_logger, "ERROR", f"LogLoader: {e}")
                    return

        self.thread = threading.Thread(target=run, daemon=True, name="reading the chia log")
        self.thread.start()

    def get_items_hot_chunks(self):
        """(rows, index of the first one): the loaded pieces next to each other around the anchor"""
        with self.lock:
            if self.anchor is None:
                return [], 0
            piece = self.anchor[0]
            if self._hot is not None and self._hot[0] == self.version and self._hot[1] is piece \
                    and all(p in self.rows for p in self._hot[4]):
                return self._hot[2], self._hot[3]
            if piece not in self.rows:
                return [], self.index_of(piece, 0)
            k = self.pieces.index(piece)
            lo = k
            while lo > max(k - LOADER_NEAR, 0) and self.pieces[lo - 1] in self.rows:
                lo -= 1
            hi = k
            while hi < min(k + LOADER_NEAR, len(self.pieces) - 1) and self.pieces[hi + 1] in self.rows:
                hi += 1
            used = self.pieces[lo:hi + 1]
            rows = [row for p in used for row in self.rows[p]]
            first = self.starts()[lo]
            self._hot = (self.version, piece, rows, first, used)
            return rows, first

    def source_name(self, piece: LogPiece) -> str:
        return os.path.basename(self.sources[piece.source])

    # -- a piece known by another loader

    def piece_key(self, piece: LogPiece) -> tuple:
        """What names a piece for every loader: its archive and member, or the inode of chia's file
        and the offset (the file keeps its inode when chia renames it)"""
        if piece.kind == 'member':
            return ('member', self.sources[piece.source], piece.offset)
        return ('plain', self.inodes.get(piece.source), piece.offset)

    def find_piece(self, key: tuple):
        """The piece of this loader that piece_key named in another one, None when it is gone"""
        with self.lock:
            pieces = list(self.pieces)
        return next((p for p in pieces if self.piece_key(p) == key), None)

    # -- a reorg

    def find_reorg(self, blocks: list, timestamp: float = None, around: float = REORG_SEARCH):
        """The lines of a reorg. blocks: the header hashes of the blocks of the fork
        (ReorgScanner.fork_blocks); timestamp: its block time, the search reads only the pieces
        around it (all without it). A block is logged when it becomes the peak ('Updated peak to
        height H, ..., hh <hash>'); after the last block of the fork that did (not always its tip:
        the node can switch at the tip's height), the next peak line forked under it ('forked at
        F', F < H) is the switch to the other chain. Returns {'peak': (piece, line) of that last
        peak line, 'reorg': (piece, line) of the switch or None}, and sets the anchor on the switch
        (or the peak) and marked: the lines that name a block of the fork and the switch. None
        when no block of the fork is in those pieces (never the peak of the node, e.g. a block
        that lost the race, or the log has no INFO lines then)"""
        hashes = [h.hex().encode() for h in blocks]
        needles = [b'hh ' + h for h in hashes]

        def around_time():
            """The pieces from around before the time to around after it"""
            with self.lock:
                pieces = list(self.pieces)
            if timestamp is None:
                return pieces
            ends = [p.time for p in pieces[1:]] + [None]
            return [p for p, end in zip(pieces, ends)
                    if (p.time is None or p.time <= timestamp + around) and (end is None or end >= timestamp - around)]

        candidates = around_time()

        peak = None
        for piece in reversed(candidates):
            text = self._text(piece)
            at = max(text.rfind(n) for n in needles)
            if at >= 0:
                peak = (piece, text.count(b'\n', 0, at))
                lines = text.split(b'\n')
                m = PEAK_LINE.search(lines[peak[1]])
                height = int(m.group(1)) if m else 0
                break
        if peak is None:
            return None

        # the switch: the next peak line forked under the last peak of the fork
        reorg = None
        with self.lock:
            k = self.pieces.index(peak[0])
        line, seen = peak[1] + 1, 0
        while reorg is None and k < len(self.pieces) and seen < REORG_LOOKAHEAD:
            piece = self.pieces[k]
            lines = self._text(piece).split(b'\n')
            for i in range(line, len(lines)):
                m = PEAK_LINE.search(lines[i])
                if m and int(m.group(2)) < height:
                    reorg = (piece, i)
                    break
                seen += 1
                if seen >= REORG_LOOKAHEAD:
                    break
            k, line = k + 1, 0

        # the lines that name a block of the fork, from the piece before the peak to the switch
        last = reorg or peak
        with self.lock:
            k0, k1 = max(self.pieces.index(peak[0]) - 1, 0), self.pieces.index(last[0])
            span = self.pieces[k0:k1 + 1]
        marked = {last} if reorg else set()
        for piece in span:
            for i, raw in enumerate(self._text(piece).split(b'\n')):
                if any(h in raw for h in hashes):
                    marked.add((piece, i))
        for piece in span:
            self.load(piece)
        with self.lock:
            self.marked = marked
            self.anchor = last
        return {'peak': peak, 'reorg': reorg}


# ---------------------------------------------------------------- a filter over the whole log

SEARCH_MAX = 10_000  # matches kept, the newest
SEARCH_WORKERS = max(1, min(8, os.cpu_count() or 1))  # processes: gzip and lower() hold the GIL of a thread
SEARCH_IDLE = 30  # seconds: the processes stop after this long without a search (about 150 MB each)
SEARCH_FEW = 2000  # under this many times in a piece, a word is found with find, else with a regex
_search_pool = None
_search_lock = threading.Lock()
_search_running = 0
_search_last = 0.0


def read_piece(path: str, kind: str, offset: int, size: int, inode: int = None) -> bytes:
    """The text of a piece, in a process of the search. One of chia's files can have been renamed
    by a rotation since the LogLoader opened it: it is found again by its inode"""
    if kind == 'member':
        with open(path, 'rb') as f:
            f.seek(offset)
            return zlib.decompress(f.read(size), 31)
    for candidate in [path] + CHIA_LOG_PATHS:
        try:
            if inode is None or os.stat(candidate).st_ino == inode:
                with open(candidate, 'rb') as f:
                    f.seek(offset)
                    return f.read(size)
        except OSError:
            continue
    return b''


def search_keys(groups: list) -> list:
    """For each group of a filter (UTILS.parse_filter), the text its lines must have, to find the
    lines worth checking: its longest word, lowercase bytes; None for a group without one (only
    negated words, or not ASCII: bytes.lower() changes only ASCII)"""
    keys = []
    for group in groups:
        words = [text for negated, text in group if not negated and text.isascii()]
        keys.append(max(words, key=len).encode() if words else None)
    return keys


LOG_LINE_BYTES = re.compile(rb'^(\d{4}-\d\d-\d\dT\S+) \S+ (\S+) \S+?\s*: ([A-Z]+)\s+(.*)$')  # parse_log_line


def search_piece(task: tuple, groups: list, column, max_matches: int = SEARCH_MAX):
    """The lines of one piece that match the filter (UTILS.parse_filter), in a process of the
    search. column: an index of the row (parse_log_line), or None: the whole line as chia wrote
    it. task: (path, kind, offset, size, inode), read_piece. First the lines that have the key of
    a group (search_keys, in C: lower and find); then the filter on the lowercase bytes of those
    lines, unless it is one word (every line found has it); only the kept lines are parsed (none
    with max_matches 0: the count only). Returns (count, [(line, row)] the last max_matches)"""
    text = read_piece(*task)
    low = text.lower()
    keys = search_keys(groups)
    if None in keys:  # every line
        starts = [0] + [m.end() for m in re.finditer(b'\n', text)]
        if starts[-1] >= len(text):
            starts.pop()
    elif sum(low.count(k) for k in set(keys)) < SEARCH_FEW:  # a few: find jumps to them
        found = set()
        for key in set(keys):
            i = low.find(key)
            while i >= 0:
                found.add(low.rfind(b'\n', 0, i) + 1)
                end = low.find(b'\n', i)
                if end < 0:
                    break
                i = low.find(key, end + 1)
        starts = sorted(found)
    else:  # many: the start of each line that has one, once, in C
        has_key = re.compile(rb'(?m)^(?=[^\n]*?(?:' + b'|'.join(re.escape(k) for k in set(keys)) + rb'))')
        starts = [m.start() for m in has_key.finditer(low)]

    def end_of(start):
        end = text.find(b'\n', start)
        return end if end >= 0 else len(text)

    ascii_filter = all(word.isascii() for group in groups for _, word in group)
    if ascii_filter and column is None and len(groups) == 1 and len(groups[0]) == 1 and not groups[0][0][0]:
        matched = starts  # one word: the lines found are the ones that have it
    elif ascii_filter:
        words = [[(negated, word.encode()) for negated, word in group] for group in groups]
        matched = []
        for start in starts:
            line = low[start:end_of(start)]
            if column is not None:
                m = LOG_LINE_BYTES.match(text[start:end_of(start)])
                line = m.group(column + 1).lower() if m else (line if column == 3 else b'')
            if any(all((word in line) != negated for negated, word in group) for group in words):
                matched.append(start)
    else:  # a word that is not ASCII: the filter of the screens, on the text
        matched = []
        for start in starts:
            row = parse_log_line(text[start:end_of(start)].decode('utf-8', 'replace').rstrip('\r'))
            whole = text[start:end_of(start)].decode('utf-8', 'replace')
            if UTILS.filter_match(groups, whole if column is None else row[column]):
                matched.append(start)

    kept = matched[-max_matches:] if max_matches else []
    rows, line, before = [], 0, 0
    for start in kept:
        line += text.count(b'\n', before, start)
        before = start
        row = parse_log_line(text[start:end_of(start)].decode('utf-8', 'replace').rstrip('\r'))
        rows.append((line, list(row)))
    return len(matched), rows


def search_pool():
    """The processes of the search ('spawn': roto has threads), started by the first search"""
    global _search_pool, _search_running
    with _search_lock:
        if _search_pool is None:
            import multiprocessing as mp
            from concurrent.futures import ProcessPoolExecutor
            _search_pool = ProcessPoolExecutor(SEARCH_WORKERS, mp_context=mp.get_context('spawn'),
                                               initializer=_search_worker_init, initargs=(os.getpid(),))
        _search_running += 1
        return _search_pool


def _search_worker_init(parent: int):
    """In each process of the search: it ends when roto is gone. roto ends with os._exit
    (UTILS.exit_now), which does not stop the pool: the processes would stay, waiting"""
    def watch():
        while os.getppid() == parent:
            time.sleep(1)
        os._exit(0)
    threading.Thread(target=watch, daemon=True, name="the end of roto").start()


def _search_ended():
    """A search finished or was cancelled: the processes stop SEARCH_IDLE seconds after the last"""
    global _search_running, _search_last
    with _search_lock:
        _search_running = max(_search_running - 1, 0)
        _search_last = time.time()
    timer = threading.Timer(SEARCH_IDLE + 1, _stop_idle_pool)
    timer.daemon = True
    timer.start()


def _stop_idle_pool():
    global _search_pool
    with _search_lock:
        if _search_pool is not None and not _search_running and time.time() - _search_last >= SEARCH_IDLE:
            _search_pool.shutdown(wait=False, cancel_futures=True)
            _search_pool = None


class LogSearch:
    """A filter (UTILS.parse_filter) over the whole log of a LogLoader, in SEARCH_WORKERS processes,
    the newest pieces first (search_piece), a few at a time: once the newest max_matches are
    found, the older pieces only count theirs. matches: the newest max_matches (piece, line, row)
    in the order of the log, filled as the pieces are searched; keys: their (rank of the piece,
    line); count: all the lines found; done / total: the pieces searched (the progress bar);
    version: +1 at each piece. cancel() when the filter changes"""

    def __init__(self, loader: 'LogLoader', groups: list, column=None, max_matches: int = SEARCH_MAX):
        with loader.lock:
            pieces = list(loader.pieces)
        self.rank = {piece: k for k, piece in enumerate(pieces)}
        self.todo = list(reversed(pieces))  # the newest first
        self.task = lambda p: (loader.sources[p.source], p.kind, p.offset, p.size, loader.inodes.get(p.source))
        self.groups, self.column = groups, column
        self.keys, self.matches = [], []
        self.count = self.done = self.version = 0
        self.total = len(pieces)
        self.max = max_matches
        self.error = None
        self.cancelled = False
        self.lock = threading.Lock()
        self.futures = []
        self.pool = search_pool()
        if not pieces:
            _search_ended()
        for _ in range(SEARCH_WORKERS * 2):
            self._submit()

    @property
    def finished(self) -> bool:
        return self.done >= self.total

    def _submit(self):
        """The next piece; its rows only while the newest max_matches are not all found"""
        with self.lock:
            if self.cancelled or not self.todo:
                return
            piece = self.todo.pop(0)
            limit = self.max if len(self.keys) < self.max else 0
        try:
            future = self.pool.submit(search_piece, self.task(piece), self.groups, self.column, limit)
        except RuntimeError as e:  # the pool was stopped
            self.error = f"searching the log: {e}"
            return
        self.futures.append(future)
        future.add_done_callback(lambda f: self._merge(piece, f))

    def _merge(self, piece, future):
        if self.cancelled or future.cancelled():
            return
        try:
            count, found = future.result()
        except Exception as e:
            self.error = f"searching the log: {e}"
            count, found = 0, []
        rank = self.rank[piece]
        with self.lock:
            self.count += count
            if found:
                at = bisect.bisect_left(self.keys, (rank, -1))
                self.keys[at:at] = [(rank, line) for line, _ in found]
                self.matches[at:at] = [(piece, line, row) for line, row in found]
                over = len(self.keys) - self.max
                if over > 0:  # the oldest go
                    del self.keys[:over]
                    del self.matches[:over]
            self.done += 1
            self.version += 1
            ended = self.done == self.total
        if ended:
            _search_ended()
        else:
            self._submit()

    def index_of(self, piece, line):
        """The index of a match in matches, None when it is not (or no longer) there"""
        key = (self.rank.get(piece, -1), line)
        with self.lock:
            i = bisect.bisect_left(self.keys, key)
            return i if i < len(self.keys) and self.keys[i] == key else None

    def cancel(self):
        if self.cancelled:
            return
        self.cancelled = True
        for future in self.futures:
            future.cancel()
        if not self.finished:
            _search_ended()


# ---------------------------------------------------------------- events of the whole log (the heat maps)

EVENTS_LOCAL = 4  # pieces to scan or fewer: in the thread, not in the processes of the search
EVENTS_LOCAL_PLAIN = 64  # the same when none is of the archive: nothing to unpack, ~2 ms a piece
EVENTS_SAVE_VERSION = 1  # of the saved events (LogEvents._save): +1 when scan_piece finds other lines
EVENT_CONTINUATION_MAX = 200  # lines without a time kept after a line of an event (a traceback)


def scan_piece(task: tuple, pattern: bytes) -> tuple:
    """The lines of one piece that have a time and match pattern (a regex), in a process of the
    search or in a thread. task: read_piece. Returns (array of their line numbers in the piece,
    array of their times)"""
    text = read_piece(*task)
    lines, times = array('L'), array('d')
    line, before, last_start = 0, 0, -1
    for m in re.finditer(pattern, text):
        start = text.rfind(b'\n', 0, m.start()) + 1
        if start == last_start:  # the line again
            continue
        last_start = start
        t = line_time(text[start:start + 23])
        if t is None:
            continue
        line += text.count(b'\n', before, start)
        before = start
        lines.append(line)
        times.append(t)
    return lines, times


class LogEvents:
    """The events of the whole log (the pieces of a LogLoader: the archive and chia's files) for a
    heat map: the lines with a time that match a regex. load() and refresh() run in a thread:
    refresh() takes a new LogLoader and scans only the pieces it does not know yet (piece_key and
    the size: the last piece of chia's file grows; the archive never changes), in the processes of
    the search when they are many. The events of the files that do not change any more (the archive and
    chia's rotated files) are saved beside the archive (saved_path), so the next roto reads only
    chia's current file. series: a HEAT.EventSeries, file_idx the rank of the piece,
    lines the line in the piece; replaced, not changed. groups_between() gives the lines of a time"""

    def __init__(self, name: str, match: str, paths=CHIA_LOG_PATHS, folder=ARCHIVE_DIR,
                 piece_bytes: int = PIECE_BYTES):
        self.name = name
        self.pattern = match.encode()
        self.where = (paths, folder, piece_bytes)  # of the LogLoader
        self.saved_path = Path(folder) / f"events_{name}.zst"
        self.series = HEAT.EventSeries()
        self.loader = None
        self.pieces = []  # the pieces of the loader, by rank: series.file_idx
        self.cache = {}  # (piece_key, size) -> (lines, times)
        self._base = None  # (keys, EventSeries) of every piece but the last, sorted: a refresh adds the last
        self.status = 'not loaded'
        self.error = None
        self.loaded = False
        self.lock = threading.Lock()
        self.last_refresh = 0

    @property
    def files(self) -> list:
        return list(self.loader.sources) if self.loader else []

    def load(self):
        self.refresh()

    def _save_keys(self, loader, pieces) -> list:
        """For each piece its name in the saved events, None for a piece of chia's current file. A
        rotated file is named by its inode, size and time of change: an inode is used again"""
        files = {}
        for source, path in enumerate(loader.sources):
            try:
                stat = os.stat(path)
            except OSError:
                continue
            if path != self.where[0][0] and stat.st_ino == loader.inodes.get(source, stat.st_ino):
                files[source] = f"{stat.st_ino} {stat.st_size} {stat.st_mtime_ns}"
        return [f"{Path(loader.sources[p.source]).name} {p.offset} {p.size}" if p.kind == 'member'
                else f"{files[p.source]} {p.offset} {p.size}" if p.source in files else None for p in pieces]

    def _read_saved(self, names: list, keys: list) -> int:
        """Fill the cache with the saved events of these pieces; how many. A file that is missing,
        broken or of another pattern: 0, all is scanned"""
        try:
            text = zstd.decompress(self.saved_path.read_bytes())
            end = text.index(b'\n')
            head = json.loads(text[:end])
            if head['version'] != EVENTS_SAVE_VERSION or head['pattern'] != self.pattern.decode():
                return 0
            lines, times = array('L'), array('d')
            middle = end + 1 + head['events'] * lines.itemsize
            if len(text) != middle + head['events'] * times.itemsize:
                return 0
            lines.frombytes(memoryview(text)[end + 1:middle])
            times.frombytes(memoryview(text)[middle:])
            by_name = {name: key for name, key in zip(names, keys) if name}
            at = found = 0
            for name, n in head['pieces']:
                if name in by_name:
                    self.cache[by_name[name]] = (lines[at:at + n], times[at:at + n])
                    found += 1
                at += n
            return found
        except FileNotFoundError:
            return 0
        except Exception as e:
            logging(debug_logger, "ERROR", f"saved events of the chia log, {self.name}: {e}")
            return 0

    def _save(self, names: list, keys: list):
        """Save the events of the pieces that do not change any more, in one file"""
        kept = [(name, self.cache[key]) for name, key in zip(names, keys) if name]
        lines, times = array('L'), array('d')
        for _, (piece_lines, piece_times) in kept:
            lines.extend(piece_lines)
            times.extend(piece_times)
        head = {'version': EVENTS_SAVE_VERSION, 'pattern': self.pattern.decode(), 'events': len(times),
                'pieces': [(name, len(found[1])) for name, found in kept]}
        part = Path(f"{self.saved_path}.{os.getpid()}.part")  # the archive removes the *.part left behind
        try:
            part.write_bytes(zstd.compress(json.dumps(head).encode() + b'\n' + lines.tobytes() + times.tobytes(), 3))
            os.replace(part, self.saved_path)
        except OSError as e:
            logging(debug_logger, "ERROR", f"events of the chia log not saved, {self.name}: {e}")

    def refresh(self):
        with self.lock:
            try:
                if not self.loaded:
                    self.status = 'loading'
                loader = LogLoader(*self.where)
                with loader.lock:
                    pieces = list(loader.pieces)
                if not pieces:
                    raise FileNotFoundError(f"no chia log: {', '.join(CHIA_LOG_PATHS)}")
                keys = [(loader.piece_key(p), p.size) for p in pieces]
                names = None
                if not self.loaded:
                    names = self._save_keys(loader, pieces)
                    self._read_saved(names, keys)
                todo = [k for k, key in enumerate(keys) if key not in self.cache]
                task = lambda p: (loader.sources[p.source], p.kind, p.offset, p.size, loader.inodes.get(p.source))
                if len(todo) <= EVENTS_LOCAL or (len(todo) <= EVENTS_LOCAL_PLAIN
                                                 and all(pieces[k].kind == 'plain' for k in todo)):
                    for k in todo:
                        self.cache[keys[k]] = scan_piece(task(pieces[k]), self.pattern)
                else:
                    pool = search_pool()
                    try:
                        futures = {pool.submit(scan_piece, task(pieces[k]), self.pattern): k for k in todo}
                        from concurrent.futures import as_completed
                        for done, future in enumerate(as_completed(futures), 1):
                            self.cache[keys[futures[future]]] = future.result()
                            if not self.loaded:
                                self.status = f"reading the log and its archive {100 * done // len(todo)}%"
                    finally:
                        _search_ended()
                if self._base is None or self._base[0] != keys[:-1]:
                    base = HEAT.EventSeries()
                    for rank, key in enumerate(keys[:-1]):
                        self._add_events(base, rank, *self.cache[key])
                    base.sort()
                    self._base = (keys[:-1], base)
                base = self._base[1]
                series = HEAT.EventSeries()  # the base copied (in C), then the last piece
                series.times, series.file_idx = array('d', base.times), array('H', base.file_idx)
                series.offsets, series.lines = array('Q', base.offsets), array('L', base.lines)
                lines, times = self.cache[keys[-1]]
                if times and len(base) and min(times) < base.times[-1]:
                    self._add_events(series, len(keys) - 1, lines, times)
                    series.sort()  # rare: lines of the last piece older than the base
                else:
                    order = sorted(range(len(times)), key=times.__getitem__)
                    self._add_events(series, len(keys) - 1, array('L', (lines[i] for i in order)),
                                     array('d', (times[i] for i in order)))
                series.start = next((p.time for p in pieces if p.time), None)
                series.version = self.series.version + 1
                known = set(keys)  # the pieces gone (a part of chia's file that grew): forgotten
                self.cache = {key: v for key, v in self.cache.items() if key in known}
                self.loader, self.pieces, self.series = loader, pieces, series
                self.error = None
                self.loaded = True
                self.status = 'loaded'
                if names and any(names[k] for k in todo):  # new since the last save
                    self._save(names, keys)
            except Exception as e:
                self.error = f"{self.name}: {e}"
                self.status = 'error'
            self.last_refresh = time.time()

    @staticmethod
    def _add_events(series, rank: int, lines, times):
        """The events of one piece at the end of series, in C (no loop over the events)"""
        n = len(times)
        series.times.extend(times)
        series.lines.extend(lines)
        series.file_idx.extend(array('H', [rank]) * n)
        series.offsets.extend(array('Q', [0]) * n)

    def groups_between(self, t0: float, t1: float, max_groups: int = 5000):
        """The events in [t0, t1): each one its line and the lines without a time after it (a
        traceback), at most EVENT_CONTINUATION_MAX. Returns (groups, total): the first max_groups
        in the order of time, {'time', 'service', 'level', 'message' (of its line), 'at':
        (piece_key, line) of its line, 'lines': its lines as chia wrote them}"""
        with self.lock:
            series, loader, pieces = self.series, self.loader, list(self.pieces)
        if loader is None:
            return [], 0
        i0, i1 = series.index_range(t0, t1)
        texts = {}

        def lines_of(rank):
            if rank not in texts:
                raw = loader._text(pieces[rank]).split(b'\n')
                if raw and not raw[-1]:
                    raw.pop()
                texts[rank] = [r.decode('utf-8', 'replace').rstrip('\r') for r in raw]
            return texts[rank]

        groups = []
        for i in range(i0, min(i1, i0 + max_groups)):
            rank, line = series.file_idx[i], series.lines[i]
            rows = lines_of(rank)
            if line >= len(rows):
                continue
            time_text, service, level, message = parse_log_line(rows[line])
            group = [rows[line]]
            r, k = rank, line + 1
            while len(group) <= EVENT_CONTINUATION_MAX:
                if k >= len(lines_of(r)):
                    if r + 1 >= len(pieces) or pieces[r + 1].source != pieces[r].source:
                        break
                    r, k = r + 1, 0
                    continue
                if LINE_TIME.match(lines_of(r)[k].encode()):
                    break
                group.append(lines_of(r)[k])
                k += 1
            groups.append({'time': time_text, 'service': service, 'level': level, 'message': message,
                           'at': (loader.piece_key(pieces[rank]), line), 'lines': group})
        return groups, i1 - i0


LOG_TAIL_KEEP = 2000  # lines kept by the live log
LOG_TAIL_START_BYTES = 256 * 1024  # read from the end of the file when the live log opens
LOG_TAIL_POLL = 0.5  # seconds between two reads of the file
LOG_TAIL_IDLE = 5  # the thread stops when the screen has not asked for lines for this long
# time version service logger: LEVEL message (some loggers are padded with spaces before the ':')
LOG_LINE = re.compile(r'^(\d{4}-\d\d-\d\dT\S+) \S+ (\S+) \S+?\s*: ([A-Z]+)\s+(.*)$')


def parse_log_line(text: str, level: str = '') -> tuple:
    """(time, service, level, message) of a chia log line, the time with its date as chia writes
    it (2026-12-03T11:02:43.564: a filter finds a day). A line without the header (a line of a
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
