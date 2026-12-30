"""The known trees nearest to a tree with an unknown layer (the TREE page of the puzzle detail)"""
import sqlite3

import src.PUZZLEtiller as PUZ
import src.SCANtiller as SCAN


def nearest(monkeypatch, tree, known, limit=10):
    monkeypatch.setattr(SCAN, 'catalog_classification', lambda fp, reveal, example: {'label': f'name of {fp}'})
    monkeypatch.setattr(PUZ, 'label_name', lambda h: h)
    conn = sqlite3.connect(':memory:')
    conn.execute('CREATE TABLE trees (tree_fingerprint, layered_puzzle_fingerprint, seen_count, example_puzzle_reveal)')
    conn.execute('CREATE TABLE tree_folds (tree_fingerprint, collapsed_fingerprint, known)')
    for n, (text, spends, is_known) in enumerate(known):
        conn.execute('INSERT INTO trees VALUES (?,?,?,?)', (f't{n}', f'fp{n}', spends, b''))
        conn.execute('INSERT INTO tree_folds VALUES (?,?,?)', (f't{n}', text, is_known))
    return SCAN.nearest_known_trees(conn, PUZ.parse_tree_fingerprint(tree), limit)


def test_fewest_edits_then_most_spent(monkeypatch):
    found = nearest(monkeypatch, 'cat(3=x)', [('cat(3=std)', 5, 1), ('cat(3=offer)', 9, 1), ('cat(3=std(1=y))', 99, 1)])
    assert [(f['fingerprint'], f['edits'], f['spends']) for f in found] == [('fp1', 1, 9), ('fp0', 1, 5)]
    assert (found[0]['missing'], found[0]['added'], found[0]['label']) == (['x'], ['offer'], 'name of fp1')


def test_only_known_trees_with_a_layer_in_common(monkeypatch):
    assert nearest(monkeypatch, 'cat(3=x)', [('cat(3=z)', 5, 0), ('nft(2=std)', 5, 1), ('cat', 5, 1)]) == []


def test_the_limit_and_one_row_for_one_folded_tree(monkeypatch):
    known = [('cat(3=a)', 1, 1), ('cat(3=a)', 2, 1), ('cat(3=b)', 1, 1)]
    assert [f['spends'] for f in nearest(monkeypatch, 'cat(3=x)', known)] == [3, 1]
    assert len(nearest(monkeypatch, 'cat(3=x)', known, limit=1)) == 1
