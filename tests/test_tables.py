"""The parts of create_table without curses: the columns, the window, the cursor, the tree"""
import random

from src.ELEMENTStiller import (TableSection, cast_table_items_to_string, table_columns, table_move,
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


def test_window_shows_the_section_titles_above_it_on_the_way_up():
    sections = {0, 5, 6}.__contains__  # row 0 a title (it can not be selected), 5 and 6 a gap and a title
    # back up to row 1, the first that can be selected: the title above it comes into view
    assert table_window(1, 1, 5, 20, sections) == (0, 5)
    assert table_window(7, 7, 5, 20, sections) == (5, 10)  # the gap and the title of row 7's section
    assert table_window(9, 5, 5, 20, sections) == (5, 10)  # nothing above: as before
    assert table_window(11, 7, 5, 20, sections) == (7, 12)  # the cursor at the bottom: it stays in view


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


# --- the old column code (ELEMENTStiller before create_table, 2026-11-30), kept as the reference of
# test_columns_as_before. It changes the lists it receives
def delete_table_column_LEGACY(table, idx_col):
    if idx_col < 0:
        return [row[:idx_col] for row in table]
    else:
        return [row[:idx_col] + row[idx_col + 1:] for row in table]


def delete_table_column(table, idx_col):
    for row in table:
        row.pop(idx_col)


def calc_size_column(data_table, data_table_color, data_table_legend, scope, max_table_width,
                     multiple_selection, x_tab_size, column_widths, formatters):
    """Return max_dims, but it changes also all the data table input to trunkate the tab
    if needed
    column_widths: it is possible to set fixed size to columns
    """

    casted_data_table = cast_table_items_to_string(data_table, formatters)

    n_rows = len(data_table)
    n_columns = len(data_table[0])

    ### calculate max dim for columns
    max_dims_origin = [0] * n_columns
    total_dims = 0
    x_col_start = [0]
    x_col_dim = []
    column_separator = 3
    for idx in range(n_rows):
        for idx2, u in enumerate(casted_data_table[idx]):
            if len(str(u)) > max_dims_origin[idx2]:
                max_dims_origin[idx2] = len(u)

    # trim string too long (if str > 2/3 of the witdh of the table)
    # max_dims[0] is the first columns, it should have more space in some cases
    # but here is not clear... WIP
    max_dims = [0] * n_columns
    max_str_length = int((x_tab_size - max_dims[0]) * (2/3))
    for n, i in enumerate(max_dims_origin):
        if column_widths[n]:
            max_dims[n] = column_widths[n]
        elif i > max_str_length:
            max_dims[n] = max_str_length
        else:
            max_dims[n] = i

    if data_table_legend is not None:
        #assert length legend == n_columns
        for idx, i in enumerate(data_table_legend):
            if len(i) > max_dims[idx]:
                max_dims[idx] = len(i)

    # add separator
    max_dims[0] += column_separator * 2  # first column double space
    total_dims += max_dims[0]
    for idx in range(1, n_columns):
        max_dims[idx] += column_separator
        total_dims += max_dims[idx]

    ### add selection column
    if multiple_selection:
        n_columns += 1  # add the selection column
        x_col_start[0] += 7  # add the selection column
        #max_dims.insert(0, 7)
    else:
        x_col_start[0] += 1  # add CONST, one char before the column

    ### scroll horizontally
    idx_fix_item = 1  # CONST fixed element orizontally
    if scope.cursor_x < 0:
        scope.cursor_x = 0
    elif scope.cursor_x > (n_columns - idx_fix_item - 1):
        scope.cursor_x = (n_columns - idx_fix_item - 1)

    scope_x = scope.cursor_x
    # remove column based on the cursor value
    while scope_x > 0:  # and total_dims > max_table_width:
        dim = max_dims.pop(idx_fix_item)
        max_dims_origin.pop(idx_fix_item)
        delete_table_column(data_table, idx_fix_item)
        delete_table_column(data_table_color, idx_fix_item)
        formatters.pop(idx_fix_item)
        column_widths.pop(idx_fix_item)
        if data_table_legend is not None:
            data_table_legend.pop(idx_fix_item)
        total_dims -= dim
        scope_x -= 1


    ### remove last column until there is enough space
    def remove_last_column():
        dim = max_dims.pop(-1)
        max_dims_origin.pop(-1)
        delete_table_column(data_table, -1)
        delete_table_column(data_table_color, -1)
        formatters.pop(-1)
        column_widths.pop(-1)
        if data_table_legend is not None:
            data_table_legend.pop(-1)
        return dim

    if total_dims > max_table_width:
        while total_dims > max_table_width and len(max_dims) > 2:
            total_dims -= remove_last_column()

        # shrink the second column instead of removing it: the first one alone is usually
        # labels without their values. The text is cut when it is drawn
        excess = total_dims - max_table_width
        if excess > 0 and len(max_dims) == 2:
            min_width = 10 + column_separator
            if data_table_legend is not None:
                min_width = max(min_width, len(data_table_legend[1]) + column_separator)
            if max_dims[1] - excess >= min_width:
                max_dims[1] -= excess
                total_dims -= excess
            else:
                total_dims -= remove_last_column()
    else:
        ## WIP: if there are enough space, it enlarge fixed size columns
        count_fix_size_col = 0
        for n in column_widths:
            if n:
                count_fix_size_col += 1
        if count_fix_size_col > 0:
            remainder = max_table_width - total_dims - column_separator * 2
            remainder_per_item = remainder // count_fix_size_col

        total_dims = 0
        for n, i in enumerate(max_dims):
            if column_widths[n]:
                # grow up to its longest value, never below what it has: its width or its
                # legend, with the separator (max_dims_origin is only the values, so a column
                # of short values under a long legend was cut, and lost its separator)
                grown = min(max_dims[n] + max(remainder_per_item, 0), max_dims_origin[n] + 2)
                max_dims[n] = max(max_dims[n], grown)
            total_dims += max_dims[n]


    ### calculate the remainder space to re-distribuite later
    ### first column is fixed
    if n_columns > 1:
        x_remainder = (x_tab_size - total_dims) // (n_columns - 1)

    ### calculate each col dimension and starting position
    x_col_dim.append(max_dims[0])
    for i in range(1, len(max_dims)):
        x_col_dim.append(i + x_remainder)

    x_col_start.append(x_col_start[-1] + max_dims[0])
    for i in range(1, len(max_dims) - 1):
        x_col_start.append(x_col_start[-1] + max_dims[i] + x_remainder)

    return x_col_dim, x_col_start, max_dims
    #return x_col_dim, x_col_start, max_str_length


def test_a_cut_cell_fits_its_columns_with_emoji():
    # 🌱 takes 2 columns; ⏲️ is drawn without its selector, in 1: the frame after the cell stays in place
    from src.ELEMENTStiller import cut_cell_text, text_width
    for text in ["🌱 Updated peak to height 9677401, weight 57110677424, hh e901dd0ca9a249e177e4e902",
                 "⏲️  Finished signage point 7/64: CC: 71b5b308052f0d5672626c5d0348c97c7b7d9",
                 "short 🌱", "ascii " * 20]:
        for room in (3, 8, 20, 41):
            cell = cut_cell_text(text, room)
            assert text_width(cell) <= room and '️' not in cell
    assert cut_cell_text("short 🌱", 8) == "short 🌱"


def test_home_goes_to_the_last_row_of_a_log():
    from types import SimpleNamespace
    from src.ELEMENTStiller import table_move
    scope = SimpleNamespace(cursor=5, data={}, update_no_sub=lambda total, circular: None)
    keys = SimpleNamespace(pageUp=False, pageDown=False, home=True)
    rows = [['x']] * 10
    table_move(scope, keys, rows, 10, 0, 3, False, home_last=True)
    assert scope.cursor == 9
    table_move(scope, keys, rows, 10, 0, 3, False)
    assert scope.cursor == 0


def test_a_state_value_of_any_length_does_not_slow_the_row(monkeypatch):
    """state_row: the widths do not depend on how long a value is past the window, nor the time
    (the 1,187 addresses of a DataLayer mirror's `hinted to` took 70 ms a frame)"""
    import time
    from types import SimpleNamespace
    import src.SCREENStiller as SCREENS
    import src.UIgraph as UIgraph
    looks = []
    monkeypatch.setattr(SCREENS.ELEMENTS, 'create_table', lambda *args: looks.append(args[5].widths))
    size = UIgraph.Point(160, 45)
    start = time.perf_counter()
    for length in (1_000, 5_000_000):
        SCREENS.state_row(None, None, None, SimpleNamespace(), 'state',
                          [['balance', '1 XCH'], ['puzzle hash', 'a' * 66], ['hinted to', 'b' * length]],
                          UIgraph.Point(1, 1), size)
    assert looks[0] == looks[1] and time.perf_counter() - start < 1  # it took seconds


def test_table_sort_default_desc_and_order():
    from src.ELEMENTStiller import table_sort_default_desc, table_sort_order
    keys = [
        ('beta', 10, None, 'b'),
        ('Alpha', None, None, 2),
        ('alpha', 2, None, 'A'),
        ('gamma', 10, None, None),
    ]
    assert not table_sort_default_desc(keys, 0)
    assert table_sort_default_desc(keys, 1)
    assert not table_sort_default_desc(keys, 2)
    # strings: case-insensitive, stable on ties
    assert table_sort_order(keys, 0, False) == [1, 2, 0, 3]
    assert table_sort_order(keys, 0, True) == [3, 0, 1, 2]
    # numbers: None always last in both directions, ties keep original order
    assert table_sort_order(keys, 1, True) == [0, 3, 2, 1]
    assert table_sort_order(keys, 1, False) == [2, 0, 3, 1]
    # mixed types fall back to string comparison, None still last
    assert table_sort_order(keys, 3, False) == [1, 2, 0, 3]


def test_table_sort_step_cycles_skips_empty_and_reverses():
    from src.ELEMENTStiller import table_sort_step
    keys = [
        ('b', None, 5),
        ('a', None, 20),
    ]
    scope = FakeScope(cursor=1)
    scope.data['idx_first_element'] = 1

    def press(*chars):
        kb = KeyboardState()
        kb.keys = list(chars)
        return kb

    # s selects first usable column (text -> ascending) and resets cursor
    assert table_sort_step(scope, press('s'), keys, 3) == (0, False, True)
    assert scope.cursor == 0 and scope.data['idx_first_element'] == 0
    # S reverses current column
    assert table_sort_step(scope, press('S'), keys, 3) == (0, True, True)
    # s skips all-None column 1 and lands on numeric column 2 (default descending)
    assert table_sort_step(scope, press('s'), keys, 3) == (2, True, True)
    # s wraps back to column 0
    assert table_sort_step(scope, press('s'), keys, 3) == (0, False, True)


def test_table_columns_max_widths_caps_without_expanding():
    from src.ELEMENTStiller import TABLE_COLUMN_SEPARATOR
    texts = [['p' * 200, '10', '20%']]
    legend = ['pattern', 'bundles', 'share']
    # widths=None: hard-capped at max_widths[0] even on a wide table
    cols = table_columns(texts, legend, None, 240, 0, max_widths=[40, None, None])
    assert cols.widths[0] == 40 + TABLE_COLUMN_SEPARATOR * 2
    # widths=[24, None, None]: leftover space does not grow column 0 past max_widths[0]
    cols_fixed = table_columns(texts, legend, [24, None, None], 240, 0, max_widths=[40, None, None])
    assert cols_fixed.widths[0] <= 40 + TABLE_COLUMN_SEPARATOR * 2
    # short text is not padded up to max_widths[0]
    short_cols = table_columns([['short', '10', '20%']], legend, None, 240, 0, max_widths=[40, None, None])
    assert short_cols.widths[0] == len('pattern') + TABLE_COLUMN_SEPARATOR * 2


def test_color_legend_helpers_align_to_table_rect(monkeypatch):
    import curses
    from types import SimpleNamespace
    import src.ELEMENTStiller as ELEMENTS
    import src.UIgraph as UIgraph

    class FakeWin:
        def __init__(self, beg_y=0, beg_x=0, h=40, w=120):
            self._beg = (beg_y, beg_x)
            self._max = (h, w)
            self.calls = []

        def getbegyx(self):
            return self._beg

        def getmaxyx(self):
            return self._max

        def addstr(self, y, x, text, attr=0):
            self.calls.append((y, x, text))

    monkeypatch.setattr(curses, 'pair_content', lambda _pair: (7, 0))
    monkeypatch.setattr(curses, 'color_pair', lambda pair: pair)
    monkeypatch.setattr(UIgraph, 'addCustomColorTuple', lambda _tup, _colors: 99)

    items = [(11, 'creation'), (12, 'announcements')]
    expected_w = 2 + (len('creation') + 2) + (len('announcements') + 2) + ELEMENTS.HEATMAP_LEGEND_SPACE
    assert ELEMENTS.color_legend_width(items) == expected_w
    assert ELEMENTS.color_legend_width([]) == 0

    # table inside a derwin offset by (5, 10) inside a parent window starting at (2, 4)
    parent = FakeWin(beg_y=2, beg_x=4, h=40, w=120)
    scope = FakeScope()
    scope.data['table_rect'] = (14, 12, 80, 20)  # absolute coords: left=10, top=10 in parent
    assert ELEMENTS.table_rect_in(parent, scope) == (10, 10, 80, 20)

    screen_state = SimpleNamespace(colorPairs={'title': 1, 'tab_soft': 2}, cursesColors={})
    assert ELEMENTS.create_table_color_legend(parent, screen_state, scope, items) is True
    assert parent.calls
    y, x, pad = parent.calls[0]
    assert y == 9  # top - 1
    assert x + len(pad) == 90  # left + width

    # skipped when x would fall before x_min
    parent.calls.clear()
    assert ELEMENTS.create_table_color_legend(parent, screen_state, scope, items, x_min=90 - expected_w + 1) is False
    assert parent.calls == []


def test_table_look_positional_formatters_preserved():
    from src.ELEMENTStiller import TableLook

    look = TableLook(['a', 'b'], [10, None], [str, str])
    assert look.formatters == [str, str]
    assert look.max_widths is None
