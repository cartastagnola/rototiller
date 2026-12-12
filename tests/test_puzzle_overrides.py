"""The puzzle overrides of catalog/overrides/puzzle_overrides.json: by lineage (the catalog name), then by
puzzle hash (rule A: only the catalog name counts), and the builder's end-of-run report"""
import json
import sys

import src.CONFtiller as CONF
from tests.conftest import ROOT

sys.path.insert(0, str(ROOT / 'resources' / 'puzzles'))
import PUZZLECATALOGiller as BUILDER  # noqa: E402

MOD = '(mod ({}) (q . 1))'


def entry(name, date, n, other_names=(), params='STRUCT INNER_PUZZLE'):
    return {'name': name, 'build': {'date': date, 'n': n}, 'clvm': MOD.format(params),
            'sources': [{'name': name}] + [{'name': other} for other in other_names]}


CATALOG = {
    'a1': entry('--src-layer', '2024-01-01', 1),
    'a2': entry('--src-layer', '2024-02-01', 2),
    'a3': entry('--src-layer', '2024-03-01', 3, params='INNER_PUZZLE STRUCT'),
    'b1': entry('--other-copy', '2024-01-01', 1, other_names=['--src-layer']),
}
HAND = {
    'lineages': {
        '--src-layer': {'family': 'SINGLETON', 'inner_arg': 2, 'by': 'person', 'builds_seen': 2},
    },
    'puzzles': {
        'a3': {'name': '--src-layer', 'inner_arg': 1, 'by': 'person'},
    },
}


def write_hand(tmp_path, hand):
    path = tmp_path / 'puzzle_overrides.json'
    path.write_text(json.dumps(hand))
    return path


def test_lineage_then_puzzle_hash(tmp_path):
    fields = CONF.puzzle_overrides_by_hash(CATALOG, write_hand(tmp_path, HAND))
    assert fields['a1'] == fields['a2'] == {'family': 'SINGLETON', 'inner_arg': 2}
    assert fields['a3'] == {'family': 'SINGLETON', 'inner_arg': 1}  # its own entry on top
    # b1 is also built as --src-layer, but its catalog name is --other-copy: no fields (rule A)
    assert 'b1' not in fields


def test_builder_merges_like_roto(tmp_path):
    path = write_hand(tmp_path, HAND)
    assert BUILDER.puzzle_overrides_by_hash(CATALOG, BUILDER.read_puzzle_overrides(path)) == \
        CONF.puzzle_overrides_by_hash(CATALOG, path)


def test_report_new_builds_and_moved_hashes(tmp_path):
    hand = BUILDER.read_puzzle_overrides(write_hand(tmp_path, HAND))
    report = dict(BUILDER.puzzle_overrides_report(CATALOG, hand, {'b1': ('--src-layer', '--other-copy')}))
    new = next(lines for title, lines in report.items() if title.startswith('to check: builds'))
    assert len(new) == 1 and new[0].endswith('2024-03-01 a3')  # 3 builds, 2 seen: the newest one
    moved = next(lines for title, lines in report.items() if title.startswith('puzzle hashes'))
    assert moved == ["b1: --src-layer -> --other-copy: fields "
                     "{'family': 'SINGLETON', 'inner_arg': 2} -> {}"]


def test_report_inner_arg_names_another_argument(tmp_path):
    hand = json.loads(json.dumps(HAND))
    del hand['puzzles']['a3']  # a3 takes inner_arg 2 of its lineage: there it is STRUCT
    report = dict(BUILDER.puzzle_overrides_report(CATALOG, BUILDER.read_puzzle_overrides(write_hand(tmp_path, hand)), {}))
    lines = next(lines for title, lines in report.items() if title.startswith('to check: inner_arg'))
    assert [line.rsplit(' ', 1)[-1] for line in lines] == ['INNER_PUZZLE', 'INNER_PUZZLE', 'STRUCT']
