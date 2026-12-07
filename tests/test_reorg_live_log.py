from types import SimpleNamespace

from src.SCREENStiller import live_log_reorg_match


def fork():
    return SimpleNamespace(tip_hash=bytes.fromhex("ab" * 32), fork_height=99, tip_height=102)


def test_matches_the_reorg_line_by_the_orphaned_height_range():
    lines = [
        ("12:00:00", "full_node", "INFO", "Peak is now 103"),
        ("12:00:01", "full_node", "WARNING", "Reorg: heights 100-102 rolled back"),
    ]

    assert live_log_reorg_match(lines, fork()) == 1


def test_matches_the_fork_hash_when_the_log_has_it():
    lines = [("", "", "", f"orphaned block {fork().tip_hash.hex()}")]

    assert live_log_reorg_match(lines, fork()) == 0


def test_does_not_match_an_unrelated_log_line_or_ambiguous_entries():
    selected_fork = fork()
    assert live_log_reorg_match([("", "", "INFO", "peak at height 102")], selected_fork) is None

    lines = [
        ("12:00:00", "full_node", "WARNING", "Reorg: heights 100-102 rolled back"),
        ("12:01:00", "full_node", "WARNING", "Reorg: heights 100-102 rolled back again"),
    ]
    assert live_log_reorg_match(lines, selected_fork) is None
