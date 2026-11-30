"""The parts of create_table without curses: the columns, the window, the cursor, the tree"""
import random

from src.ELEMENTStiller import (TableSection, calc_size_column, table_columns, table_move,
                                table_tree_marks, table_texts, table_window)
from src.TYPEStiller import KeyboardState


class FakeScope:
    """What table_move uses of a Scope"""
    def __init__(self, cursor=0):
        self.cursor = cursor
        self.cursor_x = 0
        self.data = {}

    def update_no_sub(self, row_count, circular=True):
        if row_count:
            self.cursor = self.cursor % row_count if circular else min(max(self.cursor, 0), row_count - 1)


def old_columns(texts, legend, widths, width, cursor_x):
    """What the old calc_size_column gave: the shown columns as (start, width)"""
    rows = [list(r) for r in texts]
    colors = [[None] * len(texts[0]) for _ in texts]
    legend_copy = list(legend) if legend is not None else None
    scope = FakeScope()
    scope.cursor_x = cursor_x
    _, starts, dims = calc_size_column(rows, colors, legend_copy, scope, width, False, width,
                                       list(widths), [None] * len(texts[0]))
    return list(zip(starts, dims)), legend_copy


def test_columns_as_before():
    """table_columns gives the columns calc_size_column gave, on random tables and widths"""
    rnd = random.Random(7)
    for _ in range(3000):
        n = rnd.randint(1, 9)
        texts = [['x' * rnd.choice([0, 1, 3, 8, 15, 40, 90]) for _ in range(n)] for _ in range(rnd.randint(1, 6))]
        legend = None if rnd.random() < 0.3 else ['t' * rnd.randint(1, 14) for _ in range(n)]
        widths = [rnd.choice([None, None, None, 5, 12, 20]) for _ in range(n)]
        width = rnd.randint(20, 200)
        cursor_x = rnd.randint(0, n)
        old, old_legend = old_columns(texts, legend, widths, width, cursor_x)
        new = table_columns(texts, legend, widths, width, cursor_x)
        assert list(zip(new.starts, new.widths)) == old, (texts, legend, widths, width, cursor_x)
        if legend is not None:
            assert [legend[i] for i in new.shown] == old_legend


def test_window_keeps_the_cursor_and_no_empty_end():
    assert table_window(0, 0, 5, 20) == (0, 5)
    assert table_window(7, 0, 5, 20) == (3, 8)
    assert table_window(2, 3, 5, 20) == (2, 7)
    # rows above hidden and empty rows at the end (the window grew): it moves up
    assert table_window(18, 15, 10, 20) == (10, 20)
    assert table_window(1, 0, 10, 3) == (0, 10)  # fewer rows than fit: from the first


def rows_with_section():
    """5 rows, then a gap and a title (5, 6), then 3 rows in the section (7, 8, 9)"""
    return ([['a', 1]] * 5 + [[TableSection(), ''], [TableSection('title', tree=True), '']]
            + [['b', 2]] * 3)


def move(scope, rows, to, cycle=True, keys=None):
    """↑↓ move the cursor (to: where they put it), then the table runs"""
    scope.cursor = to
    table_move(scope, keys or KeyboardState(), rows, len(rows), 0, 3, cycle)
    return scope.cursor


def test_cursor_skips_the_sections_both_ways():
    rows = rows_with_section()
    scope = FakeScope()
    move(scope, rows, 4)
    assert move(scope, rows, 5) == 7  # down onto the gap: past the title too
    assert move(scope, rows, 6) == 4  # up onto the title: past the gap too


def test_cursor_goes_round_or_stops():
    rows = [[TableSection('top'), '']] + [['a', 1]] * 3 + [[TableSection('end'), '']]
    scope = FakeScope(1)
    move(scope, rows, 1)
    assert move(scope, rows, 0) == 3  # up onto the first row, a title: round to the last row
    assert move(scope, rows, 4) == 1  # down onto the last row, a title: round to the first
    scope = FakeScope(1)
    move(scope, rows, 1, cycle=False)
    assert move(scope, rows, 0, cycle=False) == 1  # the end: back down
    assert move(scope, rows, -1, cycle=False) == 1


def test_page_down_skips_down():
    rows = rows_with_section()
    scope = FakeScope()
    move(scope, rows, 2)
    keys = KeyboardState()
    keys.pageDown = True
    assert move(scope, rows, 2, keys=keys) == 7  # 2 + 3 = 5, the gap: down to the section's row


def test_tree_marks_and_texts():
    rows = rows_with_section()
    marks = table_tree_marks(rows)
    assert marks == {7: '│', 8: '│', 9: '└'}
    texts = table_texts(rows, None, 0, marks)
    assert texts[6] == ['title', '']
    assert texts[9] == ['  └ b', '2']
    assert texts[4] == ['a', '1']
    assert table_texts(rows, None, 0, marks, titles=False)[6] == []
    # a section without a tree, and a tree that ends at the next section
    rows = [[TableSection('x', tree=True), ''], ['a', 1], ['b', 2], [TableSection('y'), ''], ['c', 3]]
    assert table_tree_marks(rows) == {1: '│', 2: '└'}
