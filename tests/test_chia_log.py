import gzip
import io
import zlib
from datetime import datetime

from src.CHIALOGtiller import LogLoader, log_sources, write_archive, write_members

TIP = bytes.fromhex("88" * 32)


def line(t, message, level="INFO"):
    return f"2026-12-03T{t} 2.7.5 full_node chia.full_node.full_node: {level}     {message}\n"


def peak(t, height, hh, forked):
    return line(t, f"🌱 Updated peak to height {height}, weight 1, hh {hh}, ph 00, forked at {forked}, rh: 00")


def epoch(t):
    return datetime.fromisoformat(f"2026-12-03T{t}").timestamp()


def filler(hour, n):
    """n lines of one hour, a minute apart"""
    return [line(f"{hour:02}:{m % 60:02}:00.000", f"filler {hour} {m}") for m in range(n)]


def all_messages(loader):
    """every line, reading each piece (an archive without index becomes several pieces)"""
    messages, i = [], 0
    while i < len(loader.pieces):
        messages += [row[3] for row in loader.load(loader.pieces[i])]
        i += 1
    return messages


# ---------------------------------------------------------------- the archive in members

def test_members_are_whole_lines_and_plain_gzip(tmp_path):
    text = ''.join(filler(1, 50)).encode()
    out = io.BytesIO()
    members = write_members(io.BytesIO(text), out, piece_bytes=300)
    assert len(members) > 3
    assert gzip.decompress(out.getvalue()) == text  # zcat reads it
    data = out.getvalue()
    for offset, size, lines, t in members:
        part = zlib.decompress(data[offset:offset + size], 31)
        assert part.endswith(b'\n') and part.count(b'\n') == lines and t == epoch(part[11:23].decode())
    assert sum(m[2] for m in members) == 50


def test_a_member_in_a_traceback_has_the_time_of_the_one_before():
    text = (line("01:00:00.000", "Traceback (most recent call last):", "ERROR")
            + '  File "x.py", line 1\n' * 30 + line("01:00:05.000", "after it")).encode()
    members = write_members(io.BytesIO(text), io.BytesIO(), piece_bytes=200)
    assert len(members) > 2 and [t for *_, t in members[:-1]] == [epoch("01:00:00.000")] * (len(members) - 1)
    assert members[-1][3] == epoch("01:00:05.000")


# ---------------------------------------------------------------- the loader

def build(tmp_path, piece_bytes=400):
    """two archives (hours 1 and 2), a rotated file (3), debug.log (4)"""
    archive = tmp_path / "archive"
    archive.mkdir()
    for hour in (1, 2):
        write_archive(io.BytesIO(''.join(filler(hour, 30)).encode()),
                      archive / f"debug_2026-12-03T0{hour}-00-00.000.log.gz", piece_bytes=piece_bytes)
    rotated = tmp_path / "debug.log.1"
    rotated.write_text(''.join(filler(3, 30)))
    current = tmp_path / "debug.log"
    current.write_text(''.join(filler(4, 30)))
    return LogLoader([str(current), str(rotated)], archive, piece_bytes=piece_bytes)


def test_the_whole_log_in_order(tmp_path):
    loader = build(tmp_path)
    kinds = {p.kind for p in loader.pieces}
    assert kinds == {'member', 'plain'}
    messages = all_messages(loader)
    assert messages == [f"filler {h} {m}" for h in (1, 2, 3, 4) for m in range(30)]
    assert loader.total_row_count == 120  # exact once everything is read


def test_the_cursor_keeps_its_line_when_the_guesses_change(tmp_path):
    loader = build(tmp_path)
    guess = loader.total_row_count
    # the cursor on "filler 4 10", in debug.log, read before the rest
    piece, line = next((p, [r[3] for r in loader.load(p)].index("filler 4 10")) for p in loader.pieces
                       if p.source == len(loader.sources) - 1 and "filler 4 10" in [r[3] for r in loader.load(p)])
    loader.update_offset(loader.index_of(piece, line))
    all_messages(loader)  # every piece read: the counts before it change
    assert loader.total_row_count != guess or guess == 120
    rows, first = loader.get_items_hot_chunks()
    assert rows[loader.anchor_index() - first][3] == "filler 4 10"


def test_an_archive_without_index_is_left_out(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    (archive / "debug_2026-12-03T01-00-00.000.log.gz").write_bytes(gzip.compress(''.join(filler(1, 5)).encode()))
    log = tmp_path / "debug.log"
    log.write_text(''.join(filler(4, 5)))
    assert all_messages(LogLoader([str(log)], archive)) == [f"filler 4 {m}" for m in range(5)]


def test_an_archive_copy_of_a_rotated_file_is_read_once(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    rotated = tmp_path / "debug.log.1"
    rotated.write_text(peak("11:02:40.000", 100, "aa" * 32, 99))
    (archive / "debug_2026-12-03T11-02-40.000.log.gz").write_bytes(gzip.compress(rotated.read_bytes()))
    log = tmp_path / "debug.log"
    log.write_text(peak("11:02:54.237", 101, "bb" * 32, 100))
    assert log_sources([str(log), str(rotated)], archive) == [str(rotated), str(log)]


# ---------------------------------------------------------------- a reorg

def reorg_log(tmp_path, lines_before, lines_after, piece_bytes=400):
    archive = tmp_path / "archive"
    archive.mkdir(exist_ok=True)
    rotated = tmp_path / "debug.log.1"
    rotated.write_text(''.join(lines_before))
    log = tmp_path / "debug.log"
    log.write_text(''.join(lines_after))
    return LogLoader([str(log), str(rotated)], archive, piece_bytes=piece_bytes)


def test_the_peak_the_switch_and_the_lines_that_name_the_fork(tmp_path):
    loader = reorg_log(tmp_path, filler(10, 20) + [
        peak("11:02:40.000", 100, "aa" * 32, 99),
        peak("11:02:43.564", 101, TIP.hex(), 100),     # the orphaned tip becomes the peak
        line("11:02:44.000", f"block has equal weight as our peak, but fewer total iterations {TIP.hex()}"),
    ], [
        peak("11:02:54.237", 101, "bb" * 32, 100),     # forked under it: the switch, in the next file
        peak("11:03:00.000", 102, "cc" * 32, 101),
    ] + filler(12, 20))
    found = loader.find_reorg([TIP], epoch("11:02:40.000"))
    piece, i = found['reorg']
    assert loader.load(piece)[i][3].startswith("🌱 Updated peak to height 101") and "bb" * 32 in loader.load(piece)[i][3]
    assert loader.anchor == found['reorg']
    marked = sorted(loader.load(p)[i][3][:40] for p, i in loader.marked)
    assert len(marked) == 3 and loader.marked >= {found['peak'], found['reorg']}


def test_a_fork_whose_tip_was_never_the_peak(tmp_path):
    # blocks 101 and 102 of the fork were the peak; its tip 103 lost to another block at 103
    b101, b102, tip = (bytes.fromhex(c * 32) for c in ("11", "22", "33"))
    loader = reorg_log(tmp_path, [
        peak("11:02:40.000", 101, b101.hex(), 100),
        peak("11:02:41.000", 102, b102.hex(), 101),   # forked at 101 < 102 but before the last block
    ], [peak("11:02:50.000", 103, "bb" * 32, 100)])  # the switch: forked under 102
    found = loader.find_reorg([tip, b102, b101], epoch("11:02:40.000"))
    assert loader.load(found['reorg'][0])[found['reorg'][1]][3].find("bb" * 32) > 0
    assert len(loader.marked) == 3


def test_the_search_reads_only_the_pieces_around_the_block_time(tmp_path):
    loader = reorg_log(tmp_path, [peak("01:00:00.000", 101, TIP.hex(), 100)] + filler(5, 30),
                       filler(9, 30))
    assert loader.find_reorg([TIP], epoch("09:00:00.000")) is None  # 8 hours away: not read
    assert loader.find_reorg([TIP], epoch("01:00:00.000")) is not None
    assert loader.find_reorg([TIP]) is not None  # no block time: everything


def test_a_fork_not_in_the_log(tmp_path):
    loader = reorg_log(tmp_path, [peak("11:02:40.000", 100, "aa" * 32, 99)], filler(12, 5))
    assert loader.find_reorg([TIP], epoch("11:02:40.000")) is None


# ---------------------------------------------------------------- the search of the whole log

def piece_task(loader, piece):
    return loader.sources[piece.source], piece.kind, piece.offset, piece.size, loader.inodes.get(piece.source)


def test_search_piece_finds_the_lines_and_their_numbers(tmp_path):
    from src.CHIALOGtiller import search_piece
    from src.UTILStiller import parse_filter, filter_match
    loader = build(tmp_path, piece_bytes=10_000)  # one piece per file
    member = next(p for p in loader.pieces if p.kind == 'member')
    rows = loader.load(member)
    raw = ''.join(filler(1, 30)).splitlines()
    assert len(raw) == len(rows) == 30
    for query, column in [("filler 1 2", None), ('"filler 1 2"', None), ("1 1", 3),
                          ("FILLER -2 | 29", None), ("2026-12-03T01:05", 0), ("-info", 2), ("fillér", None)]:
        # the fast path finds what the filter of the screens finds, on the line or the column
        expected = [m for m in range(30) if filter_match(parse_filter(query), raw[m] if column is None else rows[m][column])]
        count, found = search_piece(piece_task(loader, member), parse_filter(query), column)
        assert count == len(expected), query
        assert [line for line, _ in found] == expected, query
        assert all(rows[line] == row for line, row in found)  # the numbers of the loader's rows
    assert [line for line, _ in search_piece(piece_task(loader, member), parse_filter('"filler 1 2"'), None)[1]] \
        == [2] + list(range(20, 30))
    count, found = search_piece(piece_task(loader, member), parse_filter("filler"), None, max_matches=0)
    assert (count, found) == (30, [])
    count, found = search_piece(piece_task(loader, member), parse_filter("filler"), None, max_matches=3)
    assert count == 30 and [line for line, _ in found] == [27, 28, 29]  # the newest


def test_the_search_of_the_whole_log_keeps_the_newest_in_order(tmp_path):
    import time
    from src.CHIALOGtiller import LogSearch
    from src.UTILStiller import parse_filter
    loader = build(tmp_path)
    search = LogSearch(loader, parse_filter('"filler 1 " | "filler 3 " | "filler 4 2"'), None, max_matches=40)
    deadline = time.time() + 60
    while not search.finished and time.time() < deadline and search.error is None:
        time.sleep(0.05)
    assert search.finished and search.error is None
    assert search.count == 30 + 30 + 11  # hour 1, hour 3, and 2, 20..29 of hour 4
    messages = [row[3] for _, _, row in search.matches]
    assert messages == ([f"filler 3 {m}" for m in range(30)][-29:] + ["filler 4 2"]
                        + [f"filler 4 {m}" for m in range(20, 30)])
    piece, line, row = search.matches[-1]
    assert search.index_of(piece, line) == len(search.matches) - 1 and loader.load(piece)[line] == row


def test_a_piece_read_after_the_index_does_not_move_the_cursor(tmp_path):
    # the screen takes the index of the anchor, a piece before it is read (its guessed count
    # becomes exact), then the table gives the same index back: the cursor did not move
    loader = build(tmp_path)  # archives without exact counts until read
    last = loader.pieces[-1]
    assert len(loader.load(last)) > 3
    loader.anchor = (last, 3)
    index = loader.anchor_index()
    guessed = [p for p in loader.pieces if not p.exact and p is not last]
    assert guessed
    for piece in guessed:
        loader.load(piece)
    assert loader.index_of(*loader.anchor) != index  # the index of its line changed
    loader.update_offset(index)
    assert loader.anchor == (last, 3)
    # a move is read from the anchor: one up is the line before it
    loader.update_offset(loader.anchor_index() - 1)
    assert loader.anchor == (last, 2)


def test_a_piece_without_a_time_takes_the_one_before(tmp_path):
    # an index written without the time of some members (by an older version): the reorg window
    # must still be able to leave them out
    import json
    loader = build(tmp_path)
    archive = sorted((tmp_path / "archive").glob("*.gz"))[1]
    index = json.loads((archive.parent / (archive.name + ".idx")).read_text())
    for member in index['members'][1:]:
        member[3] = None
    (archive.parent / (archive.name + ".idx")).write_text(json.dumps(index))
    loader = LogLoader(loader.sources[-2:], tmp_path / "archive", piece_bytes=400)
    pieces = [p for p in loader.pieces if loader.sources[p.source] == str(archive)]
    assert len(pieces) > 1
    assert all(p.time == pieces[0].time is not None for p in pieces)



def test_log_events_whole_log_and_tracebacks(tmp_path):
    from src.CHIALOGtiller import LogEvents
    archive = tmp_path / "archive"
    archive.mkdir()
    old = (line("09:00:00.000", "archived boom", "ERROR")
           + "".join(line(f"09:00:{i:02d}.500", f"filler {i}") for i in range(1, 20)))
    write_archive(io.BytesIO(old.encode()), archive / "debug_2026-12-03T09-00-00.000.log.gz", piece_bytes=400)
    log = tmp_path / "debug.log"
    log.write_text("".join(line(f"10:00:{i:02d}.000", f"filler {i}") for i in range(10))
                   + line("10:00:10.000", "boom", "ERROR") + "Traceback (most recent call last):\n"
                   + '  File "x.py", line 1\n' + line("10:00:10.000", "boom again", "ERROR")
                   + "".join(line(f"10:00:{i:02d}.000", f"filler {i}") for i in range(11, 30)))
    events = LogEvents("errors", r": ERROR ", paths=[str(log)], folder=archive, piece_bytes=400)
    events.load()
    assert events.error is None and len(events.series) == 3  # the archive too
    groups, total = events.groups_between(epoch("10:00:00.000"), epoch("10:01:00.000"))
    assert total == 2  # the same time, two lines: two rows
    assert [g['message'] for g in groups] == ["boom", "boom again"]
    assert groups[0]['lines'][1:] == ["Traceback (most recent call last):", '  File "x.py", line 1']
    assert len(groups[1]['lines']) == 1
    archived, _ = events.groups_between(epoch("09:00:00.000"), epoch("09:00:01.000"))
    assert archived[0]['message'] == "archived boom" and archived[0]['at'][0][0] == 'member'
    # the live log finds the row by its key, in a loader of its own
    loader = LogLoader(paths=[str(log)], folder=archive, piece_bytes=400)
    key, at = groups[1]['at']
    assert loader.load(loader.find_piece(key))[at][3] == "boom again"
    n = len(events.cache)
    with open(log, "a") as f:
        f.write(line("10:00:40.000", "new", "ERROR"))
    events.refresh()  # only the last piece is read again
    assert len(events.series) == 4 and len(events.cache) == n


def test_the_events_of_closed_files_are_saved(tmp_path, monkeypatch):
    import src.CHIALOGtiller as CHIALOG
    archive = tmp_path / "archive"
    archive.mkdir()
    write_archive(io.BytesIO("".join(line(f"09:00:{i:02d}.000", f"old {i}", "ERROR") for i in range(30)).encode()),
                  archive / "debug_2026-12-03T09-00-00.000.log.gz", piece_bytes=400)
    rotated, log = tmp_path / "debug.log.1", tmp_path / "debug.log"
    rotated.write_text("".join(line(f"10:00:{i:02d}.000", f"rotated {i}", "ERROR") for i in range(30)))
    log.write_text("".join(line(f"11:00:{i:02d}.000", f"now {i}", "ERROR") for i in range(30)))
    scanned = []
    real = CHIALOG.scan_piece
    monkeypatch.setattr(CHIALOG, 'scan_piece', lambda task, pattern: scanned.append(task[0]) or real(task, pattern))
    monkeypatch.setattr(CHIALOG, 'EVENTS_LOCAL', 1000)  # no processes: every scan is counted

    def load(pattern=r": ERROR "):
        scanned.clear()
        events = CHIALOG.LogEvents("errors", pattern, paths=[str(log), str(rotated)], folder=archive, piece_bytes=400)
        events.load()
        assert events.error is None
        return [list(getattr(events.series, name)) for name in ('times', 'file_idx', 'lines')]

    first = load()
    assert len(first[0]) == 90 and len(set(scanned)) == 3
    assert load() == first and set(scanned) == {str(log)}  # the others from the saved events
    assert load(r": WARNING ")[0] == [] and len(set(scanned)) == 3  # another pattern: not these
    load()
    rotated.write_text("".join(line(f"10:30:{i:02d}.000", f"other {i}", "ERROR") for i in range(20)))
    assert len(load()[0]) == 80 and set(scanned) == {str(log), str(rotated)}  # the file is another one
    (archive / "events_errors.zst").write_bytes(b"broken")
    assert len(load()[0]) == 80


def test_events_out_of_order_are_sorted_together():
    import src.HEATMAPtiller as HEAT
    series = HEAT.EventSeries()
    for k, t in enumerate([1.0, 3.0, 2.0, 3.0, 0.5]):
        series.append(t, k, k * 10, k * 100)
    series.sort()
    assert list(series.times) == [0.5, 1.0, 2.0, 3.0, 3.0] and list(series.file_idx) == [4, 0, 2, 1, 3]
    assert list(series.offsets) == [40, 0, 20, 10, 30] and list(series.lines) == [400, 0, 200, 100, 300]
    HEAT.EventSeries().sort()  # empty
