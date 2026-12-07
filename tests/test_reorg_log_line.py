import gzip

from src.CHIALOGtiller import log_sources, reorg_log_window

TIP = bytes.fromhex("88" * 32)


def line(t, message, level="INFO"):
    return f"2026-12-03T11:{t} 2.7.5 full_node chia.full_node.full_node: {level}     {message}\n"


def peak(t, height, hh, forked):
    return line(t, f"🌱 Updated peak to height {height}, weight 1, hh {hh}, ph 00, forked at {forked}, rh: 00")


def write(path, lines):
    path.write_text(''.join(lines))
    return str(path)


def test_the_tip_and_the_reorg_line_in_their_window(tmp_path):
    log = write(tmp_path / "debug.log", [
        line("00:00.000", "too early: more than the window before the tip"),
        peak("02:40.000", 100, "aa" * 32, 99),
        peak("02:43.564", 101, TIP.hex(), 100),     # the orphaned tip becomes the peak
        line("02:44.000", "some other line"),
        peak("02:54.237", 101, "bb" * 32, 100),     # forked under the tip: the reorg
        peak("03:00.000", 102, "cc" * 32, 101),
        line("09:00.000", "too late"),
    ])
    found = reorg_log_window([TIP], [log], window=60)
    messages = [row[3] for row in found['lines']]
    assert found['file'] == "debug.log"
    assert len(messages) == 5 and "too" not in ' '.join(messages)
    assert TIP.hex() in messages[found['peak']] and "hh " + "bb" * 32 in messages[found['reorg']]
    assert found['marked'] == {found['peak'], found['reorg']}


def test_a_line_that_names_the_tip_is_marked_too(tmp_path):
    log = write(tmp_path / "debug.log", [
        peak("02:43.564", 101, TIP.hex(), 100),
        line("02:44.000", f"block has equal weight as our peak, but fewer total iterations {TIP.hex()}"),
        peak("02:54.237", 101, "bb" * 32, 100),
    ])
    assert reorg_log_window([TIP], [log])['marked'] == {0, 1, 2}


def test_the_reorg_line_in_the_next_file_and_the_tip_in_the_archive(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    with gzip.open(archive / "debug_2026-12-03T11-00-00.000.log.gz", 'wt') as f:
        f.write(peak("02:40.000", 100, "aa" * 32, 99) + peak("02:43.564", 101, TIP.hex(), 100))
    log = write(tmp_path / "debug.log", [peak("02:54.237", 102, "bb" * 32, 100)])
    sources = log_sources([log], archive)
    found = reorg_log_window([TIP], sources)
    assert found['file'] == "debug_2026-12-03T11-00-00.000.log.gz"
    assert (found['peak'], found['reorg'], len(found['lines'])) == (1, 2, 3)


def test_an_archive_copy_of_a_rotated_file_is_read_once(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    rotated = write(tmp_path / "debug.log.1", [peak("02:40.000", 100, "aa" * 32, 99)])
    with gzip.open(archive / "debug_2026-12-03T11-02-40.000.log.gz", 'wt') as f:
        f.write(peak("02:40.000", 100, "aa" * 32, 99))
    log = write(tmp_path / "debug.log", [peak("02:54.237", 101, "bb" * 32, 100)])
    assert log_sources([log, rotated], archive) == [rotated, log]


def test_the_tip_line_without_a_reorg_after_it(tmp_path):
    log = write(tmp_path / "debug.log", [peak("02:40.000", 100, "aa" * 32, 99), peak("02:43.564", 101, TIP.hex(), 100)])
    found = reorg_log_window([TIP], [log])
    assert (found['peak'], found['reorg']) == (1, None)


def test_a_tip_never_logged_as_the_peak(tmp_path):
    log = write(tmp_path / "debug.log", [peak("02:40.000", 100, "aa" * 32, 99)])
    assert reorg_log_window([TIP], [log]) is None


def test_a_fork_whose_tip_was_never_the_peak(tmp_path):
    # blocks 101 and 102 of the fork were the peak; its tip 103 lost to another block at 103
    b101, b102, tip = (bytes.fromhex(c * 32) for c in ("11", "22", "33"))
    log = write(tmp_path / "debug.log", [
        peak("02:40.000", 101, b101.hex(), 100),
        peak("02:41.000", 102, b102.hex(), 101),   # forked at 101 < 102 but before the last block
        peak("02:50.000", 103, "bb" * 32, 100),    # the switch: forked under 102
    ])
    found = reorg_log_window([tip, b102, b101], [log])
    assert (found['peak'], found['reorg'], found['marked']) == (1, 2, {0, 1, 2})
