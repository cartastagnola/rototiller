from __future__ import annotations
import sys
import os
import traceback
import curses
import sqlite3
import threading
import time
import multiprocessing
import math
import calendar
import unicodedata
from math import floor

import src.UIgraph as UIgraph
import src.TEXTtiller as TEXT
import src.KEYBOARDtiller as KEYBOARD
import src.HEATMAPtiller as HEAT
import src.COLORStiller as COLORS
import src.CONFtiller as CONF

from dataclasses import dataclass
from typing import List, Tuple, Dict, Union, Callable
from datetime import datetime, timedelta

from src.CONFtiller import (
    debug_logger, logging, ScopeMode, SQL_TIMEOUT, BLOCK_MAX_COST)

from src.TYPEStiller import Scope, ScopeActions, ScreenState, KeyboardState
from src.UTILStiller import time_ago, human_mojo, human_int, Timer, truncate
import src.PLATFORMtiller as PLAT
import src.WDBtiller as WDB
import src.DEXtiller as DEX
import src.UTILStiller as UTILS
import src.DEBUGtiller as DEBUGtiller
#### global for debugging
DEBUG_OBJ = DEBUGtiller.DEBUG_OBJ


# unicode box u'\u25xx'
## light shade  u2591
## medium shade u2592
## dark shade   u2593
## / u2571
## \ u2572
## X u2573
## full block       u2588
## upper half block u2580
## lower half block u2584


def cast_table_items_to_string(table: List[List], formatters: List[Callable] = None):
    """Convert each item of a 2dim list to string"""

    if formatters is None:
        formatters = [None] * len(table[0])

    table_str = []
    for col in table:
        col_str = []
        for n, u in enumerate(col):
            if formatters[n] and u != '':
                u = formatters[n](u)
            else:
                if isinstance(u, float):
                    u = DEX.format_and_round_number(u, 5, 10)
            col_str.append(str(u))
        table_str.append(col_str)

    return table_str


def transpose_table(table: List[List]):
    return [[row[i] for row in table] for i in range(len(table[0]))]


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


def recalcultate_first_and_last_element(select, idx_first_element, rows_number):
    """calculate if the current index is in the range of visible rows, if not it
    correct the range of visible rows """
    idx_last_element = idx_first_element + rows_number
    if select >= (idx_last_element):
        idx_last_element = select + 1
        idx_first_element = idx_last_element - rows_number
    elif idx_first_element > select:
        idx_first_element = select
        idx_last_element = (idx_first_element + rows_number)

    return idx_first_element, idx_last_element, select


def recalcultate_first_and_last_element_BAND(select, idx_last_item, items_count):
    """MOD version for block_band. (inclusive and using the last item) calculate if the current index is in the range of visible rows, if not it
    correct the range of visible rows """
    idx_first_item = idx_last_item - items_count + 1  # the last block is the first
    if select > idx_last_item:
        idx_last_item = select
        idx_first_item = idx_last_item - items_count + 1
    elif select < idx_first_item:
        idx_first_item = select
        idx_last_item = idx_first_item + items_count - 1

    return idx_first_item, idx_last_item, select


def create_text(stdscr, pos: UIgraph.Point, text: str, P_text_color, bold: bool = False,
                align: int = 0, inv_color: bool = False, underline: bool = False):
    """Create normal text."""

    stdscr.attron(curses.color_pair(P_text_color))
    if bold:
        stdscr.attron(curses.A_BOLD)
    if inv_color:
        stdscr.attron(curses.A_REVERSE)
    if underline:
        stdscr.attron(curses.A_UNDERLINE)
    stdscr.addstr(pos.y, pos.x, str(text))
    stdscr.attroff(curses.A_BOLD)
    stdscr.attroff(curses.A_REVERSE)
    stdscr.attroff(curses.A_UNDERLINE)


def get_win_dimension(stdscr):
    temp_vec = stdscr.getmaxyx()
    return UIgraph.Point(temp_vec[1], temp_vec[0])


def align_bounding_box(stdscr, bbox: UIgraph.Point, margin: UIgraph.Point,
                       align_h: int = 0, align_v: int = 0):
    """Give the position of the bounding box aligned according the options,
    align_h: right=0, center=1, left=2
    align_v: top=0, center=1, bottom=2
    the margin.x is used as distance from the margin, both in align right and left
    margin.y is used as distance from the top margin or lower margin"""

    win_dim = get_win_dimension(stdscr)
    assert win_dim.x > bbox.x and win_dim.y > bbox.y

    pos_x = None
    pos_y = None

    match align_h:
        case 0:
            pos_x = margin.x
        case 1:
            pos_x = int((win_dim.x - bbox.x) // 2)
        case 2:
            pos_x = win_dim.x - margin.x - bbox.x

    match align_v:
        case 0:
            pos_y = margin.y
        case 1:
            pos_y = int((win_dim.y - bbox.y) // 2)
        case 2:
            pos_y = win_dim.y - margin.y - bbox.y

    return UIgraph.Point(pos_x, pos_y)


def create_text_aligned(stdscr, margin: UIgraph.Point, text: str, P_text_color,
                        bold: bool = False, inv_color=False, align_h: int = 0,
                        align_v: int = 0):
    """Create normal text with align options,
    align_h: right=0, center=1, left=2
    align_v: top=0, center=1, bottom=2
    the margin.x is used as distance from the margin, both in align right and left
    margin.y is used as distance from the top margin or lower margin"""

    temp_vec = stdscr.getmaxyx()
    box_dim = UIgraph.Point(temp_vec[1], temp_vec[0])

    pos_x = None
    pos_y = None

    text_array = []
    if len(text) > box_dim.x:
        while len(text) > box_dim.x:
            text_array.append(text[:box_dim.x - 8])
            text = text[box_dim.x:]
        else:
            text_array.append(text)
    else:
        text_array.append(text)

    for e, sub_text in enumerate(text_array):
        text_len = len(sub_text)
        match align_h:
            case 0:
                pos_x = margin.x
            case 1:
                pos_x = int((box_dim.x - text_len) // 2)
            case 2:
                pos_x = box_dim.x - margin.x - text_len

        # TODO: add centering multiline text
        match align_v:
            case 0:
                pos_y = margin.y
            case 1:
                pos_y = int((box_dim.y - 1) // 2)
            case 2:
                pos_y = box_dim.y - margin.y - 1

        pos = UIgraph.Point(pos_x, pos_y)
        create_text(stdscr, pos + UIgraph.Point(0,e), sub_text, P_text_color, bold, inv_color=inv_color)


def create_blinking_text(scr, pos: UIgraph.Point, text: str, P_text_color, bold: bool = False):
    """Create blinking text by inverting the colors based on the timestamp."""
    blink = 0.6  # second
    now = datetime.now().timestamp()
    toggle = int(now / blink % 2)
    if toggle:
        scr.attron(curses.A_REVERSE)
    else:
        scr.attroff(curses.A_REVERSE)

    scr.attron(curses.color_pair(P_text_color))
    if bold:
        scr.attron(curses.A_BOLD)
    scr.addstr(pos.y, pos.x, str(text))

    # restore attribute
    scr.attroff(curses.A_BOLD)
    scr.attroff(curses.A_REVERSE)


def create_prompt(stdscr, screen_state: ScreenState, keyboard_state: KeyboardState, parent_scope: Scope, name: str,
                  pos: UIgraph.Point, pre_text: str, total_length: int, P_text_color, bold: bool = False,
                  inverse_color: bool = False, custom_scope_function=None, ui_error_inside_the_prompt=False, prepped_scope=None,
                  P_text_field=None, C_selected=None, search=False):
    """prompt text. search=True: the search prompt of its screen, / or ctrl-f moves the focus to
    it from anywhere in the screen (ui-rules, 4)"""
    # TODO limit text displayed...
    # TODO when esc, check the data, or esc and enter should be the same...

    nome_str = name
    name = f"{parent_scope.id}_{name}"

    # selection color
    text_color_pair = UIgraph.customColorsPairs_findByValue(
        screen_state.cursesColors,
        P_text_color)
    text_color_background = text_color_pair[1]
    gray = UIgraph.customColors_findByValue(screen_state.cursesColors, screen_state.colors['gray'])

    P_select = UIgraph.addCustomColorTuple(
        (gray, text_color_background),
        screen_state.cursesColors
    )

    RGB_selected = UIgraph.customColors_findByValue(screen_state.cursesColors, C_selected)
    if C_selected is not None:
        P_selected = UIgraph.addCustomColorTuple(
            (RGB_selected, text_color_background),
            screen_state.cursesColors
        )
    else:
        P_selected = screen_state.colorPairs["tab_dark"]
    P_error = screen_state.colorPairs["error"]
    P_error_white = screen_state.colorPairs["error_white"]
    if P_text_field is None:
        P_text_field = screen_state.colorPairs["text_field"]

    if name not in screen_state.scopes and prepped_scope is None:
        scope = Scope(name, parent_scope.screen, screen_state)
        scope.parent_scope = parent_scope
        scope.main_scope = parent_scope
        scope.exec = ScopeActions.activate_scope
        parent_scope.sub_scopes[name] = scope
        scope.visible = True

        if custom_scope_function is None:
            scope.exec_own = ScopeActions.exit_scope
        else:
            scope.exec_own = custom_scope_function

        scope.data["prompt"] = ""
        scope.data["cursor"] = 0
        scope.data["valid_data"] = True
        scope.data["invalid_data_message"] = 'INV'
        scope.data["short_invalid_data_message"] = 'Invalid'

    scope: Scope = screen_state.scopes[name]
    if scope.parent_scope is not None:
        scope.set_visible()  # also back in the parent's sub scopes after a frame hidden
    else:
        scope.visible = True
    scope.base_point = pos
    if search and scope is not screen_state.activeScope and screen_state.activeScope.is_inside(parent_scope):
        if keyboard_state.search:
            parent_scope.select_sub_scope(scope)
            screen_state.activeScope = scope
        else:
            # named after the prompt's label: filter=/, search=/
            screen_state.footer_text += f"| {pre_text.strip().rstrip(':') or 'search'}=/ "
    scope_exec_args = [screen_state]
    prompt = scope.data["prompt"]
    invalid_data_message = scope.data['invalid_data_message']

    # check cursor position
    if scope.data['cursor'] < 0:
        scope.data['cursor'] = 0
    elif scope.data['cursor'] > len(scope.data['prompt']):
        scope.data['cursor'] = len(scope.data['prompt'])

    scope_state = False
    if scope is screen_state.activeScope:
        scope.mode = ScopeMode.INSERT
        screen_state.scope_exec_args = scope_exec_args
        scope_state = True
        if search and pre_text.strip().rstrip(':') == 'filter':
            screen_state.footer_text += FILTER_HELP  # how to write a filter (rule 4)
        P_select = P_selected
        scope.data["valid_data"] = True
    scope.data["P_frame"] = P_select  # the selection line: create_prompt_dropdown draws it around its menu

    # text area
    # field = u'\u2591' * total_length  # old filler
    field = ' ' * total_length
    if scope.selected():
        if scope is screen_state.activeScope:
            screen_state.footer_text += "| paste=ctrl-v "  # only while typing in it
        stdscr.attron(curses.A_REVERSE)
        stdscr.addstr(pos.y, pos.x, field, curses.color_pair(P_text_field))
        stdscr.attroff(curses.A_REVERSE)
        stdscr.addstr(pos.y + 1, pos.x, u'\u2580' * total_length,
                      curses.color_pair(P_select))
        stdscr.addstr(pos.y + 1, pos.x + total_length, u'\u2598',
                      curses.color_pair(P_select))
        for i in range(1):
            stdscr.addstr(pos.y + i, pos.x + total_length, u'\u258c',
                          curses.color_pair(P_select))
        # special keyboard 
        if keyboard_state.delete:
            scope.data['prompt'] = ''
            scope.data['cursor'] = 0

    else:
        stdscr.addstr(pos.y, pos.x, field, curses.color_pair(P_text_field))

    # pre text
    if bold:
        stdscr.attron(curses.A_BOLD)
    if inverse_color:
        stdscr.attron(curses.A_REVERSE)
    stdscr.addstr(pos.y, pos.x, pre_text, curses.color_pair(P_text_color) | curses.A_BOLD)

    # truncate prompt if needed
    field_length = len(field) - len(pre_text) - 1
    prompt_idx = scope.data['cursor']
    local_prompt_idx = prompt_idx
    formatted_prompt = prompt

    if prompt_idx > field_length:
        local_prompt_idx = field_length
        delta_cursor = len(prompt) - prompt_idx
        formatted_prompt = prompt[len(prompt) - field_length - delta_cursor:len(prompt) - delta_cursor]
    else:
        if len(prompt) >= field_length:
            formatted_prompt = prompt[:field_length]

    stdscr.addstr(pos.y, pos.x + len(pre_text), formatted_prompt, curses.color_pair(P_text_field) | curses.A_BOLD)
    stdscr.attroff(curses.A_REVERSE)

    if scope_state:
        if len(prompt) <= prompt_idx:  # check if we are on the peak o the string
            stdscr.addstr(pos.y, pos.x + len(pre_text) + local_prompt_idx, u'\u2588', curses.color_pair(P_text_field))
            cursor_pos = pos + UIgraph.Point(len(pre_text) + local_prompt_idx, 0)
            create_blinking_text(stdscr, cursor_pos, u'\u2588', P_text_field)
        else:
            cursor_pos = pos + UIgraph.Point(len(pre_text) + local_prompt_idx, 0)
            create_blinking_text(stdscr, cursor_pos, prompt[prompt_idx], P_text_field)

    if not scope.data['valid_data']:
        if pos.x + len(field) + len(invalid_data_message) < stdscr.getmaxyx()[1] and ui_error_inside_the_prompt:
            stdscr.addstr(pos.y, pos.x + len(field) + 1, invalid_data_message, curses.color_pair(P_error))
        else:
            mes = scope.data["short_invalid_data_message"]
            stdscr.addstr(pos.y, pos.x + len(field) - len(mes), mes, curses.color_pair(P_error_white))

    # if pasted
    paste_scope = screen_state.scopes['paste']
    if (keyboard_state.paste and scope_state) or (keyboard_state.paste and scope.selected()) or screen_state.activeScope == paste_scope:
        # create a new over scope where you can select the bit of info you want
        def paste_action():
            create_paste_banner(stdscr, screen_state, scope, False)
        screen_state.pending_action.append([1, paste_action])

    return scope


def prompt_dropdown_keyboard_exec(screen_state: ScreenState, keyboard_state: KeyboardState, active_scope: Scope):
    """Move the dropdown selection while keeping focus in the prompt"""
    options = active_scope.data.get("dropdown_options", [])
    if keyboard_state.moveDown:
        if options:
            active_scope.cursor = min(active_scope.cursor + 1, len(options) - 1)
        return
    if keyboard_state.moveUp:
        if options:
            active_scope.cursor = max(active_scope.cursor - 1, 0)
        return
    KEYBOARD.default_execution(screen_state, keyboard_state, active_scope)


# the text of a filter prompt (docs/ui-rules.md rule 4): words separated by spaces must all be
# there (and), | splits the query in groups and one group is enough (or), -word must not be
# there (not), "some words" is one exact text, spaces included. Case-insensitive
FILTER_HELP = '| and=space or=| not=-word exact="words" '


def parse_filter(query: str) -> list:
    """The groups of a filter text (FILTER_HELP): a list of groups, each a list of (negated, text),
    casefolded. An unclosed quote runs to the end; a lone - is ignored; empty groups are dropped"""
    groups, group = [], []
    i, n = 0, len(query)
    while i < n:
        ch = query[i]
        if ch.isspace():
            i += 1
            continue
        if ch == '|':
            if group:
                groups.append(group)
            group = []
            i += 1
            continue
        negated = ch == '-'
        if negated:
            i += 1
        if i < n and query[i] == '"':
            end = query.find('"', i + 1)
            end = n if end == -1 else end
            text = query[i + 1:end]
            i = end + 1
        else:
            start = i
            while i < n and not query[i].isspace() and query[i] not in '|"':
                i += 1
            text = query[start:i]
        if text:
            group.append((negated, text.casefold()))
    if group:
        groups.append(group)
    return groups


def filter_match(groups: list, texts) -> bool:
    """Whether the texts (a string or a list of strings) match the parsed filter (parse_filter): a
    word is found when it is in one of the texts. No groups: everything matches"""
    if not groups:
        return True
    if isinstance(texts, str):
        texts = [texts]
    texts = [t.casefold() for t in texts]
    for group in groups:
        if all(any(text in t for t in texts) != negated for negated, text in group):
            return True
    return False


def filter_prompt_dropdown_options(options: list, query: str) -> list:
    """Keep the options whose searchable text (option[0]) matches the filter text (FILTER_HELP)"""
    groups = parse_filter(query)
    return [option for option in options if filter_match(groups, option[0])]


DROPDOWN_COLUMN_GAP = 3
DROPDOWN_COLUMN_MIN = 12  # a column is made narrower down to this, before the last columns are dropped


def text_width(text: str) -> int:
    """Columns the text takes on the terminal, as ncurses and tmux count them: wide characters
    (CJK, most emoji) take 2, the combining marks, the zero width joiner and the emoji selectors 0
    (so ❤️ and ⚠️ take 1, the width of their first character)"""
    width = 0
    for ch in text:
        if ch in '\u200d\ufe0e\ufe0f' or unicodedata.combining(ch):
            continue
        width += 2 if unicodedata.east_asian_width(ch) in ('W', 'F') else 1
    return width


def cut_text(text: str, width: int) -> str:
    """The text in at most width columns (text_width), with … at the end when it is cut"""
    if text_width(text) <= width:
        return text
    out = ''
    for ch in text:
        if text_width(out + ch) > width - 1:
            break
        out += ch
    return out.rstrip() + '…'


def pad_text(text: str, width: int) -> str:
    """The text cut or filled with spaces to width columns. Without the emoji selectors: ncurses
    counts ⚠️ as 1 column, tmux draws it in 2, so the columns after it would move; without the
    selector both draw ⚠ in 1"""
    text = cut_text(text.replace('\ufe0f', '').replace('\ufe0e', ''), width)
    return text + ' ' * (width - text_width(text))


DROPDOWN_WIDTHS = {}  # (id of the options, max_width, column_max) -> (the options, dropdown_widths)


def dropdown_widths(options: list, max_width: int, column_max: list = None) -> list:
    """The column widths of a dropdown, from all the options, so the columns stay in place while
    the search narrows the list; a column is at most column_max[i] wide (None: no limit), its
    longer cells cut with …; when they do not fit max_width the widest column with a limit gets
    narrower, then the last columns are dropped. Kept for the same options (thousands of rows,
    measured every frame otherwise)"""
    key = (id(options), max_width, tuple(column_max or ()))
    kept = DROPDOWN_WIDTHS.get(key)
    if kept is not None and kept[0] is options and kept[2] == len(options):
        return kept[1]
    if len(DROPDOWN_WIDTHS) > 32:
        DROPDOWN_WIDTHS.clear()
    rows = [[str(cell) for cell in option[1]] for option in options]
    if not rows:
        return []
    count = max(len(row) for row in rows)
    widths = [max((text_width(row[i]) for row in rows if i < len(row)), default=0) for i in range(count)]
    for i, limit in enumerate(column_max or []):
        if limit is not None and i < count:
            widths[i] = min(widths[i], limit)
    # too wide: the widest column with a limit (a text, not a number) gets narrower, to
    # DROPDOWN_COLUMN_MIN; then the last columns go
    limited = [i for i, limit in enumerate(column_max or [None] * count) if limit is not None] or list(range(count))
    while len(widths) > 1:
        excess = sum(widths) + DROPDOWN_COLUMN_GAP * (len(widths) - 1) - max_width
        if excess <= 0:
            break
        widest = max((i for i in limited if i < len(widths)), key=lambda i: widths[i], default=0)
        if widths[widest] > DROPDOWN_COLUMN_MIN:
            widths[widest] = max(widths[widest] - excess, DROPDOWN_COLUMN_MIN)
        else:
            widths.pop()
    # a column dropped can leave room: the narrowed columns get it back, the first one first
    full = widths[:]
    full[:] = [max((text_width(row[i]) for row in rows if i < len(row)), default=0) for i in range(len(widths))]
    for i, limit in enumerate(column_max or []):
        if limit is not None and i < len(full):
            full[i] = min(full[i], limit)
    for i in limited:
        if i >= len(widths):
            continue
        room = max_width - (sum(widths) + DROPDOWN_COLUMN_GAP * (len(widths) - 1))
        if room <= 0:
            break
        widths[i] = min(full[i], widths[i] + room)
    DROPDOWN_WIDTHS[key] = (options, widths, len(options))
    return widths


def dropdown_line_width(widths: list) -> int:
    """Columns of a dropdown line with these column widths"""
    shown = [w for w in widths if w]
    return sum(shown) + DROPDOWN_COLUMN_GAP * max(len(shown) - 1, 0)


def dropdown_labels(options: list, matches: list, max_width: int, column_max: list = None) -> list:
    """The lines of a dropdown: the cells of each match in the columns of dropdown_widths"""
    widths = dropdown_widths(options, max_width, column_max)
    if not widths:
        return []
    count = max(len(option[1]) for option in options)
    labels = []
    gap = ' ' * DROPDOWN_COLUMN_GAP
    for option in matches:
        cells = [str(cell) for cell in option[1]] + [''] * count
        line = gap.join(pad_text(cells[i], w) for i, w in enumerate(widths) if w).rstrip()
        labels.append(cut_text(line, max_width))
    return labels


def create_prompt_dropdown(stdscr, screenState: ScreenState, keyboardState: KeyboardState,
                           parent_scope: Scope, name: str, options: list, position: UIgraph.Point,
                           prompt_length: int, dropdown_height: int, P_text_color,
                           scope_activation_func, pre_text: str = "search: ",
                           empty_label: str = "no matching item", column_max: list = None):
    """A search prompt with its dropdown menu attached under the input. Each option is
    (searchable_text, row, key); all whitespace-separated search terms must occur in its
    searchable text, without regard to case. The prompt and menu share one scope: type to filter,
    ↑↓ to move through the menu, enter to choose, esc to leave.
    The menu opens when the search has text, right under the text field box (after pre_text),
    its first column under the typed text; then the text field gets as long as the menu
    (prompt_length at least, also without a search), and the selection line of the prompt goes
    around both (ui-rules, 9). The rows alternate the two backgrounds of a table (create_tab)."""
    win_h, win_w = stdscr.getmaxyx()
    menu_x = position.x + len(pre_text)  # where the box of the text field starts
    label_room = win_w - menu_x - 2  # a space after the line, the right line
    widths = dropdown_widths(options, label_room, column_max)
    menu_width = dropdown_line_width(widths) + 1
    # the keys of this frame are already in the scope: open when the search has text and the
    # prompt was selected (its selection of this frame comes with create_prompt)
    before = screenState.scopes.get(f"{parent_scope.id}_{name}_search")
    if (before is not None and before.data.get("prompt", "").strip()
            and (before.selected() or before is screenState.activeScope)):
        prompt_length = max(prompt_length, len(pre_text) + menu_width)
    prompt_length = min(prompt_length, max(win_w - position.x - 1, 1))
    prompt_scope = create_prompt(
        stdscr, screenState, keyboardState, parent_scope, f"{name}_search", position,
        pre_text, prompt_length, P_text_color, True, False, search=True)
    prompt_scope.data["prompt_dropdown"] = True
    prompt_scope.keyboard_exec = prompt_dropdown_keyboard_exec
    query = prompt_scope.data.get("prompt", "")
    matches = filter_prompt_dropdown_options(options, query)
    option_key = (query, tuple(option[2] for option in matches))
    if prompt_scope.data.get("dropdown_key") != option_key:
        prompt_scope.data["dropdown_key"] = option_key
        prompt_scope.cursor = 0
    prompt_scope.data["dropdown_options"] = matches
    prompt_scope.data["dropdown_select"] = scope_activation_func

    def select_option(scope, screen_state, *args):
        found = scope.data.get("dropdown_options", [])
        if not found or not scope.data.get("prompt", "").strip():  # no menu without a search
            return scope
        idx = min(max(scope.cursor, 0), len(found) - 1)
        return scope.data["dropdown_select"](scope, screen_state, found[idx][2])

    prompt_scope.exec_own = select_option
    prompt_scope.update_no_sub(len(matches), False)

    # Like create_button_menu, draw the choices over the screen. Unlike a table, the dropdown is
    # another part of this prompt scope. Only once the search has text.
    if not (prompt_scope.selected() or prompt_scope is screenState.activeScope) or not query.strip():
        return prompt_scope, matches

    menu_y = position.y + 1  # right under the text field, in place of its selection line
    menu_width = position.x + prompt_length - menu_x  # to the field's right end
    room = min(dropdown_height, max(win_h - menu_y - 2, 0))  # a row left for the selection line
    if room < 1 or menu_x >= win_w - 2:
        return prompt_scope, matches
    if prompt_scope is screenState.activeScope:
        screenState.footer_text += "| choose=enter move=↑↓ "

    labels = dropdown_labels(options, matches, label_room, column_max)
    selectable = bool(labels)
    if not labels:
        labels = [empty_label]

    # to the right end of the text field, which is as long as the menu
    item_width = menu_width - 1
    if item_width < 1:
        return prompt_scope, matches
    item_text_width = menu_width

    # Reserve an indicator row when the list has more choices above or below the visible part.
    count = len(labels)
    cursor = prompt_scope.cursor if selectable else 0
    visible = min(count, room)
    first = 0
    above = below = False
    for _ in range(3):
        visible = min(count, max(1, room - int(above) - int(below)))
        first = min(max(cursor - visible // 2, 0), count - visible)
        new_above, new_below = first > 0, first + visible < count
        if (new_above, new_below) == (above, below):
            break
        above, below = new_above, new_below

    # the colors of a table: the rows alternate tab_soft and tab_dark, the selected one tab_select
    P_rows = [screenState.colorPairs["tab_soft"], screenState.colorPairs["tab_dark"]]
    P_selected = screenState.colorPairs["tab_select"]

    y = menu_y
    if above:
        stdscr.addstr(y, menu_x, pad_text(f"▲ {first} more", item_text_width),
                      curses.color_pair(P_rows[(y - menu_y) % 2]) | curses.A_BOLD)
        y += 1
    for idx in range(first, first + visible):
        text = f"{pad_text(labels[idx], item_width)} "
        pair = P_selected if selectable and idx == cursor else P_rows[(y - menu_y) % 2]
        stdscr.addstr(y, menu_x, text,
                      curses.color_pair(pair) | curses.A_BOLD)
        y += 1
    if below:
        stdscr.addstr(y, menu_x, pad_text(f"▼ {count - first - visible} more", item_text_width),
                      curses.color_pair(P_rows[(y - menu_y) % 2]) | curses.A_BOLD)
        y += 1

    # the selection line around the text field and the menu (as long as each other): the field's
    # right line goes on down the menu, then under it and under the label
    P_frame = curses.color_pair(prompt_scope.data.get("P_frame", P_text_color))
    right = menu_x + item_text_width  # the column of the right line
    for row in range(menu_y, y):
        stdscr.addstr(row, right, '▌', P_frame)
    # under the label: the lighter background of a table on every row (not alternating), the
    # line under it goes down with the menu
    for row in range(menu_y, y):
        stdscr.addstr(row, position.x, ' ' * (menu_x - position.x),
                      curses.color_pair(screenState.colorPairs["tab_soft"]))
    stdscr.addstr(y, position.x, '▀' * (menu_x - position.x + item_text_width) + '▘', P_frame)

    return prompt_scope, matches


def create_text_figlet(scr, pos: UIgraph.Point, figlet_font, text: str, P_text_color):
    """Create figlet text."""

    scr.attron(curses.color_pair(P_text_color))
    s = TEXT.renderFont(text, figlet_font)
    for n, line in enumerate(s):
        scr.addstr(pos.y + n, pos.x, line)


def create_text_double_space(scr, screenState: ScreenState, pos: UIgraph.Point, text: str,
                             P_text_color, C_background_color, edge_type: int,
                             bold: bool = False, inv_color: bool = False):
    """What?
    edge_type: 0 first row, 1 middle row, 2 end row, 3 single row"""
    ### TODO: P_background_color, could be a single color, C_backgroung.
    ### the example is in the screen_wallet

    col = pos.x
    row = pos.y
    text = f" {text} "  # add the frame
    text_len = len(text)

    text_color_pair = UIgraph.customColorsPairs_findByValue(
        screenState.cursesColors,
        P_text_color)
    default_background = UIgraph.customColors_findByValue(
        screenState.cursesColors,
        C_background_color)

    if inv_color:
        text_color_background = text_color_pair[0]
        new_pair = (default_background, text_color_background)
    else:
        text_color_background = text_color_pair[1]
        new_pair = (text_color_background, default_background)

    P_frame = UIgraph.addCustomColorTuple(
        new_pair,
        screenState.cursesColors
    )


    scr.attron(curses.color_pair(P_frame))
    if bold:
        scr.attron(curses.A_BOLD)
    if inv_color:
        scr.attron(curses.A_REVERSE)


    if edge_type == 3:
        scr.addstr(row, col, u'\u2584' * (text_len))
        scr.addstr(row + 2, col, u'\u2580' * (text_len))
    if edge_type == 0:
        scr.addstr(row, col, u'\u2584' * (text_len))
        scr.addstr(row + 2, col, u'\u2588' * (text_len))
    if edge_type == 2:
        #curses.A_REVERSE
        scr.addstr(row, col, u'\u2580' * (text_len))
        scr.addstr(row + 2, col, u'\u2584' * (text_len))
    if edge_type == 1:
        #scr.attroff(curses.A_BOLD)
        #scr.attron(curses.color_pair(P_text_color) | curses.A_BOLD)
        scr.addstr(row, col, u'\u2588' * (text_len))
        #scr.attron(curses.color_pair(P_background_color) | curses.A_BOLD)
        scr.addstr(row + 2, col, u'\u2580' * (text_len))
    row += 1
    scr.attron(curses.color_pair(P_text_color))
    scr.addstr(row, col, ' ' * (text_len))
    scr.addstr(row, col, str(text))

    # disable bold
    scr.attroff(curses.A_REVERSE)
    scr.attroff(curses.A_BOLD)


# double space is not clear
def text_double_space(scr, pos: UIgraph.Point, text: str,
                      P_text_color, P_background_color,
                      edge_type: int, row_height: int):
    """ Create test with some space around...
    edge_type: 1 firt row, 2 middle row, 3 end row, 0 single row
    row_height"""

    col = pos.x
    row = pos.y
    row_end = row + row_height
    text_len = len(text)
    scr.attron(P_background_color | curses.A_BOLD)
    if row_height % 2 == 0:
        scr.addstr(row, col, u'\u2584' * (text_len))
        row += 1
        c = 0
        while row < row_end:
            scr.addstr(row, col, u'\u2588' * (text_len))
            row += 1
        try:
            scr.addstr(row, col, u'\u2580' * (text_len))
        except:
            # curses bug
            print("its a bug")
            pass
        row = pos.y + row_height // 2

    else:
        c = 0
        while row <= row_end:
            scr.addstr(row, col, u'\u2588' * (text_len))
            row += 1
            c += 1
        row = pos.y + row_height // 2

    '''
    if edge_type == 0:
        scr.addstr(row, col, u'\u2584' * (text_len))
        scr.addstr(row + 2, col, u'\u2580' * (text_len))
    if edge_type == 1:
        scr.addstr(row, col, u'\u2584' * (text_len))
        scr.addstr(row + 2, col, u'\u2588' * (text_len))
    if edge_type == 2:
        scr.addstr(row, col, u'\u2588' * (text_len))
        scr.addstr(row + 2, col, u'\u2580' * (text_len))
    if edge_type == 3:
        scr.addstr(row, col, u'\u2580' * (text_len))
        scr.addstr(row + 2, col, u'\u2584' * (text_len))
    '''

    scr.attron(P_text_color)
    scr.addstr(row, col, str(text))

    # disable bold
    scr.attroff(curses.A_BOLD)


### TODO: not sure if it is worth
### TODO: make: selection, total_item_count, as parameter for the create_tab functions
#def create_tab_from_chunk_loader(stdscr,
#                                 screen_state: ScreenState,
#                                 keyboard_state,
#                                 parent_scope: Scope,
#                                 tab_name: str,
#                                 chunk_loader: WDB.DataChunkLoader,
#                                 chunk_data_parser: Callable = None,
#                                 scope_activation_func,
#                                 active=False,  # to implement
#                                 multiple_selection=False,
#                                 data_table_legend=None):
#    """Wrap create_tab to accept chunk_loader"""
#
#    # get the scope.cursor and load the chunks...
#    chunk_size = chunk_loader.chunk_size
#    data_table, first_idx = chunk_loader.get_items_hot_chunks()
#    lapper.clocking("get hot chunk")
#    # remove None elements
#    ## TODO: is it necessary?
#    data_table = [row for row in dataTable if row is not None]
#
#    total_item_count = chunk_loader.total_row_count
#    row_count = len(data_table)
#    circular_selection = False
#
#    if chunk_data_parser is not None:
#        data_table, data_table_keys = chunk_data_parser(data_table)
#
#    # it needs to be after the scope update
#    selected_idx = scope.cursor
#    if chunk_loader:
#        chunk_loader.update_offset(selected_idx)
#
#    # needed for lateral bar
#    original_idx_first_element = idx_first_element
#    if chunk_loader:
#        idx_first_element -= first_idx
#        idx_last_element -= first_idx
#        select -= first_idx
#
#
#    tab = create_tab(
#        stdscr,  # stdscr,
#        screen_state,  # screenState: ScreenState,
#        parent_scope,  # parent_scope: Scope,
#        tab_name,  # tab_name: str,
#        data_table,  # dataTable,
#        data_table_keys,  # data_table_keys: List[str],
#        data_table_color,  # data_table_color,
#        transpose,  # transpose: bool,
#        position,  # position: UIgraph.Point,
#        size,  # size: UIgraph.Point,
#        keyboard_state,  # keyboardState,
#        scope_activation_func,  # scope_activation_func,
#        False,  # active=False,  # to implement
#        False,  # multipleSelection=False,
#        data_table_legend,  # data_table_legend=None,
#        None,  # chunk_loader: WDB.DataChunkLoader=None,
#        None)  # chunk_data_parser=None)
#

# the filler under the last row of a table
TAB_END_CHAR = '\u2571'  # ╱


def create_tab_titles(scr, screenState: ScreenState, scope: Scope, pos: UIgraph.Point, titles: list,
                      selected: int, max_width: int, P_selected=None, P_other=None) -> int:
    """The titles of a tab selector (docs/ui-rules.md rule 2), drawn after the table they sit on:
    the ▀ under the selected title is the table's top border. When they do not fit max_width,
    the titles scroll so the selected one is always visible, and an arrow at the start (◀) or at
    the end (▶) shows on which side there are more. The first visible title is kept in
    scope.data, so the titles move only when the selection leaves the view.
    Returns the x after the last thing drawn (for a status next to the tabs)."""
    P_selected = P_selected if P_selected is not None else screenState.colorPairs["xch"]
    P_other = P_other if P_other is not None else screenState.colorPairs["title"]
    P_tab_soft = screenState.colorPairs["tab_soft"]
    P_arrow = screenState.colorPairs["body"]
    C_background = screenState.colors["background"]

    n = len(titles)
    selected = selected % n
    widths = [len(t) + 2 for t in titles]  # create_text_double_space adds a space on each side
    key = 'tab_titles_first'

    if sum(widths) <= max_width:
        first, last, arrows = 0, n - 1, False
    else:
        arrows = True
        avail = max_width - 4  # an arrow and a space on each side
        first = min(scope.data.get(key, 0), n - 1)
        if selected < first:
            first = selected
        while first < selected and sum(widths[first:selected + 1]) > avail:
            first += 1
        last = first
        while last + 1 < n and sum(widths[first:last + 2]) <= avail:
            last += 1
        # at the end, show as many titles as fit
        while last == n - 1 and first > 0 and sum(widths[first - 1:last + 1]) <= avail:
            first -= 1
    scope.data[key] = first

    x = pos.x
    if arrows:
        create_text(scr, UIgraph.Point(x, pos.y + 1), '◀' if first > 0 else ' ', P_arrow, True)
        x += 2
    for i in range(first, last + 1):
        text = titles[i]
        P_used = P_selected if i == selected else P_other
        p = UIgraph.Point(x, pos.y)
        create_text_double_space(scr, screenState, p, text, P_used, C_background, 3, True)
        if i == selected:
            create_text(scr, p + UIgraph.Point(0, 2), '▀' * widths[i], P_tab_soft, True)
        else:
            create_text(scr, p + UIgraph.Point(0, 2), ' ' * widths[i], P_used, True)
        x += widths[i]
    if arrows:
        create_text(scr, UIgraph.Point(x + 1, pos.y + 1), '▶' if last < n - 1 else ' ', P_arrow, True)
        x += 2
    return x


def create_tab(scr,
               screenState: ScreenState,
               parent_scope: Scope,
               tab_name: str,
               dataTable,
               data_table_keys: List[str],
               data_table_color,
               transpose: bool,
               position: UIgraph.Point,
               size: UIgraph.Point,
               keyboardState,
               scope_activation_func,
               active=False,  # to implement
               multipleSelection=False,
               data_table_legend=None,
               column_widths=None,
               formatters=None,
               chunk_loader: WDB.DataChunkLoader = None,
               chunk_data_parser=None,
               prepped_scope=None,
               no_cache=False,
               background_like=None,
               P_frame=None,
               P_row_select=None):

    """Create a beautiful and shining tab
    dataTable: 2dim data list
    data_table_keys: key used when something is selected
    position: relative to the parent win
    size: if it fit in the parent win
    active: if we can select elements
    background_like: {row index: row index} a row drawn with the background of another row (the
    rows alternate two backgrounds), e.g. the empty lines around a row opened for an edit
    P_frame, P_row_select: the pairs of the selection frame and of the selected row while the
    table is active, in place of green (e.g. red while enter deletes the row)"""

    ### name
    tab_name = f"{parent_scope.id}_{tab_name}"

    ### init scope and add to parent
    if tab_name not in screenState.scopes and prepped_scope is None:
        scope = Scope(tab_name, parent_scope.screen, screenState)
        scope.parent_scope = parent_scope
        scope.main_scope = parent_scope
        scope.exec = ScopeActions.activate_scope
        parent_scope.sub_scopes[tab_name] = scope
        scope.visible = True

        scope.exec_own = scope_activation_func

    ### end init scope stuff ####

    scope: Scope = screenState.scopes[tab_name]
    scope.set_visible()
    scope.base_point = position

    ## TODO: check if the list is change, if yes reset the 'column_sizes'

    if 'lapper' not in scope.data:
        scope.data["lapper"] = UTILS.Timer('tabba')
    lapper = scope.data["lapper"]
    lapper.start()
    lapper.clocking("begin")

    ### transpose if needed
    # the shape of the data should be like this:
    # [['DBX', '61.0000', '0.0041477', '-0.601%', '0.10754', '-0.601%', '0.25301', '6.55972'],
    # ['MBX', '218853', '8.2087e-07', '-0.226%', '0.000021282', '-0.226%', '0.17965', '4.65769'],
    # [...]]
    ### TODO: traspose is too costly for large dataset, the data should be right from the beginning
    ### or chached it
    #if transpose and dataTable:
    #    if 'transposed' not in scope.data or scope.data['transposed'] is None:
    #        if dataTable:
    #            dataTable = transpose_table(dataTable)
    #            scope.data['cached_data_table'] = dataTable
    #            scope.data['transposed'] = True
    #        if data_table_color:
    #            data_table_color = transpose_table(data_table_color)
    #            scope.data['data_table_color'] = data_table_color

    if transpose:
        dataTable = transpose_table(dataTable)
        if data_table_color:
            data_table_color = transpose_table(data_table_color)

    ### Manage dataloader
    ### TODO: create a different fun the init a loader as a list and then call create_tab
    tab_scope_is_active = False
    scope_exec_args = [screenState]
    chunk_size = None
    chunk_first_idx = None
    total_item_count = None
    row_count = None
    circular_selection = True
    lapper.clocking("if chunk")
    if chunk_loader:
        # get the scope.cursor and load the chunks...
        chunk_size = chunk_loader.chunk_size
        dataTable, first_idx = chunk_loader.get_items_hot_chunks()
        lapper.clocking("get hot chunk")
        # remove None elements
        dataTable = [row for row in dataTable if row is not None]
        lapper.clocking("remove None")

        total_item_count = chunk_loader.total_row_count
        row_count = len(dataTable)
        circular_selection = False

        lapper.clocking("some stuffs")
        if chunk_data_parser is not None:
            dataTable, data_table_keys = chunk_data_parser(dataTable)
        lapper.clocking("parser chunks")
        # update the offset in the loader
        # chunk_loader.update_offset(select)
    elif chunk_loader == []:
        total_item_count = 0
        row_count = 0
        dataTable = []
    elif dataTable is not None:
        total_item_count = len(dataTable)
        row_count = len(dataTable)
    else:
        dataTable = []
        total_item_count = 0
        row_count = 0

    ### end

    ### FRAME CACHE
    # not only screen_resized: the screen can be resized while this tab is not drawn
    tab_width = scr.getmaxyx()[1] - position.x
    width_changed = scope.data.get('tab_width') != tab_width
    scope.data['tab_width'] = tab_width

    def own_copies():
        """calc_size_column removes the columns that do not fit, and an empty table gets a row:
        on copies, the screen's rows (often kept between frames) stay whole"""
        nonlocal dataTable, data_table_color, data_table_legend, column_widths, formatters
        scope.data['cached_source'] = dataTable  # the screen's rows, to compare the next frame
        dataTable = [list(r) for r in dataTable]
        data_table_color = [list(r) for r in data_table_color] if data_table_color else data_table_color
        data_table_legend = list(data_table_legend) if data_table_legend is not None else None
        column_widths = list(column_widths) if column_widths is not None else None
        formatters = list(formatters) if formatters is not None else None
        scope.data['cached_data_table'] = dataTable
        scope.data['cached_data_table_color'] = data_table_color
        scope.data['cached_data_table_legend'] = data_table_legend
        scope.data['cached_column_widths'] = column_widths
        scope.data['cached_formatters'] = formatters
        scope.data['chunk_first_idx'] = chunk_first_idx

    if 'cached_data_table' not in scope.data or scope.data['cached_data_table'] is None or no_cache:
        # no_cache: new copies every frame, with all their columns, so new column sizes too
        # (sizes kept from a frame that dropped columns do not fit the copies: IndexError)
        if width_changed or no_cache:
            scope.data['column_sizes'] = None
        own_copies()
    else:
        old_source = scope.data.get('cached_source') or []
        old_first_idx = scope.data['chunk_first_idx']

        # compare only the first and the last row, and the first chunk idx
        if (dataTable and old_source and
            len(dataTable[0]) == len(old_source[0]) and
            dataTable[0] == old_source[0] and
            dataTable[-1] == old_source[-1] and
            chunk_first_idx == old_first_idx and
            not width_changed and
            not screenState.screen_resized):

            dataTable = scope.data['cached_data_table']
            data_table_color = scope.data['cached_data_table_color']
            data_table_legend = scope.data['cached_data_table_legend']
            column_widths = scope.data['cached_column_widths']
            formatters = scope.data['cached_formatters']
        else:
            own_copies()
            scope.data['column_sizes'] = None

    lapper.clocking("we chunk")

    ### update scope
    if scope is screenState.activeScope:
        # page up and down move by the visible rows, 0 or home go to the first row; they stop at
        # the ends (only ↑↓ go round)
        if total_item_count and (keyboardState.pageUp or keyboardState.pageDown or keyboardState.home):
            page_height = min(size.y, scr.getmaxyx()[0] - position.y - 1)
            page = max(1, page_height - 1 - (3 if data_table_legend is not None else 0))
            if keyboardState.home:
                scope.cursor = 0
            elif keyboardState.pageUp:
                scope.cursor = max(0, scope.cursor - page)
            else:
                scope.cursor = min(total_item_count - 1, scope.cursor + page)
        scope.update_no_sub(total_item_count, circular=circular_selection)
        screenState.scope_exec_args = scope_exec_args
        tab_scope_is_active = True
        screenState.footer_text += "| copy=y | page=pgup pgdn | top=0 "
    ### end scope stuff ####

    # it needs to be after the scope update
    selected_idx = scope.cursor
    if chunk_loader:
        chunk_loader.update_offset(selected_idx)


    ### if no data, make an epmty line

    if len(dataTable) == 0:
        if data_table_legend is not None or len(data_table_legend) > 0:
            new_empty_line = []
            for i in data_table_legend:
                new_empty_line.append('')
            new_empty_line[0] = "empty table"
            dataTable.append(new_empty_line)

    lapper.clocking("first color init")

    ### make empty data_table_color if...
    if data_table_color is None or not data_table_color:
        # calc_size_column removes columns from it: check the columns too, not only the rows
        if ('data_table_color' not in scope.data or scope.data['data_table_color'] == None
                or len(scope.data['data_table_color']) != len(dataTable)
                or (dataTable and len(scope.data['data_table_color'][0]) != len(dataTable[0]))):
            row = len(dataTable)
            col = len(dataTable[0]) if dataTable else 0
            data_table_color = [list([None] * col) for _ in range(row)]
            scope.data['data_table_color'] = data_table_color
        else:
            data_table_color = scope.data['data_table_color']

    if column_widths is None:
        if len(dataTable) > 0:
            column_widths = [None] * len(dataTable[0])
        elif data_table_legend:
            column_widths = [None] * len(data_table_legend)

    if formatters is None:
        if len(dataTable) > 0:
            formatters = [None] * len(dataTable[0])
        elif data_table_legend:
            formatters = [None] * len(data_table_legend)

    lapper.clocking("color_ewnd")

    ### assert the shape of the data
    if data_table_legend:
        if len(dataTable) == 0:
            pass
        else:
            assert len(data_table_legend) == len(dataTable[0]), f"legend data length ({len(data_table_legend)}) differ from the data ({len(dataTable[0])})"
            assert len(data_table_legend) == len(column_widths), f"column widths list lenght ({len(column_widths)}) differ from the data ({len(dataTable[0])})"
            assert len(data_table_legend) == len(formatters), f"formatters list lenght ({len(formatters)}) differ from the data ({len(dataTable[0])})"

    lapper.clocking("first")

    ### tab geometry
    ## get the dimensions and the position of the main window and calculate the pos
    ## relative to those
    temp_vec = scr.getmaxyx()
    parent_win_dim = UIgraph.Point(temp_vec[1], temp_vec[0])
    temp_vec = scr.getbegyx()
    parent_win_pos = UIgraph.Point(temp_vec[1], temp_vec[0])

    main_win_size = screenState.screen_size
    win_width = screenState.screen_size.x
    win_height = screenState.screen_size.y

    abs_pos_x = position.x + parent_win_pos.x
    abs_pos_y = position.y + parent_win_pos.y
    pos_x = position.x
    pos_y = position.y
    x_tabSize = size.x
    y_tabSize = size.y
    if y_tabSize + pos_y + 1 > parent_win_dim.y:
        y_tabSize = parent_win_dim.y - pos_y - 1

    height_low_bar = 1
    height_legend = 3
    if data_table_legend is None:
        height_legend = 0

    ### TODO: remove
    ### make the data as string before, it is wastefull to cast everything every frame
    lapper.clocking("cast init")

    ### curse customs colors
    P_soft = screenState.colorPairs["tab_soft"]
    P_dark = screenState.colorPairs["tab_dark"]
    P_soft_bg = screenState.colorPairs["tab_soft_bg"]
    P_select = screenState.colorPairs["tab_select"]
    P_selected = screenState.colorPairs["tab_selected"]
    P_win_selected = screenState.colorPairs["win_selected"]
    if tab_scope_is_active:
        P_win_selected = screenState.colorPairs["body"] if P_frame is None else P_frame
        if P_row_select is not None:
            P_select = P_row_select
    P_win_background = screenState.colorPairs["tab_soft"]

    # background for custom colors
    C_default_background = screenState.colors["background"]
    C_soft_background = screenState.colors["tab_soft"]
    C_dark_background = screenState.colors["tab_dark"]

    table_bk_colors = [C_soft_background, C_dark_background]  # these are not pairs
    table_color_pairs = [P_soft, P_dark]


    ### tab creation
    if multipleSelection:
        scope.data["idx_selected"] = []
    if "idx_first_element" not in scope.data:
        scope.data["idx_first_element"] = 0
    idx_first_element = scope.data["idx_first_element"]

    # afterward
    col_len = row_count
    visible_row_count = y_tabSize - height_low_bar - height_legend

    lapper.clocking("first inti alst")
    ### recalculate firt and last element
    idx_first_element, idx_last_element, select = recalcultate_first_and_last_element(selected_idx, idx_first_element, visible_row_count)
    #### update first element when window is resized
    tab_length = idx_last_element - idx_first_element
    if tab_length < visible_row_count:
        idx_first_element = max(idx_first_element - (visible_row_count - tab_length), 0)
        idx_first_element, idx_last_element, select = recalcultate_first_and_last_element(selected_idx, idx_first_element, visible_row_count)

    lapper.clocking("calu first alst")
    ### update first element
    scope.data["idx_first_element"] = idx_first_element

    # when the visible rows move, ncurses sees the same lines on other rows and scrolls that part
    # of the terminal, then repaints: between the two the old selected row flashes one row away
    # from where the new one is. redrawln makes it send the rows again instead (rule 13)
    if scope.data.get('drawn_first_element', idx_first_element) != idx_first_element:
        try:
            scr.redrawln(pos_y, min(y_tabSize + 1, scr.getmaxyx()[0] - pos_y))
        except curses.error:
            pass
    scope.data['drawn_first_element'] = idx_first_element

    # needed for lateral bar
    original_idx_first_element = idx_first_element
    if chunk_loader:
        idx_first_element -= first_idx
        idx_last_element -= first_idx
        select -= first_idx


    if chunk_loader:
        global DEBUG_OBJ
        DEBUG_OBJ.text = (
            f"first el: {idx_first_element} | last el: {idx_last_element} | scp.cur; {scope.cursor} | sel: {select} |"
            f" c. off: {chunk_loader.current_offset} | c. arena id: {chunk_loader.main_chunk_pointer} |"
            f" dataT len: {len(dataTable)} | first id {first_idx} | "
            f" firstIdx {idx_first_element}, lastIdx: {idx_last_element}, select {select} count: {visible_row_count}, countEff: {idx_last_element - idx_first_element}"
        )

    count = 0

    ### max dim for the table
    max_table_width = parent_win_dim.x - position.x - 2  # CONST for borders
    x_tabSize = max_table_width

    table = scr.subwin(y_tabSize, x_tabSize, abs_pos_y, abs_pos_x)
    table.bkgd(' ', curses.color_pair(P_win_background))

    ### highlight scope if selected
    if scope.selected():
        scr.addstr(pos_y + y_tabSize, pos_x, u'\u2580' * x_tabSize,
                   curses.color_pair(P_win_selected))
        scr.addstr(pos_y + y_tabSize, pos_x + x_tabSize, u'\u2598',
                   curses.color_pair(P_win_selected))
        for i in range(y_tabSize):
            scr.addstr(pos_y + i, pos_x + x_tabSize, u'\u258c',
                       curses.color_pair(P_win_selected))

    lapper.clocking("second")

    # calculate max dim and max number of columns
    # TODO: calc max size only for the visible columns
    # it is too slow on big list
    # or 
    # move outside as a precalc for all the list
    # or
    # make a persisten data so you do not recalc every time

    #if True:
    # TODO: make it None when the block_loader change of one unit, or calculate in a thread
    if 'column_sizes' not in scope.data or scope.data['column_sizes'] is None:
        x_colSize, x_colStart, max_str_len_columns = calc_size_column(
            dataTable, data_table_color, data_table_legend,
            scope, max_table_width, multipleSelection,
            x_tabSize, column_widths, formatters)
        scope.data['column_sizes'] = (x_colSize, x_colStart, max_str_len_columns)
    else:
        x_colSize, x_colStart, max_str_len_columns = scope.data['column_sizes']

    lapper.clocking("max size")

    ### legend loop ###
    row = 0
    if data_table_legend is not None:

        frame_legend = UIgraph.addCustomColorTuple(
            (C_soft_background, C_default_background),
            screenState.cursesColors)
        table.attron(curses.color_pair(frame_legend) | curses.A_BOLD)

        table.addstr(row, 0, u'\u2584' * (x_tabSize))
        table.addstr(row + 2, 0, u'\u2580' * (x_tabSize))
        row += 1
        table.attron(curses.color_pair(P_soft))
        table.addstr(row, 0, ' ' * (x_tabSize))
        if multipleSelection:
            table.addstr(row, 0, u' \u25A1 /\u25A0')
        else:
            table.addstr(row, 0, ' ')
        # only the items with a column: calc_size_column drops the columns that do not fit
        # and trims the legend, but with the column sizes cached the legend comes in whole
        for leg_item, x_col in zip(data_table_legend, x_colStart):
            table.addstr(row, x_col, str(leg_item))
        table_color_pairs.reverse()  # to begin always with the soft color
        table_bk_colors.reverse()  # to begin always with the soft color

        # disable bold
        table.attroff(curses.A_BOLD)

    current_selection_data = None
    ### data loop ###
    row = height_legend
    sliced_raw_dataTable = dataTable[idx_first_element:idx_last_element]
    sliced_idx_dataTable = range(idx_first_element, idx_last_element)


    # TODO: test casting only showed data
    sliced_dataTable = cast_table_items_to_string(sliced_raw_dataTable, formatters)

    for data_row, raw_data_row, data_idx in zip(sliced_dataTable, sliced_raw_dataTable, sliced_idx_dataTable):
        shade = row
        if background_like and data_idx in background_like:
            shade = row + background_like[data_idx] - data_idx
        C_custom_bk = table_bk_colors[shade % 2]
        P_current_attron = curses.color_pair(table_color_pairs[shade % 2])  # calling it P_... is misleading
        if data_idx == select:
            # the copy banner (y) gets the screen's row with all its columns, also those
            # calc_size_column dropped from the copies because they do not fit (ui rule 14)
            source = scope.data.get('cached_source')
            current_selection_data = source[data_idx] if source and data_idx < len(source) else raw_data_row
        if data_idx == select and tab_scope_is_active:
            P_current_attron = curses.color_pair(P_select)
            scope_exec_args.append(data_table_keys[data_idx] if data_table_keys else None)


        table.attron(P_current_attron)
        table.addstr(row, 0, ' ' * (x_tabSize))
        ##################################################
        #####work around curses bug last char last column
        ##################################################
        #try:
        #    table.addstr(data_idx, 0, ' ' * (x_tabSize))
        #except:
        #    pass
        ###################################################

        if multipleSelection:
            if data_idx in scope.data['idx_selected']:
                P_current_attron = curses.color_pair(P_selected)
                C_custom_bk = screenState.colors["chia_green"]
                table.attron(P_current_attron)
                table.addstr(data_idx, 0, ' ' * (x_tabSize))
                table.addstr(row, 1, u' \u25A0')
            else:
                table.addstr(row, 1, u' \u25A1')

        # check also the colors after the transpose, they could be broken
        for i_col, col in enumerate(data_row):
            text_color = data_table_color[data_idx][i_col]
            if text_color is not None and (data_idx != select or not tab_scope_is_active):
                text_c_pair = UIgraph.addCustomColorTuple(
                    (text_color, C_custom_bk),
                    screenState.cursesColors)
                table.attron(curses.color_pair(text_c_pair))

            max_str_length = max_str_len_columns[i_col] - 2  # free space for columns -> it is the COST column separator in calc_column_width
            if len(col) > max_str_length:
                if max_str_length > 10:
                    col = col[:max_str_length - 10] + "<...>" + col[len(col) - 5:]
                elif max_str_length > 4:
                    col = col[:max_str_length - 4] + "<...>"
                else:
                    col = "." * max_str_length


            table.addstr(row, x_colStart[i_col], str(col))
            table.attron(P_current_attron)


        row += 1
        count += 1


    ### position bar
    P_soft = screenState.colorPairs["tab_soft_bg"]
    P_dark = screenState.colorPairs["tab_dark"]
    P_win_selected = screenState.colorPairs["win_selected"]

    row_selected = select
    # idx_first_element
    # idx_last_element

    lapper.clocking("thirdddd")

    steps = total_item_count - visible_row_count
    if steps > 0:
        bar_dim = max(visible_row_count - steps, 1)
        bar_pos = floor(original_idx_first_element / steps * min(steps, visible_row_count - 1))

        #global DEBUG_OBJ
        #DEBUG_OBJ.text = (
        #    f"steps: {steps}, bar_dim: {bar_dim}, bar_pos: {bar_pos}"
        #    f" visible_row_count: {visible_row_count}, tot_elem: {col_len}"
        #    f" ratio idx/step: {original_idx_first_element / steps}"
        #)

        bar_row = height_legend
        table.attron(curses.color_pair(P_soft))
        for i in range(visible_row_count):
            if i == bar_pos:
                table.attron(curses.color_pair(P_dark))
            elif i == (bar_pos + bar_dim):
                table.attron(curses.color_pair(P_soft))
            table.addstr(bar_row + i, max_table_width - 1, u'\u2588')
            #table.addstr(bar_row + i, max_table_width - 1, ' ')


    ### end of the window
    table.attron(curses.color_pair(P_soft_bg) | curses.A_BOLD)
    while row <= (y_tabSize - height_low_bar):
        try:
            # TAB_END_CHAR: ╱, or / if a terminal is slow to draw it (GNOME Terminal was)
            table.addstr(row, 0, TAB_END_CHAR * (x_tabSize))
        except:
            ### last line curses bug ###
            pass
        row += 1
    table.attroff(curses.A_BOLD)

    # if yanked
    copy_scope = screenState.scopes['copy']
    if (keyboardState.yank and tab_scope_is_active) or (scope.selected() and screenState.activeScope == copy_scope):
        # create a new over scope where you can select the bit of info you want
        def copy_action():
            create_copy_banner(table, screenState, scope, current_selection_data, False)
        screenState.pending_action.append([1, copy_action])

    lapper.clocking("end inside")
    lapper.end()
    print(lapper)

    return scope


def create_message_banner(stdscr, screenState: ScreenState, parent_scope: Scope,
                          address: str):
    ### name
    scope_name = f"{parent_scope.id}_the_message"

    ### init scope and add to paren
    if scope_name not in screenState.scopes:
        scope = Scope(scope_name, parent_scope.screen, screenState)
        scope.parent_scope = parent_scope
        scope.main_scope = parent_scope.main_scope
        scope.exec = ScopeActions.activate_scope
        #parent_scope.sub_scopes[scope_name] = scope

        scope.exec_esc = ScopeActions.exit_scope
        screenState.activeScope = scope

    scope: Scope = screenState.scopes[scope_name]
    scope.set_visible()
    tab_scope_is_active = False
    scope_exec_args = [screenState, address]

    if scope is screenState.activeScope:
        scope.update()
        screenState.scope_exec_args = scope_exec_args
        tab_scope_is_active = True

    #### end init

    if screenState.activeScope == scope or screenState.activeScope.name in scope.sub_scopes:

        P_body = screenState.colorPairs["body"]
        P_banner = screenState.colorPairs["copy_banner"]  # change with a paste bannnnner
        P_win_sel = screenState.colorPairs["up"]  # change with a paste bannnnner
        P_win_background = screenState.colorPairs["tab_soft"]
        temp_vec = stdscr.getmaxyx()
        win_dim = UIgraph.Point(temp_vec[1], temp_vec[0])
        width = int(win_dim.x * 0.85)
        height = 11
        pos_x = (win_dim.x - width) // 2
        pos_y = win_dim.y // 2 - height // 2

        banner = stdscr.subwin(height, width, pos_y, pos_x)
        banner.bkgd(' ', curses.color_pair(P_banner))

        temp_vec = banner.getmaxyx()
        ban_dim = UIgraph.Point(width, height)

        for i in range(height - 1):
            create_text(banner, UIgraph.Point(0, i), ' ' * ban_dim.x, P_banner, True)

        margin = UIgraph.Point(0,1)
        text = f"Address saved..."
        create_text_aligned(banner, margin, text, P_banner, align_h=1)
        margin += UIgraph.Point(0,1)
        create_text_aligned(banner, margin, f"{address}", P_banner, bold=True, align_h=1)
        pos = UIgraph.Point(1,4)

        button_name = 'ok'
        button_lenght = len(button_name) + 6
        bbox = UIgraph.Point(button_lenght, 1)
        margin += UIgraph.Point(0,2)
        pos = align_bounding_box(banner, bbox, margin, align_h=1)
        scope_search_button: Scope = create_button(banner, screenState, scope, button_name, pos,
                                                   custom_scope_function=ScopeActions.exit_scope_N(2),
                                                   button_type='execution',
                                                   C_background=screenState.colors['tab_softer'],      # background
                                                   C_text=screenState.colors['white'],                    # text
                                                   C_button=screenState.colors['chia_green'],  # button color
                                                   #C_button=screenState.colors['orange_btc'],  # button color
                                                   C_selection=screenState.colors['gray'],           # when selected
                                                   )


def confirm_banner_scope(screenState: ScreenState, parent_scope: Scope, banner_name: str) -> Scope:
    """Scope of a confirmation banner (see create_confirm_banner), activate it to open the banner"""
    scope_name = f"{parent_scope.id}_{banner_name}"
    if scope_name not in screenState.scopes:
        scope = Scope(scope_name, parent_scope.screen, screenState)
        scope.parent_scope = parent_scope
        scope.main_scope = parent_scope.main_scope
        scope.exec = ScopeActions.activate_scope
        scope.exec_esc = ScopeActions.exit_scope
    return screenState.scopes[scope_name]


def create_confirm_banner(stdscr, screenState: ScreenState, parent_scope: Scope, banner_name: str,
                          lines: list, confirm_text: str, fit: bool = False,
                          C_confirm=None, C_cancel=None, C_button_text=None,
                          extra_text: str = None, C_extra=None):
    """Banner with a question and two buttons: confirm_text and cancel (esc cancels too).
    extra_text: a third button between them (e.g. the quit banner's turn everything off), in
    C_extra (C_confirm by default); it returns 'extra' in the frame it is pressed. Cancel is then
    the third button: cursor_x = 2 selects it when the banner opens.
    Draw it while its scope (confirm_banner_scope) or one of its buttons is active.
    fit: as wide as its content and a quarter of it more on each side, 2 rows higher (one above,
    one under), not 85% of the screen. C_confirm, C_cancel: the buttons (red and green by
    default: a destructive action; ui-rules, 15); C_button_text: their text (white by default)
    Return True in the frame the user confirms, then the banner closes"""
    scope = confirm_banner_scope(screenState, parent_scope, banner_name)
    active = screenState.activeScope
    if active is not scope and active.parent_scope is not scope:
        return False

    if scope is active:
        scope.update_2d()
        screenState.scope_exec_args = [screenState]

    P_banner = screenState.colorPairs["copy_banner"]
    C_background = screenState.colors['tab_softer']
    cancel_text = 'cancel'
    buttons_width = len(confirm_text) + 6 + 4 + len(cancel_text) + 6
    if extra_text:
        buttons_width += len(extra_text) + 6 + 4
    win_dim = UIgraph.Point(stdscr.getmaxyx()[1], stdscr.getmaxyx()[0])
    if fit:
        content = max([text_width(line) for line in lines] + [buttons_width])
        width = min(content + 2 * math.ceil(content / 4), win_dim.x - 2)
        height = len(lines) + 7  # 1 above, the lines, 1, the buttons (3), 1 under; the last row is not drawn
    else:
        width = int(win_dim.x * 0.85)
        height = len(lines) + 6
    height = min(height, win_dim.y - 1)
    banner = stdscr.subwin(height, width, win_dim.y // 2 - height // 2, (win_dim.x - width) // 2)
    banner.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))
    for i in range(height - 1):
        create_text(banner, UIgraph.Point(0, i), ' ' * width, P_banner, True)

    margin = UIgraph.Point(0, 1)
    for n, line in enumerate(lines):
        create_text_aligned(banner, margin, line, P_banner, bold=(n == 0), align_h=1)
        margin += UIgraph.Point(0, 1)

    # the two buttons on one row, centered
    bbox = UIgraph.Point(buttons_width, 1)
    margin += UIgraph.Point(0, 1)
    pos = align_bounding_box(banner, bbox, margin, align_h=1)
    white = C_button_text or screenState.colors['white']
    C_selection = screenState.colors['gray']
    confirm_button = create_button(banner, screenState, scope, confirm_text, pos,
                                   custom_scope_function=ScopeActions.press_enter,
                                   button_type='execution', C_background=C_background,
                                   C_text=white, C_selection=C_selection,
                                   C_button=C_confirm or screenState.colors['red'])
    pos += UIgraph.Point(len(confirm_text) + 6 + 4, 0)
    extra_button = None
    if extra_text:
        extra_button = create_button(banner, screenState, scope, extra_text, pos,
                                     custom_scope_function=ScopeActions.press_enter,
                                     button_type='execution', C_background=C_background,
                                     C_text=white, C_selection=C_selection,
                                     C_button=C_extra or C_confirm or screenState.colors['red'])
        pos += UIgraph.Point(len(extra_text) + 6 + 4, 0)
    create_button(banner, screenState, scope, cancel_text, pos,
                  custom_scope_function=ScopeActions.exit_scope_N(2),
                  button_type='execution', C_background=C_background, C_text=white,
                  C_selection=C_selection, C_button=C_cancel or screenState.colors['chia_green'])

    if confirm_button.data.get('pressed_enter'):
        confirm_button.data['pressed_enter'] = False
        screenState.activeScope = parent_scope
        return True
    if extra_button is not None and extra_button.data.get('pressed_enter'):
        extra_button.data['pressed_enter'] = False
        screenState.activeScope = parent_scope
        return 'extra'
    return False


def action_strip_scope(screenState: ScreenState, parent_scope: Scope, name: str) -> Scope:
    """Scope of an action strip (see create_action_strip): ←→ choose an action, enter sets
    data['pressed'] (the screen reads it and runs the action at cursor_x), esc goes back to
    the parent. It is not a sub scope of the parent: the parent activates it (e.g. enter on
    a table row), the arrows of the parent never reach it"""
    scope_name = f"{parent_scope.id}_{name}"
    if scope_name not in screenState.scopes:
        scope = Scope(scope_name, parent_scope.screen, screenState)
        scope.parent_scope = parent_scope
        scope.main_scope = parent_scope.main_scope
        scope.exec = ScopeActions.activate_scope
        scope.exec_own = lambda scope, *args: scope.data.__setitem__('pressed', True)
    return screenState.scopes[scope_name]


def create_action_strip(stdscr, screenState: ScreenState, pos: UIgraph.Point, width: int, actions: list,
                        selected=None, disabled=(), info: str = '', info_error=False):
    """A one line strip, under a table, with the actions on its selected row and a text on
    the right (what the row is, why an action can not run, the result of the last one).
    selected: the index of the action under the cursor while the strip is active, None otherwise;
    disabled: the actions that can not run now, in gray"""
    C_soft = screenState.colors["tab_soft"]
    P_strip = screenState.colorPairs["tab_soft"]
    P_action = screenState.colorPairs["title"]
    P_selected = screenState.colorPairs["xch"]
    P_disabled = UIgraph.addCustomColorTuple((screenState.colors["gray"], C_soft), screenState.cursesColors)
    P_error = UIgraph.addCustomColorTuple((screenState.colors["red"], C_soft), screenState.cursesColors)
    max_x = stdscr.getmaxyx()[1]
    width = min(width, max_x - pos.x - 1)
    if width <= 0:
        return
    stdscr.addstr(pos.y, pos.x, ' ' * width, curses.color_pair(P_strip))
    x = pos.x + 1
    for n, action in enumerate(actions):
        text = f" {action} "
        if x + len(text) >= pos.x + width:
            break
        if n == selected:
            pair = P_selected
        elif action in disabled:
            pair = P_disabled
        else:
            pair = P_action
        stdscr.addstr(pos.y, x, text, curses.color_pair(pair) | curses.A_BOLD)
        x += len(text) + 2
    x += 2
    room = pos.x + width - x - 1
    if info and room > 3:
        text = info if len(info) <= room else info[:room - 3] + '...'
        stdscr.addstr(pos.y, x, text, curses.color_pair(P_error if info_error else P_strip))


def draw_cell_frame(stdscr, screenState: ScreenState, pos: UIgraph.Point, width: int, active: bool,
                    C_background=None):
    """The selection frame (bottom ▀ and right ▌, joined by ▘) around one cell of a table,
    drawn on the table: gray while the cell is selected, green while it is being edited.
    C_background: the background of the row under the frame (default: the screen's)"""
    C_frame = screenState.colors["chia_green" if active else "gray"]
    P_frame = UIgraph.addCustomColorTuple((C_frame, C_background or screenState.colors["background"]),
                                          screenState.cursesColors)
    max_y, max_x = stdscr.getmaxyx()
    if pos.y + 1 >= max_y or pos.x + width >= max_x:
        return
    stdscr.addstr(pos.y + 1, pos.x, u'▀' * width, curses.color_pair(P_frame))
    stdscr.addstr(pos.y, pos.x + width, u'▌', curses.color_pair(P_frame))
    stdscr.addstr(pos.y + 1, pos.x + width, u'▘', curses.color_pair(P_frame))


def create_save_address_banner(stdscr, screenState: ScreenState, parent_scope: Scope,
                               address: str):
    ### name
    #scope_name = f"{parent_scope.id}_{scope_name}"
    scope_name = "save_address_banner"

    ### init scope and add to paren
    if scope_name not in screenState.scopes:
        scope = Scope(scope_name, parent_scope.screen, screenState)
        scope.parent_scope = parent_scope
        scope.main_scope = parent_scope.main_scope
        scope.exec = ScopeActions.activate_scope
        #parent_scope.sub_scopes[scope_name] = scope

        scope.exec_esc = ScopeActions.exit_scope
        screenState.activeScope = scope

    scope: Scope = screenState.scopes[scope_name]
    scope.set_visible()
    tab_scope_is_active = False
    scope_exec_args = [screenState, address]

    if scope is screenState.activeScope:
        scope.update()
        screenState.scope_exec_args = scope_exec_args
        tab_scope_is_active = True

    #### init

    P_body = screenState.colorPairs["body"]
    P_banner = screenState.colorPairs["copy_banner"]  # change with a paste bannnnner
    P_win_sel = screenState.colorPairs["up"]  # change with a paste bannnnner
    P_win_background = screenState.colorPairs["tab_soft"]
    temp_vec = stdscr.getmaxyx()
    win_dim = UIgraph.Point(temp_vec[1], temp_vec[0])
    width = int(win_dim.x * 0.85)
    height = 11
    pos_x = (win_dim.x - width) // 2
    pos_y = win_dim.y // 2 - height // 2

    banner = stdscr.subwin(height, width, pos_y, pos_x)
    banner.bkgd(' ', curses.color_pair(P_body))

    temp_vec = banner.getmaxyx()
    ban_dim = UIgraph.Point(width, height)

    for i in range(height - 1):
        create_text(banner, UIgraph.Point(0, i), ' ' * ban_dim.x, P_banner, True)

    margin = UIgraph.Point(0,1)
    text = f"Do you want to save the following address?"
    create_text_aligned(banner, margin, text, P_banner, align_h=1)
    margin += UIgraph.Point(0,1)
    create_text_aligned(banner, margin, f"{address}", P_banner, bold=True, align_h=1)
    pos = UIgraph.Point(1,4)

    prompt_name = 'address_name'
    prompt_scope_name = f"{scope.id}_{prompt_name}"

    if prompt_scope_name not in screenState.scopes:
        prompt_scope = Scope(prompt_scope_name, parent_scope.screen, screenState)
        prompt_scope.parent_scope = scope
        prompt_scope.main_scope = scope.main_scope
        prompt_scope.exec = ScopeActions.activate_scope
        scope.sub_scopes[prompt_scope_name] = prompt_scope
        prompt_scope.visible = True

        prompt_scope.exec_own = ScopeActions.select_next_scope

        prompt_scope.data["prompt"] = ""
        prompt_scope.data["cursor"] = 0
        prompt_scope.data["valid_data"] = True
        prompt_scope.data["invalid_data_message"] = 'INV'

    prompt_scope = screenState.scopes[prompt_scope_name]

    pre_text = "Address name: "
    prompt_len = 40
    tot_len = len(pre_text) + prompt_len
    bbox = UIgraph.Point(tot_len, 1)
    margin += UIgraph.Point(0,2)
    pos = align_bounding_box(banner, bbox, margin, align_h=1)
    create_prompt(banner, screenState, KeyboardState, scope, prompt_name, pos,
                  pre_text, tot_len, P_banner, prepped_scope=prompt_scope,
                  ui_error_inside_the_prompt=False,
                  P_text_field=screenState.colorPairs['text_field_banner'],
                  C_selected=screenState.colors['chia_green'])

    scope_exec_args.append(prompt_scope.data['prompt'])
    scope_exec_args.append(prompt_scope)

    button_name = 'save address'
    button_lenght = len(button_name) + 6
    bbox = UIgraph.Point(button_lenght, 1)
    margin += UIgraph.Point(0,2)
    pos = align_bounding_box(banner, bbox, margin, align_h=1)
    scope_search_button: Scope = create_button(banner, screenState, scope, button_name, pos,
                                               custom_scope_function=ScopeActions.save_address,
                                               button_type='execution',
                                               C_background=screenState.colors['tab_softer'],      # background
                                               C_text=screenState.colors['white'],                    # text
                                               C_button=screenState.colors['chia_green'],  # button color
                                               #C_button=screenState.colors['orange_btc'],  # button color
                                               C_selection=screenState.colors['gray'],           # when selected
                                               )


# now we save the banner in screenState.pending_action, so only init should not be neccessary anymore...
def create_paste_banner(stdscr, screenState: ScreenState, parent_scope: Scope, only_init: bool):
    ### name
    tab_name = "paste"

    ### init scope and add to paren
    if screenState.scopes[tab_name] is None:
        scope = Scope(tab_name, parent_scope.screen, screenState)
        scope.parent_scope = parent_scope
        scope.main_scope = parent_scope.main_scope
        scope.exec = ScopeActions.activate_scope
        #parent_scope.sub_scopes[tab_name] = scope

        # retrive text from the clipboard
        os_clip = PLAT.read_clipboard() or ""
        data = [os_clip] + list(screenState.roto_clipboard)
        scope.data['clipboard'] = data

        def paste(scope: Scope, screenState: ScreenState):
            prompt_scope = scope.parent_scope
            clip = scope.data['clipboard'][scope.cursor]
            idx = prompt_scope.data['cursor']
            s = prompt_scope.data['prompt']
            prompt_scope.data['prompt'] = s[:idx] + clip + s[idx:]
            prompt_scope.data['cursor'] += len(clip)
            screenState.activeScope = scope.parent_scope
            screenState.scopes[tab_name] = None
            return scope.parent_scope

        scope.exec_own = paste

        def deactivate_scope(scope: Scope, screenState: ScreenState):
            scope = ScopeActions.exit_scope(scope, screenState)
            screenState.scopes[tab_name] = None

        scope.exec_esc = deactivate_scope
        screenState.activeScope = scope

    scope: Scope = screenState.scopes[tab_name]
    tab_scope_is_active = False
    scope_exec_args = [screenState]
    data = scope.data['clipboard']
    if scope is screenState.activeScope:
        scope.update_no_sub(len(data))
        screenState.scope_exec_args = scope_exec_args
        tab_scope_is_active = True

    if only_init:
        return scope

    P_win_test = screenState.colorPairs["copy_banner"]  # change with a paste bannnnner
    P_win_sel = screenState.colorPairs["up"]  # change with a paste bannnnner
    temp_vec = stdscr.getmaxyx()
    win_dim = UIgraph.Point(temp_vec[1], temp_vec[0])
    width = int(win_dim.x * 0.85)
    height = 10
    pos_x = (win_dim.x - width) // 2
    pos_y = win_dim.y // 2 - height // 2

    banner = stdscr.subwin(height, width, pos_y, pos_x)

    temp_vec = banner.getmaxyx()
    ban_dim = UIgraph.Point(width, height)
    for i in range(height - 1):
        create_text(banner, UIgraph.Point(0, i), ' ' * ban_dim.x, P_win_test, True)

    p = UIgraph.Point(0,0)
    create_text_aligned(banner, p, "PASTE", P_win_test, True, align_h=1)

    p += UIgraph.Point(0,2)

    # formatting distance, truncating if necessary
    description_length = 19  # length of " | system clipboard"
    max_str_length = int((width - description_length) * (2/3))
    max_length = 0
    formatted_data = []
    for i in data:
        if len(i) > max_str_length:
            i = i[:max_str_length - 10] + "<...>" + i[len(i) - 5:]
        if len(i) > max_length:
            max_length = len(i)
        formatted_data.append(i)

    space = 10
    tot_length = max_length + description_length + space
    margin = floor((width - tot_length) / 2)

    selection = scope.cursor

    for i, item in enumerate(formatted_data):
        if i == 0:
            first_item = 0
            pre_fix = "System clipboard"
            p_text = p + UIgraph.Point(0, 1)
            create_text_aligned(banner, p_text, "/" * (max_length + description_length), P_win_test, True, align_h=1)
        else:
            first_item = 1
            pre_fix = "Roto clipboard"
        if selection == i:
            color_pair = P_win_sel
        else:
            color_pair = P_win_test
        p_text = p + UIgraph.Point(margin, i + first_item)
        create_text_aligned(banner, p_text, f"{1 + i} | {str(item)}", color_pair, True, align_h=0)
        create_text_aligned(banner, p_text, f"{pre_fix}", color_pair, True, align_h=2)


def create_copy_banner(stdscr, screenState: ScreenState, parent_scope: Scope, data,
                       only_init: bool):
    ### name
    tab_name = "copy"

    ### init scope and add to paren
    if screenState.scopes[tab_name] is None:
        scope = Scope(tab_name, parent_scope.screen, screenState)
        scope.parent_scope = parent_scope
        scope.main_scope = parent_scope.main_scope
        scope.exec = ScopeActions.activate_scope
        ## not added as sub-scope, or when i delete it, i should delete also from there?
        # parent_scope.sub_scopes[tab_name] = scope

        #scope.data['copied_data'] = data.insert(0, 'all')  # element to select everything
        # cast data
        data = data.copy()
        for idx, i in enumerate(data):
            data[idx] = str(i)

        data.insert(0, 'all')
        scope.data['copied_data'] = data

        def copy_to_clipboard(scope: Scope, screenState: ScreenState):
            if scope.cursor_x == 0:
                copied_item = str(scope.data['copied_data'])
            else:
                copied_item = scope.data['copied_data'][scope.cursor_x]
            PLAT.write_clipboard(copied_item)
            screenState.roto_clipboard.appendleft(copied_item)
            screenState.activeScope = scope.parent_scope
            screenState.scopes[tab_name] = None
            return scope.parent_scope

        scope.exec_own = copy_to_clipboard

        def deactivate_scope(scope: Scope, screenState: ScreenState):
            scope = ScopeActions.exit_scope(scope, screenState)
            screenState.scopes[tab_name] = None

        scope.exec_esc = deactivate_scope
        screenState.activeScope = scope

    scope: Scope = screenState.scopes[tab_name]
    tab_scope_is_active = False
    scope_exec_args = [screenState]
    data = scope.data['copied_data']  # to keep the data consistent

    if scope is screenState.activeScope:
        scope.update_no_sub(len(data))
        screenState.scope_exec_args = scope_exec_args
        tab_scope_is_active = True

    # TODO
    # update cursor_x
    # temp fix for keyboard execution left/right inverted
    # cursor_x = scope.cursor_x * -1 % len(data)
    cursor_x = scope.cursor_x  # % len(data)

    if only_init:
        return scope

    P_win_test = screenState.colorPairs["test"]
    P_win_test = screenState.colorPairs["copy_banner"]

    temp_vec = stdscr.getmaxyx()
    win_dim = UIgraph.Point(temp_vec[1], temp_vec[0])
    temp_vec = stdscr.getbegyx()
    win_pos = UIgraph.Point(temp_vec[1], temp_vec[0])

    width = int(win_dim.x * 0.85)
    spacing = 3
    overlength_spacer = 10  # len of '<...>' + 5 chars
    separator = '|'

    # format the data in way that everything is always visible, no need for scrolling: a fair
    # share of the width for the long items, never less than 16, never more than a line
    max_str_length = int(width / len(data))
    overlenght_word_count = 0
    other_word_tot_length = 0
    for i in data:
        if len(i) > max_str_length:
            overlenght_word_count += 1
        else:
            other_word_tot_length += len(i)
    if overlenght_word_count == 0:
        max_str_length = floor((width - spacing * len(data)) / len(data))
    else:
        max_str_length = floor((width - spacing * len(data) - other_word_tot_length -
            overlength_spacer * overlenght_word_count) / overlenght_word_count)
    max_str_length = min(max(max_str_length, 16), width - 8)

    formatted_data = []
    for i in data:
        if len(i) > max_str_length:
            i = i[:max_str_length - 10] + "<...>" + i[len(i) - 5:]
        formatted_data.append(i)

    # the items in lines (a line: [(index, text)]), each line with its selection row under it;
    # the banner is as high as its lines, the lines that do not fit in the window are not shown
    lines = [[]]
    line_len = 1  # the separator at the start of a line
    for n, d in enumerate(formatted_data):
        text = f" {d} {separator}"
        if lines[-1] and line_len + len(text) > width - 4:
            lines.append([])
            line_len = 1
        lines[-1].append((n, text))
        line_len += len(text)
    lines = lines[:max((win_dim.y - 3) // 2, 1)]

    height = 2 + 2 * len(lines)
    pos_x = (win_dim.x - width) // 2
    pos_y = win_pos.y + max(win_dim.y // 2 - height // 2, 0)
    banner = stdscr.subwin(height, width, pos_y, pos_x)
    banner.bkgd(' ', curses.color_pair(P_win_test))
    banner.erase()
    ban_dim = UIgraph.Point(width, height)
    create_text_aligned(banner, UIgraph.Point(0, 0), "COPY", P_win_test, True, align_h=1)

    widest = max(1 + sum(len(text) for _, text in line) for line in lines)
    left = max((ban_dim.x - widest) // 2, 2)
    for k, line in enumerate(lines):
        p = UIgraph.Point(left, 2 + 2 * k)
        create_text(banner, p, separator, P_win_test, True)
        p += UIgraph.Point(1, 0)
        for n, text in line:
            create_text(banner, p, text, P_win_test, True)
            if cursor_x == 0 or cursor_x == n:
                selection_len = len(text) if cursor_x == 0 else len(text) - len(separator)
                selection_len = min(selection_len, ban_dim.x - p.x - 1)
                create_text(banner, p + UIgraph.Point(0, 1), u'\u2580' * selection_len, P_win_test, True)
            p += UIgraph.Point(len(text), 0)


def safe_addstr(win, y: int, x: int, string: str) -> None:
    """
    Safely writes a string to a curses window.
    Prevents crashes caused by curses throwing errors when writing to the 
    bottom-right character of a window.
    """
    try:
        win.addstr(y, x, string)
    except curses.error:
        pass


def create_tab_large(scr,
                     screenState,
                     parent_scope,
                     tab_name: str,
                     dataTable,
                     data_table_keys: List[str],
                     data_table_color,
                     transpose: bool,
                     pos,
                     size,
                     keyboardState,
                     sub_scope_activation,
                     row_height,
                     active=False,
                     multipleSelection=False,
                     data_table_legend=None,
                     column_widths=None,
                     formatters=None,
                     graph_data=None,
                     is_singular_item_table=True):
    """
    Create a beautiful and shining tab for large content blocks with custom row heights.
    - dataTable: 2-dimensional data list
    - data_table_keys: keys used when select actions fire
    - active: selection logic active
    - is_singular_item_table: if single-item, parent navigation is respected
    """
    ### Unique Name Assignment
    tab_name = f"{parent_scope.id}_{tab_name}"

    ### Scope Initialization & Registration
    if tab_name not in screenState.scopes:
        scope = Scope(tab_name, parent_scope.screen, screenState)
        scope.parent_scope = parent_scope
        scope.main_scope = parent_scope
        scope.exec = ScopeActions.activate_scope
        parent_scope.sub_scopes[tab_name] = scope
        scope.visible = True
        scope.exec_own = sub_scope_activation

    scope = screenState.scopes[tab_name]
    scope.set_visible()
    scope.base_point = pos

    ### Transpose if requested
    if transpose and dataTable:
        dataTable = transpose_table(dataTable)
        if data_table_color:
            data_table_color = transpose_table(data_table_color)

    ### Update scope status
    tab_scope_is_active = False
    scope_exec_args = [screenState]
    total_item_count = len(dataTable) if dataTable is not None else 0
    row_count = total_item_count

    if scope is screenState.activeScope:
        if False:  # Reserved fallback path matching your original logic structures
            screenState.activeScope = scope.parent_scope
        else:
            scope.update_no_sub(total_item_count)
            screenState.scope_exec_args = scope_exec_args
            tab_scope_is_active = True
            screenState.footer_text += "| copy=y "

    selected_idx = scope.cursor

    ### If no data, populate a fallback empty representation
    if total_item_count == 0:
        if data_table_legend:
            new_empty_line = [''] * len(data_table_legend)
            new_empty_line[0] = "empty table"
            dataTable = [new_empty_line]
            total_item_count = 1
            row_count = 1

    ### Ensure custom data table colors exist
    if data_table_color is None:
        row = len(dataTable)
        col = len(dataTable[0]) if row > 0 else 0
        data_table_color = [[None] * col for _ in range(row)]
        scope.data['data_table_color'] = data_table_color

    if column_widths is None:
        cols_count = len(dataTable[0]) if len(dataTable) > 0 else (len(data_table_legend) if data_table_legend else 0)
        column_widths = [None] * cols_count

    if formatters is None:
        cols_count = len(dataTable[0]) if len(dataTable) > 0 else (len(data_table_legend) if data_table_legend else 0)
        formatters = [None] * cols_count

    ### Assert basic physical shape integrity
    if data_table_legend and len(dataTable) > 0:
        assert len(data_table_legend) == len(dataTable[0]), \
            f"legend data length ({len(data_table_legend)}) differs from the data ({len(dataTable[0])})"
        assert len(data_table_legend) == len(column_widths), \
            f"column widths list length ({len(column_widths)}) differs from the data ({len(dataTable[0])})"

    ### Geometry & Window boundaries
    win_width = screenState.screen_size.x
    win_height = screenState.screen_size.y

    if row_height != 2:
        row_height = row_height + (not row_height % 2)

    x_tabSize = size.x
    y_tabSize = size.y

    height_low_bar = 1
    height_legend = 3 if data_table_legend is not None else 0
    # Curses color initializations
    P_soft = screenState.colorPairs["tab_soft"]
    P_dark = screenState.colorPairs["tab_dark"]
    P_soft_bg = screenState.colorPairs["tab_soft_bg"]
    P_dark_bg = screenState.colorPairs["tab_dark_bg"]
    P_select = screenState.colorPairs["tab_select"]
    P_selected = screenState.colorPairs["tab_selected"]
    P_win_selected = screenState.colorPairs["win_selected"]
    if tab_scope_is_active:
        P_win_selected = screenState.colorPairs["body"]
    P_win_background = screenState.colorPairs["tab_soft"]

    C_default_background = screenState.colors["background"]
    C_soft_background = screenState.colors["tab_soft"]
    C_dark_background = screenState.colors["tab_dark"]

    table_bk_colors = [C_soft_background, C_dark_background]
    table_color_pairs = [P_soft, P_dark]
    table_alternative_bk_pairs = [P_soft_bg, P_dark_bg]


    if multipleSelection and "idx_selected" not in scope.data:
        scope.data["idx_selected"] = []
    if "idx_first_element" not in scope.data:
        scope.data["idx_first_element"] = 0
    idx_first_element = scope.data["idx_first_element"]

    # Calculate actual row space and correct items fitting inside height boundaries
    col_len = row_count
    visible_row_count = y_tabSize - height_low_bar - height_legend
    visible_item_count = max(visible_row_count // row_height, 1)

    ### Calculate vertical viewport slicing boundaries
    idx_first_element, idx_last_element, select = recalcultate_first_and_last_element(
        selected_idx, idx_first_element, visible_item_count
    )
    
    # Adjust scrolling when resized
    tab_length = idx_last_element - idx_first_element
    if tab_length < visible_item_count:
        idx_first_element = max(idx_first_element - (visible_item_count - tab_length), 0)
        idx_first_element, idx_last_element, select = recalcultate_first_and_last_element(
            selected_idx, idx_first_element, visible_item_count
        )

    scope.data["idx_first_element"] = idx_first_element
    original_idx_first_element = idx_first_element

    # Absolute drawing limits
    max_table_width = win_width - pos.x - 3
    x_tabSize = max_table_width

    y_copy_win = win_height - pos.y - 2
    copy_win = scr.subwin(y_copy_win, x_tabSize, pos.y, pos.x)

    table = scr.subwin(y_tabSize, x_tabSize, pos.y, pos.x)
    table.bkgd(' ', curses.color_pair(P_win_background))

    # Highlight active border frame
    if scope.selected():
        scr.addstr(pos.y + y_tabSize - 1, pos.x, u'\u2580' * x_tabSize, curses.color_pair(P_win_selected))
        scr.addstr(pos.y + y_tabSize - 1, pos.x + x_tabSize, u'\u2598', curses.color_pair(P_win_selected))
        for i in range(y_tabSize):
            scr.addstr(pos.y + i - 1, pos.x + x_tabSize, u'\u258c', curses.color_pair(P_win_selected))

    if scope.selected() and data_table_keys is not None and len(data_table_keys) == 1:
        screenState.scope_exec_args = [screenState, data_table_keys[0]]
    else:
        screenState.scope_exec_args = [screenState]

    # Precalculate column positions
    x_colSize, x_colStart, max_str_len_columns = calc_size_column(
        dataTable, data_table_color, data_table_legend,
        scope, max_table_width, multipleSelection,
        x_tabSize, column_widths, formatters
    )

    row = 0
    if data_table_legend is not None:
        frame_legend = UIgraph.addCustomColorTuple(
            (C_soft_background, C_default_background),
            screenState.cursesColors
        )
        table.attron(curses.color_pair(frame_legend) | curses.A_BOLD)

        table.addstr(row, 0, u'\u2584' * x_tabSize)
        table.addstr(row + 2, 0, u'\u2580' * x_tabSize)
        row += 1

        table.attron(curses.color_pair(P_soft))
        table.addstr(row, 0, ' ' * x_tabSize)

        if multipleSelection:
            table.addstr(row, 0, u' \u25A1 /\u25A0')
        else:
            table.addstr(row, 0, ' ')

        for idx, leg_item in enumerate(data_table_legend):
            table.addstr(row, x_colStart[idx], str(leg_item))

        if row_height == 2:
            table_color_pairs.reverse()
            table_bk_colors.reverse()
            table_alternative_bk_pairs.reverse()

        table.attroff(curses.A_BOLD)








    #if data_table_legend is not None:

    #    frame_legend = UIgraph.addCustomColorTuple(
    #        (C_soft_background, C_default_background),
    #        screenState.cursesColors)
    #    table.attron(curses.color_pair(frame_legend) | curses.A_BOLD)

    #    table.addstr(row, 0, u'\u2584' * (x_tabSize))
    #    table.addstr(row + 2, 0, u'\u2580' * (x_tabSize))
    #    row += 1
    #    table.attron(curses.color_pair(P_soft))
    #    table.addstr(row, 0, ' ' * (x_tabSize))
    #    if multipleSelection:
    #        table.addstr(row, 0, u' \u25A1 /\u25A0')
    #    else:
    #        table.addstr(row, 0, ' ')
    #    for idx, leg_item in enumerate(data_table_legend):
    #        table.addstr(row, x_colStart[idx], str(leg_item))
    #    if row_height == 2:
    #        table_color_pairs.reverse()  # to begin always with the soft color
    #        table_bk_colors.reverse()  # to begin always with the soft color
    #        table_alternative_bk_pairs.reverse()  # to begin always with the soft color

    #    # disable bold
    #    table.attroff(curses.A_BOLD)










    ### Data drawing lifecycle
    current_selection_data = None
    row = height_legend

    # Viewport-sliced elements
    sliced_raw_dataTable = dataTable[idx_first_element:idx_last_element]
    sliced_idx_dataTable = range(idx_first_element, idx_last_element)

    # Cast visible rows on-the-fly to ensure max scroll velocity
    sliced_dataTable = cast_table_items_to_string(sliced_raw_dataTable, formatters)

    count = 0
    for data_row, raw_data_row, data_idx in zip(sliced_dataTable, sliced_raw_dataTable, sliced_idx_dataTable):
        C_custom_bk = table_bk_colors[count % 2]
        P_current_attron = curses.color_pair(table_color_pairs[count % 2])
        P_current_bg = curses.color_pair(table_alternative_bk_pairs[count % 2])

        if data_idx == select and tab_scope_is_active:
            P_current_attron = curses.color_pair(P_select)
            scope_exec_args.append(data_table_keys[data_idx] if data_table_keys else None)
            current_selection_data = raw_data_row
        elif data_idx == select:
            current_selection_data = raw_data_row

        table.attron(P_current_attron)

        # Draw empty spacing background using the custom heights logic
        text_double_space(
            table, UIgraph.Point(0, row), ' ' * x_tabSize,
            P_current_attron, P_current_bg,
            0, row_height
        )

        # Draw selection indicators if multipleSelection is active
        if multipleSelection:
            # Safely check selection list context
            if data_idx in scope.data.get("idx_selected", []):
                P_current_attron = curses.color_pair(P_selected)
                C_custom_bk = screenState.colors["chia_green"]
                table.attron(P_current_attron)
                P_sel_bg = curses.color_pair(table_color_pairs[not count % 2])
                text_double_space(
                    table, UIgraph.Point(0, row), ' ' * x_tabSize,
                    P_current_attron, P_sel_bg,
                    0, row_height
                )
                text_double_space(
                    table, UIgraph.Point(1, row), u' \u25A1',
                    P_current_attron, P_current_bg,
                    0, row_height
                )
            else:
                text_double_space(
                    table, UIgraph.Point(1, row), u' \u25A1',
                    P_current_attron, P_current_bg,
                    0, row_height
                )

        # Draw row strings column-by-column
        for i_col, col_val in enumerate(data_row):
            text_color = data_table_color[data_idx][i_col] if data_idx < len(data_table_color) else None
            P_mod_attron = P_current_attron
            
            if text_color is not None and (data_idx != select or not tab_scope_is_active):
                text_c_pair = UIgraph.addCustomColorTuple(
                    (text_color, C_custom_bk),
                    screenState.cursesColors
                )
                P_mod_attron = curses.color_pair(text_c_pair)
                table.attron(P_mod_attron)

            # Safeguard text overflow limits
            max_str_length = max_str_len_columns[i_col] - 2
            col_str = str(col_val)
            if len(col_str) > max_str_length:
                if max_str_length > 10:
                    col_str = col_str[:max_str_length - 10] + "<...>" + col_str[-5:]
                elif max_str_length > 4:
                    col_str = col_str[:max_str_length - 4] + "<...>"
                else:
                    col_str = "." * max_str_length

            text_double_space(
                table, UIgraph.Point(x_colStart[i_col], row), col_str,
                P_mod_attron, P_current_bg,
                0, row_height
            )
            table.attron(P_current_attron)

        row += row_height
        count += 1

    ### Draw lateral position scrollbar
    steps = total_item_count - visible_item_count
    if steps > 0:
        bar_dim = max(visible_row_count - steps, 1)
        bar_pos = (original_idx_first_element * min(steps, visible_row_count - 1)) // steps

        bar_row = height_legend
        table.attron(curses.color_pair(P_soft))
        for i in range(visible_row_count):
            if i == bar_pos:
                table.attron(curses.color_pair(P_dark))
            elif i == (bar_pos + bar_dim):
                table.attron(curses.color_pair(P_soft))
            table.addstr(bar_row + i, max_table_width - 1, u'\u2588')

    ### Render low margin background filler
    row += 1
    table.attron(curses.color_pair(P_soft_bg) | curses.A_BOLD)
    while row <= (y_tabSize - height_low_bar):
        try:
            table.addstr(row, 0, u'\u2571' * x_tabSize)
        except curses.error:
            pass
        row += 1
    table.attroff(curses.A_BOLD)

    ### Manage Clipboard Action Hook if active
    copy_scope = screenState.scopes.get('copy')
    if (keyboardState.yank and tab_scope_is_active) or (scope.selected() and screenState.activeScope == copy_scope):
        def copy_action():
            create_copy_banner(copy_win, screenState, scope, current_selection_data, False)
        screenState.pending_action.append([1, copy_action])

    return scope


###################################33#########################3
###################################33#########################3
###################################33#########################3
###################################33#########################3
#
#import random
#xx = 25
#yy = 15
#ll = []
#selectable = 25
#for i in range(selectable):
#    x = random.randint(0,xx - 1)
#    y = random.randint(0,yy - 1)
#    ll.append([x,y])
#
## sort
#from collections import defaultdict
#sorted_Y = defaultdict(list)
#for i in ll:
#    sorted_Y[i[1]].append(i)
#
#for key in sorted_Y.keys():
#    sorted_Y[key] = sorted(sorted_Y[key])
#selector = []
#for key in sorted(sorted_Y.keys()):
#    selector.append(sorted_Y[key])
#
#############################################################
#############################################################
#############################################################
#############################################################


def create_selector(stdscr, screenState: ScreenState, parent_scope: Scope, name: str,
                    point: UIgraph.Point):
    """A real button... """

    name_str = name
    name = f"{parent_scope.id}_{name}"

    if name not in screenState.scopes:
        scope = Scope(name, parent_scope.screen, screenState)
        scope.parent_scope = parent_scope
        scope.main_scope = parent_scope
        scope.base_point = point
        parent_scope.sub_scopes[name] = scope
        scope.exec = ScopeActions.activate_scope

    scope: Scope = screenState.scopes[name]
    scope.set_visible()  # also back in the parent's sub scopes after a frame hidden
    scope_exec_args = [screenState]

    if scope is screenState.activeScope:
        scope.update()
        screenState.scope_exec_args = scope_exec_args

    sy = scope.cursor % len(selector)
    sx = scope.cursor_x

    row = selector[sy]
    col = row[sx % len(row)]

    sy = sy % len(ll)
    mm = []
    for key in sorted(sorted_Y.keys()):
        for it in sorted_Y[key]:
            mm.append(it)

    pos = point
    for x in range(xx):
        for y in range(yy):
            stdscr.addstr(pos.y + y, pos.x + x, 'A')

    P_sel = screenState.colorPairs['win_selected']
    for n, i in enumerate(ll):
        if i == col:  # n == sy:
            stdscr.addstr(pos.y + i[1], pos.x + i[0], u'\u2588', curses.color_pair(P_sel))
        else:
            stdscr.addstr(pos.y + i[1], pos.x + i[0], u'\u2588')
    if scope.selected():
        stdscr.addstr(pos.y + yy, pos.x, u'\u2588' * xx, curses.color_pair(P_sel))





def create_button(stdscr, screenState: ScreenState, parent_scope: Scope, name: str,
                  point: UIgraph.Point, custom_scope_function=None, button_type: str = None,
                  C_background=None, C_text=None, C_button=None, C_selection=None):
    """A real button... """

    name_str = name
    name = f"{parent_scope.id}_{name}"

    if name not in screenState.scopes:
        scope = Scope(name, parent_scope.screen, screenState)
        scope.parent_scope = parent_scope
        scope.main_scope = parent_scope
        parent_scope.sub_scopes[name] = scope
        scope.exec = custom_scope_function

    scope: Scope = screenState.scopes[name]
    scope.set_visible()  # also back in the parent's sub scopes after a frame hidden
    scope.base_point = point + UIgraph.Point(0,1)  # move base point to the text
    scope_exec_args = [screenState]

    if scope is screenState.activeScope:
        scope.update()
        screenState.scope_exec_args = scope_exec_args

    pos_x = point.x
    pos_y = point.y

    #button symbol
    # u'\u25a0 \u25a1 \u25a8' chekcboxes
    symbol_true = ''
    symbol_false = symbol_true
    match button_type:
        case 'boolean':
            symbol_true = u' \u25a0 '
            symbol_false = u' \u25a1 '
        case 'execution':
            symbol_true = u' > '  # \u02c3 \u21f0 \u2794 \u279c \u27a0 \u27a1 \u27ad '
            symbol_false = symbol_true

    but = name_str
    space = 2
    length = len(but) + space * 2 + max(len(symbol_true), len(symbol_false))

    #### colors setup #####
    if C_background is not None and C_button is not None and C_text is not None:
        text_color_background = UIgraph.customColors_findByValue(screenState.cursesColors, C_button)
        text_color = UIgraph.customColors_findByValue(screenState.cursesColors, C_text)
        C_default_background = UIgraph.customColors_findByValue(screenState.cursesColors, C_background)
        C_default_selected = UIgraph.customColors_findByValue(screenState.cursesColors, C_selection)
    else:
        text_color_pair = UIgraph.customColorsPairs_findByValue(
            screenState.cursesColors,
            screenState.colorPairs['xch'])
        text_color_background = text_color_pair[1]
        text_color = text_color_pair[0]
        if button_type == 'boolean':
            text_color = text_color_background
            text_color_background = UIgraph.customColors_findByValue(
                screenState.cursesColors,
                # screenState.colors['mini_block'])
                # screenState.colors['dark_gray'])
                # screenState.colors['light_green'])
                screenState.colors['dark_green'])

        C_default_background = UIgraph.customColors_findByValue(
            screenState.cursesColors,
            screenState.colors["background"])
        C_default_selected = UIgraph.customColors_findByValue(
            screenState.cursesColors,
            screenState.colors["gray"])



    # make the color calculated here as default colors
    if button_type == 'boolean':
        text_color_background_clear = tuple(max(1, min(256, int(i * 1.35))) for i in text_color_background)
        text_color_background_dark = text_color_background
    else:
        text_color_background_clear = tuple(max(1, min(256, int(i * 1.2))) for i in text_color_background)
        text_color_background_dark = tuple(max(1, min(256, int(i * 0.8))) for i in text_color_background)

    UIgraph.addCustomColor(
        text_color_background_clear,
        screenState.cursesColors)
    UIgraph.addCustomColor(
        text_color_background_dark,
        screenState.cursesColors)

    frame_cp_clear = UIgraph.addCustomColorTuple(
        (text_color_background_clear, C_default_background),
        screenState.cursesColors
    )
    frame_cp_dark = UIgraph.addCustomColorTuple(
        (text_color_background_dark, C_default_background),
        screenState.cursesColors
    )
    frame_cp_cl = UIgraph.addCustomColorTuple(
        (text_color_background_dark, text_color_background_clear),
        screenState.cursesColors
    )
    frame_cp_std = UIgraph.addCustomColorTuple(
        (text_color_background, C_default_background),
        screenState.cursesColors
    )
    text_dark = UIgraph.addCustomColorTuple(
        (text_color, text_color_background_dark),
        screenState.cursesColors
    )
    text_clear = UIgraph.addCustomColorTuple(
        (text_color, text_color_background_clear),
        screenState.cursesColors
    )
    frame_selected = UIgraph.addCustomColorTuple(
        (text_color_background_clear, C_default_selected),
        screenState.cursesColors
    )
    frame_selected_2 = UIgraph.addCustomColorTuple(
        (text_color_background_dark, C_default_selected),
        screenState.cursesColors
    )
    frame_selected_backgroung = UIgraph.addCustomColorTuple(
        (C_default_selected, C_default_background),
        screenState.cursesColors
    )
    #### END colors setup #####

    if scope.bool:
        # upper row
        stdscr.addstr(pos_y, pos_x, u'\u2584' * (length + 1),
                      curses.color_pair(frame_cp_dark))

        # text
        x = pos_x
        stdscr.addstr(pos_y + 1, x, u'\u2588',
                      curses.color_pair(frame_cp_dark) | curses.A_BOLD)
        x += 1
        stdscr.addstr(pos_y + 1, x, u'\u2588' * space,
                      curses.color_pair(frame_cp_dark) | curses.A_BOLD)
        x += space
        stdscr.addstr(pos_y + 1, x, f"{but}{symbol_true}",
                      curses.color_pair(text_dark) | curses.A_BOLD)
        x += length - 2 * space
        stdscr.addstr(pos_y + 1, x, u'\u2588' * space,
                      curses.color_pair(frame_cp_dark) | curses.A_BOLD)

        # lower row
        stdscr.addstr(pos_y + 2, pos_x + 0, u'\u2580' * (length + 1),
                      curses.color_pair(frame_cp_dark))
        frame_selected = UIgraph.addCustomColorTuple(
            (text_color_background_dark, C_default_selected),
            screenState.cursesColors
        )

    else:
        # upper row
        stdscr.addstr(pos_y, pos_x, u'\u2584' * (length + 1),
                      curses.color_pair(frame_cp_dark))
        # text
        x = pos_x
        stdscr.addstr(pos_y + 1, x, u'\u2588',
                      curses.color_pair(frame_cp_dark) | curses.A_BOLD)
        x += 1
        stdscr.addstr(pos_y + 1, x, u'\u2588' * space,
                      curses.color_pair(frame_cp_clear) | curses.A_BOLD)
        x += space
        stdscr.addstr(pos_y + 1, x, f"{but}{symbol_false}",
                      curses.color_pair(text_clear) | curses.A_BOLD)
        x += length - 2 * space
        stdscr.addstr(pos_y + 1, x, u'\u2588' * space,
                      curses.color_pair(frame_cp_clear) | curses.A_BOLD)
        # lower row
        stdscr.addstr(pos_y + 2, pos_x + 0, u'\u2580',
                      curses.color_pair(frame_cp_dark))
        stdscr.addstr(pos_y + 2, pos_x + 1, u'\u2580' * (length - 0),
                      curses.color_pair(frame_cp_clear))

        frame_selected = UIgraph.addCustomColorTuple(
            (text_color_background_clear, C_default_selected),
            screenState.cursesColors
        )

    # selection
    if scope.selected():
        stdscr.addstr(pos_y + 2, pos_x, u'\u2580',
                      curses.color_pair(frame_selected_2))
        stdscr.addstr(pos_y + 2, pos_x + 1, u'\u2580' * (length - 0),
                      curses.color_pair(frame_selected))
        x = pos_x + length + 1
        stdscr.addstr(pos_y + 0, x, u'\u2596',
                      curses.color_pair(frame_selected_backgroung))
        stdscr.addstr(pos_y + 1, x, u'\u258c',
                      curses.color_pair(frame_selected_backgroung))
        stdscr.addstr(pos_y + 2, x, u'\u258c',
                      curses.color_pair(frame_selected_backgroung))

    return scope


# i think we can delete it.
def read_bool_button(stdscr, screenState, main_scope, name):
    "Read the bool value of the button called by name"
    name = f"{main_scope.id}_{name}"
    return screenState.scopes[name].bool


def normalize_menu(menu_list: List, scope: Scope, max_size: int) -> Tuple[List[str], int]:
    """Recreate the menu so that it stay in the limit of a max number"""

    len_menu = len(menu_list)
    selected = scope.cursor
    #global DEBUG_OBJ
    #DEBUG_OBJ.text = f"cursor: {scope.cursor} "

    #if selected >= len_menu:
    #    selected = len_menu - 1
    #    scope.cursor = selected

    if len_menu > max_size:
        if 'first_idx' not in scope.data:
            scope.data['first_idx'] = 0

        first_idx = scope.data['first_idx']
        last_idx = first_idx + max_size
        #    DEBUG_OBJ.text += (f"first_idx: {first_idx} "
        #                       f"last_idx: {last_idx} "
        #                       f"sel_orig: {selected} "
        #                       )
        # the window follows the selection in one step (e.g. from the last item to the first)
        if selected >= last_idx:
            first_idx = selected - max_size + 1
            last_idx = first_idx + max_size
        elif selected < first_idx:
            first_idx = selected
            last_idx = first_idx + max_size
        if last_idx > len_menu:
            # more rows than before (a bigger terminal): the last items at the bottom
            first_idx = len_menu - max_size
        scope.data['first_idx'] = first_idx
        menu_list = menu_list[first_idx:last_idx]
        selected = selected - first_idx

    return menu_list, selected


def normalize_menu_centered(menu_list: List, scope: Scope, max_up: int,
                            max_down: int) -> Tuple[List[str], int, int]:
    """Recreate the menu so that it stay in the limit and the selected element
    stay stationary"""

    len_menu = len(menu_list)
    selected = scope.cursor

    # max menu dimension
    menu_up = selected
    menu_down = len(menu_list) - selected - 1

    # renamej
    for i, m in enumerate(menu_list):
        menu_list[i] = f"{i} - {menu_list[i]}"

    first_y_point = min(menu_up, max_up)
    normalize = False
    first_idx = 0
    if menu_up > max_up:
        first_idx = menu_up - max_up
        normalize = True

    last_idx = len(menu_list)
    if menu_down > max_down:
        last_idx = first_y_point + max_down + 1
        normalize = True


    if normalize:
        menu_list = menu_list[first_idx:last_idx]
        selected = selected - first_idx
        #global DEBUG_OBJ
        #DEBUG_OBJ.text = f"menu: {menu_list}"

    return menu_list, selected, first_y_point


def menu_static(stdscr, menu: str, scope: Scope, point: UIgraph.Point,
                color_pair, color_pair_sel):
    """Create a menu at given coordinate. Point[y,x]"""

    winDim = stdscr.getmaxyx()
    selection = scope.cursor

    for i, item in enumerate(menu):
        if selection == i:
            stdscr.attron(curses.color_pair(color_pair_sel) | curses.A_BOLD)
        else:
            stdscr.attron(curses.color_pair(color_pair) | curses.A_BOLD)
        stdscr.addstr(point.y + i, point.x, str(item))


### TODO: rename to menu_select_stationary!
def menu_select(stdscr, menu: str, scope: Scope, point: UIgraph.Point,
                color_pair, color_pair_sel):
    """Create a menu at given coordinate. Point[y,x]"""

    winDim = stdscr.getmaxyx()

    # max screen dim
    max_up = point.y
    max_down = winDim[0] - point.y - 3  # -3 to take in account the displacement of the text
    # max menu dimension
    #menuUp = selected
    #menuDown = len(menu) - selected - 1

    #global DEBUG_OBJ
    #DEBUG_OBJ.text = f' selection {selected} maxUp: {maxUp} maxDown: {maxDown}'
    #DEBUG_OBJ.text += f' menuUP: {menuUp} menuDown: {menuDown}'
    #maxUp = min(maxUp, menuUp)
    #maxDown = min(maxDown, menuDown)

    #max_dim_menu = maxUp + maxDown + 1

    menu, selection, first_y_point = normalize_menu_centered(menu, scope, max_up, max_down)
    # DEBUG_OBJ.text += f' after min() maxUp: {maxUp} maxDwon: {maxDown}'


    for i, item in enumerate(menu):
        if selection == i:
            stdscr.attron(curses.color_pair(color_pair_sel) | curses.A_BOLD)
        else:
            stdscr.attron(curses.color_pair(color_pair) | curses.A_BOLD)
        stdscr.addstr(point.y + i - first_y_point + 1, point.x + 35, str(item))


def button_menu_open(scope: Scope, screenState: ScreenState, *args):
    """exec of create_button_menu: open the list, remember the value to go back to on esc"""
    scope.data['cursor_open'] = scope.cursor
    screenState.activeScope = scope
    return scope


def button_menu_cancel(scope: Scope, screenState: ScreenState, *args):
    """esc in create_button_menu: close the list, the value it had when it opened"""
    scope.cursor = scope.data.get('cursor_open', scope.cursor)
    return ScopeActions.exit_scope(scope, screenState)


def create_button_menu(stdscr, screenState: ScreenState, parent_scope: Scope,
                       name: str, menu: List[str], point: UIgraph.Point, only_init: bool = False,
                       custom_scope_function=None, value_width: int = None, C_background=None):
    """A drop-down button: it shows "name: value", the value is menu[scope.cursor].
    Enter opens the list over the button, the value in its place and the others above and
    under it; ↑↓ choose, enter keeps the value (custom_scope_function, default: back to the
    parent scope), esc puts back the value the list had when it opened.
    only_init: create the scope and return it without drawing; call it again at the end of
    the screen, so the open list is drawn over the rest.
    value_width: the value is padded to it, so the button keeps its size.
    The button is 3 rows from point; with the selection line, len(name) + 2 + value + 7
    columns.
    C_background: the color under the button (default: the screen background), e.g. a panel"""

    name_str = name
    name = f"{parent_scope.id}_{name}"

    if name not in screenState.scopes:
        scope = Scope(name, parent_scope.screen, screenState)
        scope.parent_scope = parent_scope
        scope.main_scope = parent_scope
        scope.exec = button_menu_open
        scope.cursor = 0
        parent_scope.sub_scopes[name] = scope

        scope.exec_own = custom_scope_function or ScopeActions.exit_scope
        scope.exec_esc = button_menu_cancel

    scope = screenState.scopes[name]
    scope.set_visible()
    scope.base_point = point + UIgraph.Point(0, 1)  # the text row, like create_button
    scope.cursor = max(0, min(scope.cursor, len(menu) - 1))
    scope_is_active = False
    scope_exec_args = [screenState]

    # in case the button needs to be rendered later
    if only_init:
        return scope

    if scope is screenState.activeScope:
        scope.update_no_sub(len(menu), False)
        screenState.scope_exec_args = scope_exec_args
        screenState.footer_text += "| choose=↑↓ keep=enter cancel=esc "
        scope_is_active = True

    pos_x = point.x
    pos_y = point.y

    prefix = name_str
    value = str(menu[scope.cursor])
    menu_selection = f"{prefix}: {value:<{value_width or len(value)}}"
    space = 2
    length = len(menu_selection) + space * 2

    #### colors setup #####
    text_color_pair = UIgraph.customColorsPairs_findByValue(
        screenState.cursesColors,
        screenState.colorPairs['xch'])
    text_color_background = text_color_pair[1]
    text_color = text_color_pair[0]
    default_background = UIgraph.customColors_findByValue(
        screenState.cursesColors,
        C_background if C_background is not None else screenState.colors["background"])
    default_selected = UIgraph.customColors_findByValue(
        screenState.cursesColors,
        screenState.colors["gray"])  # the selection line of the buttons (create_button)
    # make the color calculated here as default colors
    text_color_background_clear = tuple(int(i * 1.2) for i in text_color_background)
    text_color_background_dark = tuple(int(i * 0.8) for i in text_color_background)

    UIgraph.addCustomColor(
        text_color_background_clear,
        screenState.cursesColors)
    UIgraph.addCustomColor(
        text_color_background_dark,
        screenState.cursesColors)

    frame_cp_clear = UIgraph.addCustomColorTuple(
        (text_color_background_clear, default_background),
        screenState.cursesColors
    )
    frame_cp_dark = UIgraph.addCustomColorTuple(
        (text_color_background_dark, default_background),
        screenState.cursesColors
    )
    frame_cp_cl = UIgraph.addCustomColorTuple(
        (text_color_background_dark, text_color_background_clear),
        screenState.cursesColors
    )
    frame_cp_std = UIgraph.addCustomColorTuple(
        (text_color_background, default_background),
        screenState.cursesColors
    )
    text_dark = UIgraph.addCustomColorTuple(
        (text_color, text_color_background_dark),
        screenState.cursesColors
    )
    text_clear = UIgraph.addCustomColorTuple(
        (text_color, text_color_background_clear),
        screenState.cursesColors
    )
    frame_selected = UIgraph.addCustomColorTuple(
        (text_color_background_clear, default_selected),
        screenState.cursesColors
    )
    frame_selected_2 = UIgraph.addCustomColorTuple(
        (text_color_background_dark, default_selected),
        screenState.cursesColors
    )
    frame_selected_backgroung = UIgraph.addCustomColorTuple(
        (default_selected, default_background),
        screenState.cursesColors
    )
    #### END colors setup #####

    #if scope.bool:
    if scope_is_active:
        # upper row
        stdscr.addstr(pos_y, pos_x, u'\u2584' * (length + 2),
                      curses.color_pair(frame_cp_dark))

        # text
        x = pos_x
        stdscr.addstr(pos_y + 1, x, u'\u2588',
                      curses.color_pair(frame_cp_dark) | curses.A_BOLD)
        x += 1
        stdscr.addstr(pos_y + 1, x, u'\u2588' * space,
                      curses.color_pair(frame_cp_dark) | curses.A_BOLD)
        x += space
        stdscr.addstr(pos_y + 1, x, f"{menu_selection}",
                      curses.color_pair(text_dark) | curses.A_BOLD)
        x += length - 2 * space
        stdscr.addstr(pos_y + 1, x, u'\u2588' * space,
                      curses.color_pair(frame_cp_dark) | curses.A_BOLD)
        x += space
        stdscr.addstr(pos_y + 1, x, u'\u2588',
                      curses.color_pair(frame_cp_dark) | curses.A_BOLD)

        # lower row
        stdscr.addstr(pos_y + 2, pos_x + 0, u'\u2580' * (length + 2),
                      curses.color_pair(frame_cp_dark))

        # change color for the selection drawing
        frame_selected = UIgraph.addCustomColorTuple(
            (text_color_background_dark, default_selected),
            screenState.cursesColors
        )


    else:
        # upper row
        stdscr.addstr(pos_y, pos_x, u'\u2584' * (length + 2),
                      curses.color_pair(frame_cp_dark))
        # text
        x = pos_x
        stdscr.addstr(pos_y + 1, x, u'\u2588',
                      curses.color_pair(frame_cp_dark) | curses.A_BOLD)
        x += 1
        stdscr.addstr(pos_y + 1, x, u'\u2588' * space,
                      curses.color_pair(frame_cp_clear) | curses.A_BOLD)
        x += space
        stdscr.addstr(pos_y + 1, x, f"{menu_selection}",
                      curses.color_pair(text_clear) | curses.A_BOLD)
        x += length - 2 * space
        stdscr.addstr(pos_y + 1, x, u'\u2588' * space,
                      curses.color_pair(frame_cp_clear) | curses.A_BOLD)
        x += 2
        stdscr.addstr(pos_y + 1, x, u'\u2588',
                      curses.color_pair(frame_cp_dark) | curses.A_BOLD)
        # lower row
        stdscr.addstr(pos_y + 2, pos_x + 0, u'\u2580',
                      curses.color_pair(frame_cp_dark))
        stdscr.addstr(pos_y + 2, pos_x + 1, u'\u2580' * (length - 0),
                      curses.color_pair(frame_cp_clear))
        stdscr.addstr(pos_y + 2, pos_x + length + 1, u'\u2580',
                      curses.color_pair(frame_cp_dark))

        # change color for the selection drawing
        frame_selected = UIgraph.addCustomColorTuple(
            (text_color_background_clear, default_selected),
            screenState.cursesColors
        )

    # selection
    if scope.selected():
        stdscr.addstr(pos_y + 2, pos_x, u'\u2580',
                      curses.color_pair(frame_selected_2))
        stdscr.addstr(pos_y + 2, pos_x + 1, u'\u2580' * (length + 0),
                      curses.color_pair(frame_selected))
        stdscr.addstr(pos_y + 2, pos_x + length + 1, u'\u2580',
                      curses.color_pair(frame_selected_2))
        x = pos_x + length + 2
        stdscr.addstr(pos_y + 0, x, u'\u2596',
                      curses.color_pair(frame_selected_backgroung))
        stdscr.addstr(pos_y + 1, x, u'\u258c',
                      curses.color_pair(frame_selected_backgroung))
        stdscr.addstr(pos_y + 2, x, u'\u258c',
                      curses.color_pair(frame_selected_backgroung))

    if scope_is_active:
        # the open list: the chosen value stays on the text row of the button, the values
        # before it go up and the ones after go down, as far as the window lets them
        win_h, win_w = stdscr.getmaxyx()
        text_row = pos_y + 1
        x_list = pos_x + 1 + space + len(prefix) + 1  # one column before the value
        item_width = max(value_width or 0, max(len(str(m)) for m in menu))
        item_text = item_width + 2
        if x_list + item_text >= win_w:
            item_text = max(0, win_w - x_list - 1)
        list_item = text_dark
        list_selected = UIgraph.addCustomColorTuple(
            (default_background, default_selected),
            screenState.cursesColors
        )
        first = max(0, scope.cursor - text_row)
        last = min(len(menu), scope.cursor + win_h - 1 - text_row)
        for i in range(first, last):
            color = list_selected if i == scope.cursor else list_item
            text = f" {str(menu[i]):<{item_width}} "[:item_text]
            stdscr.addstr(text_row + i - scope.cursor, x_list, text,
                          curses.color_pair(color) | curses.A_BOLD)

    return scope


def draw_rect(stdscr, point: UIgraph.Point, dim: UIgraph.Point, P_color):
    """Draw a rectangle"""

    dim_x = dim.x
    dim_y = dim.y

    # set colors
    stdscr.attron(curses.color_pair(P_color))
    for i in range(dim.y):
        stdscr.addstr(point.y + i, point.x, u'\u2588' * dim.x)



# The color of a block on the band by its fullness: a ramp from the empty block (also the color of
# the blocks without transactions) to the full block, in BLOCK_FULLNESS_STEPS steps. The block
# colors screen shows the palettes and sets the one of the band (EXPLORING: UI tests,
# internal/ui-tests.md), saved in the settings (CONF.SETTINGS_FILE)
BLOCK_FULLNESS_STEPS = 6  # 0%, 20%, ... 100%: few colors, curses has about 240 free
BLOCK_FULLNESS_DEFAULT = 'light mint'
BLOCK_FULLNESS_SETTING = 'block_band_palette'
BLOCK_FULLNESS_PALETTES = COLORS.BLOCK_FULLNESS_PALETTES  # the colors are in COLORStiller, block band
BLOCK_FULLNESS_SAMPLE = [None, 0, None, 0.08, 0.2, None, 0.35, 0.5, None, 0.65, 0.8, 1.0]  # None: no transactions
BLOCK_BAND_PAIRS = {}  # rgb color -> curses pair of the band's blocks
BLOCK_BAND_RAMP = []
MEMPOOL_BAND_RAMP = []  # the mempool blocks: COLORS.MEMPOOL_FULLNESS in BLOCK_FULLNESS_STEPS steps


def block_fullness_step(cost: int, steps: int = BLOCK_FULLNESS_STEPS) -> int:
    """Step of the ramp for a block cost: 0 only for an empty block, so a block with a few
    transactions does not look like an empty one"""
    fullness = min(max(cost or 0, 0) / BLOCK_MAX_COST, 1)
    if fullness == 0:
        return 0
    return max(1, round(fullness * (steps - 1)))


def block_band_palette() -> str:
    """The name of the palette of the band: the one saved, if it is still in the list"""
    name = CONF.load_setting(BLOCK_FULLNESS_SETTING, BLOCK_FULLNESS_DEFAULT)
    return name if name in dict(BLOCK_FULLNESS_PALETTES) else BLOCK_FULLNESS_DEFAULT


def set_block_band_palette(name: str):
    """Use the palette name on the band from the next frame, and save it"""
    CONF.save_setting(BLOCK_FULLNESS_SETTING, name)
    BLOCK_BAND_RAMP.clear()


def block_band_pair(screenState: ScreenState, cost):
    """Pair of a block on the band: by its fullness, the first color for cost None (no transactions)"""
    if not BLOCK_BAND_RAMP:
        BLOCK_BAND_RAMP.extend(HEAT.make_ramp(dict(BLOCK_FULLNESS_PALETTES)[block_band_palette()],
                                              BLOCK_FULLNESS_STEPS))
    color = BLOCK_BAND_RAMP[0 if cost is None else block_fullness_step(cost)]
    return heatmap_pair_fg(screenState, BLOCK_BAND_PAIRS, color)


def mempool_band_pair(screenState: ScreenState, cost):
    """Pair of a projected mempool block on the band: by its fullness, light azure (empty, or
    cost None) to dark azure (full), in the steps of the blocks"""
    if not MEMPOOL_BAND_RAMP:
        MEMPOOL_BAND_RAMP.extend(HEAT.make_ramp(COLORS.MEMPOOL_FULLNESS, BLOCK_FULLNESS_STEPS))
    color = MEMPOOL_BAND_RAMP[0 if cost is None else block_fullness_step(cost)]
    return heatmap_pair_fg(screenState, BLOCK_BAND_PAIRS, color)


BLOCK_BAND_ROWS = 10  # rows of the band: the height, 4 lines in each tx block, the time ago
BLOCK_BAND_COMPACT_ROWS = 3  # the compact band, on small terminals: the blocks, then one line with
                             # what the full band writes in the selected block
BLOCK_BAND_COMPACT_BLOCK_ROWS = 2  # its blocks: a tx block 2 rows × 4 columns with its fullness,
                                   # a block without transactions 1 row × 2 columns


def band_fullness_text(cost) -> str:
    """The fullness of a block in the compact band, in 4 columns: 0% to 100%"""
    return f"{min(round(max(cost or 0, 0) / BLOCK_MAX_COST * 100), 100)}%"


def band_used_text(cost) -> str:
    """The fullness of a block as the full band writes it: used: 94.9%"""
    return f"{truncate((cost or 0) / BLOCK_MAX_COST * 100, 2):.3g}%"


def band_block_info(block) -> str:
    """The line under the compact band for the selected block: what the full band writes in it"""
    gap = ' ' * 3
    if block is None:
        return 'no data...'
    parts = [f"{block.height:_}"]
    if block.is_transaction_block:
        parts += [f"sp: {block.signage_point_index}", f"fee: {human_mojo(block.fees)}",
                  f"cost: {human_int(block.cost)}", f"used: {band_used_text(block.cost)}"]
    else:
        parts.append(f"sp: {block.signage_point_index}")
    if block.timestamp:
        parts.append(time_ago(datetime.fromtimestamp(block.timestamp)))
    return gap.join(parts)


def band_compact_item(win, point: UIgraph.Point, dim: UIgraph.Point, P_item, text: str, selected: bool, P_selected):
    """One item of the compact band, on its bottom rows: the selected one is white (color only, rule 13)"""
    P = P_selected if selected else P_item
    p = point + UIgraph.Point(0, BLOCK_BAND_COMPACT_BLOCK_ROWS - dim.y)
    draw_rect(win, p, dim, P)
    if text:
        create_text(win, p + UIgraph.Point(0, dim.y - 1), text, P, True, inv_color=True)


def create_block_band(stdscr,
                      keyboardState: KeyboardState,
                      screenState: ScreenState,
                      parent_scope: Scope,
                      name: str,
                      position: UIgraph.Point,
                      size: UIgraph.Point,
                      mempool_blocks: list[WDB.MempoolBlock],
                      blocks_loader: WDB.DataChunkLoader,
                      current_peak: int,
                      node_synced: bool):
    """Block band navigator mempool.space style...
    The selection is parent_scope.cursor_x: the keyboard and the go to block prompt move it.
    With size.y below BLOCK_BAND_ROWS it is the compact band (BLOCK_BAND_COMPACT_ROWS)."""
    compact = size.y < BLOCK_BAND_ROWS
    base_point = UIgraph.Point(0, 0) if compact else UIgraph.Point(1, 1)

    # the band has a fixed name to reference the scope from other threads

    # precalc indexes of mempool, separator
    # TODO if syncing remove the mempool block
    mempool_blocks_count = len(mempool_blocks)
    separator = 1
    total_elements_count = current_peak + mempool_blocks_count + separator
    mempool_idx = current_peak + separator + min(mempool_blocks_count, 1)

    if name not in screenState.scopes:
        scope = Scope(name, parent_scope.screen, screenState)
        scope.parent_scope = parent_scope
        scope.main_scope = parent_scope
        #scope.exec = ScopeActions.activate_scope
        scope.exec = ScopeActions.activate_scope_next_sibling
        parent_scope.cursor_x = current_peak + separator  # separator default selection
        parent_scope.sub_scopes[name] = scope
        scope.visible = True

        ## TODO; activate next scope
        scope.exec_own = ScopeActions.activate_scope_next_sibling

        scope.data["idx_last_item"] = current_peak + separator + min(mempool_blocks_count, 2)  # show max 2 mempool block by default
        scope.data["last_peak"] = current_peak
        scope.data["on_peak"] = True

    scope: Scope = screenState.scopes[name]
    screenState.block_band_name = name
    scope.set_visible()  # selectable: the screen decides what the arrows do

    ### keyboard
    screenState.footer_text += "| go to peak=home or 0"
    if keyboardState.home:
        parent_scope.cursor_x = current_peak + separator
        scope.data["idx_last_item"] = current_peak + separator + min(mempool_blocks_count, 2)  # show max 2 mempool block by default
        blocks_loader.update_offset(current_peak)
        blocks_loader.start_updater_thread()

    #check cursor boundaries
    if parent_scope.cursor_x < -1:
        parent_scope.cursor_x = -1
    elif parent_scope.cursor_x >= total_elements_count:
        parent_scope.cursor_x = total_elements_count

    idx_last_item = scope.data["idx_last_item"]
    last_peak = scope.data["last_peak"]
    selected_idx = parent_scope.cursor_x
    if parent_scope.cursor_x > (last_peak + separator + mempool_blocks_count):
        selected_idx = last_peak + separator + mempool_blocks_count

    # check if the peak is moved
    if current_peak > last_peak:
        scope.data['last_peak'] = current_peak
        delta = current_peak - last_peak

        # move selected block if we are at peak
        if selected_idx == (last_peak + separator):

            delta = current_peak - last_peak
            selected_idx += delta
            parent_scope.cursor_x = selected_idx
            scope.data['on_peak'] = True

            idx_last_item += delta

            blocks_loader.update_offset(selected_idx - separator)
            logging(debug_logger, "DEBUG", "THREAD - start peak one")
            blocks_loader.start_updater_thread()

        elif selected_idx > (last_peak + separator):
            selected_idx += delta
            parent_scope.cursor_x = selected_idx
            scope.data['on_peak'] = True

            blocks_loader.update_offset(selected_idx - separator)
            logging(debug_logger, "DEBUG", "THREAD - on the meme")
            blocks_loader.start_updater_thread()

    # the mempool blocks can be fewer than in the last frame (e.g. a new block took one):
    # keep the selection and the last shown item on an existing one
    idx_last_existing = current_peak + separator + mempool_blocks_count
    if selected_idx > idx_last_existing:
        selected_idx = idx_last_existing
        parent_scope.cursor_x = selected_idx
    idx_last_item = min(idx_last_item, idx_last_existing)

    # if not at peak
    if selected_idx < (last_peak + separator):
        scope.data['on_peak'] = False
        # the loader reads the DB only for a jump of more than one chunk
        if scope.data.get("loader_offset") != selected_idx:
            blocks_loader.update_offset(selected_idx)
            scope.data["loader_offset"] = selected_idx
        loader_idx = selected_idx
    else:
        scope.data['on_peak'] = True
        scope.data["loader_offset"] = None  # leaving the peak moves the loader again
        loader_idx = current_peak

    # load the chunks around the selection (the peak on the peak) when it enters another
    # chunk or a new block arrives; again later if the loader is still busy: e.g. the node
    # state updater starts it at the same time with the old offset
    loader_state = (loader_idx // blocks_loader.chunk_size, current_peak)
    if scope.data.get("loader_state") != loader_state and blocks_loader.start_updater_thread():
        scope.data["loader_state"] = loader_state


    # current_height > show block data
    # current height + 1 > show -s stuffs  (DEFAULT)
    # current height + 2 > 1 memepool block
    # current height + 3 > if it exists, show next memepool block

    # i need a variable to comunicate with the back end to give me the right block
    # maybe it is better to create a feeder function that use the current idx of
    # the selected block

    P_text = screenState.colorPairs["body"]  # use for tx block
    P_block = screenState.colorPairs["block_band"]  # use for tx block
    P_block_mini = block_band_pair(screenState, None)
    P_selected = screenState.colorPairs["win_selected"]
    P_not_selected = screenState.colorPairs["tab_soft_bg"]
    P_separator = screenState.colorPairs["tab_soft_bg"]
    P_btc_text = screenState.colorPairs["btc_text"]
    P_btc_inv = screenState.colorPairs["btc_inv"]

    ### highlight scope if selected
    P_option = P_not_selected
    P_selected_block = P_selected
    P_selected_block_vertical = P_selected

    if scope.selected():
        P_option = P_selected

    stdscr.addstr(position.y + size.y, position.x, u'\u2580' * size.x,
                  curses.color_pair(P_option))
    stdscr.addstr(position.y + size.y, position.x + size.x, u'\u2598',
                  curses.color_pair(P_option))
    for i in range(size.y):
        stdscr.addstr(position.y + i, position.x + size.x, u'\u258c',
                      curses.color_pair(P_option))



    # load blocks
    block_states, first_idx = blocks_loader.get_items_hot_chunks()

    if first_idx == 0:
        first_idx = -1
        if block_states[0]:
            block_states.insert(0, block_states[0].operational_error())


    # calc rectangle block dimension
    name_block_len = len(f'{current_peak}')  # check how big is the block name
    name_block_len = name_block_len + name_block_len // 3 + 2  # add separator and margin
    name_block_len = max(name_block_len, 11)
    rec_dim_x = int(name_block_len + name_block_len % 2)
    rec_dim_y = int(rec_dim_x / 2)
    rec_dim = UIgraph.Point(rec_dim_x, rec_dim_y)
    rec_mini_dim = UIgraph.Point(6, 3)
    block_spacer = 2
    separator_len = 5  # the stripe between the mempool and the peak, with its margin
    if compact:
        rec_dim = UIgraph.Point(4, 2)
        rec_mini_dim = UIgraph.Point(2, 1)
        block_spacer = 1
        separator_len = 3

    # the band is drawn on a pad wider than the band: the last item can go past the edge and
    # it is cut when the pad is copied on stdscr. Copied, not refreshed: a refresh of its own
    # would blank and redraw the band on the terminal every frame, and it would flicker
    pad_size = (size.y, size.x + rec_dim.x + block_spacer + 8)
    if scope.data.get("pad_size") != pad_size:
        scope.data["pad"] = curses.newpad(*pad_size)
        scope.data["pad"].bkgd(' ', curses.color_pair(P_text))
        scope.data["pad_size"] = pad_size
    win_band = scope.data["pad"]
    win_band.erase()

    ##############################################
    ### estimate number of block on the screen
    #############################################
    idx_first_block = idx_last_item - first_idx
    local_peak = current_peak - first_idx
    local_idx_mempool = mempool_idx - first_idx
    items_count = 0
    tot_blocks_lenght = base_point.x

    ##### mempool and separator
    while True:
        local_idx_block = idx_first_block - items_count

        if local_idx_block >= local_idx_mempool:
            block_lenght = rec_dim.x
        elif local_idx_block == local_peak + separator:
            block_lenght = separator_len
        elif local_idx_block < local_peak + separator:
            break

        if size.x < (tot_blocks_lenght + block_lenght + 1):  # 1 is the selection
            break
        else:
            tot_blocks_lenght += block_lenght + block_spacer
            items_count += 1


    ##### blocks
    while True:
        local_idx_block = idx_first_block - items_count
        block = None

        # outside the loaded chunks it stays None. A negative index would read the end of the list
        if 0 <= local_idx_block < len(block_states):
            block: WDB.BlockState = block_states[local_idx_block]

        if block is None or block.is_transaction_block:
            block_lenght = rec_dim.x
        else:
            block_lenght = rec_mini_dim.x

        if size.x < (tot_blocks_lenght + block_lenght + 1):  # 1 is the selection
            break
        else:
            tot_blocks_lenght += block_lenght + block_spacer
            items_count += 1

    ########################## estimation end #######################

    # indexes

    idx_first_item = idx_last_item - items_count   # the last block is the first
    ### recalculate firt and last element
    idx_first_item, idx_last_item, selected_idx_local = recalcultate_first_and_last_element_BAND(selected_idx, idx_last_item, items_count)

    ### update first item
    scope.data["idx_last_item"] = idx_last_item

    # normalize selection to the chunk length
    idx_first_item -= first_idx
    idx_last_item -= first_idx
    selected_idx_local -= first_idx
    mempool_idx -= first_idx
    current_peak_global = current_peak
    current_peak -= first_idx


    current_idx = idx_last_item
    info = ''  # compact: the line under the band, for the selected item
    P_info = P_text  # in the color of the selected item, dark text (the pair reversed, like its %)

    # block blipping
    while current_idx >= mempool_idx:
        if node_synced:
            if base_point.x >= size.x:
                break
            idx_item_mempool = current_idx - mempool_idx
            if compact:
                cost = mempool_blocks[idx_item_mempool].total_cost if mempool_blocks else None
                band_compact_item(win_band, base_point, rec_dim, mempool_band_pair(screenState, cost),
                                  band_fullness_text(cost) if mempool_blocks else '',
                                  current_idx == selected_idx_local, P_selected_block)
                if current_idx == selected_idx_local:
                    P_info = mempool_band_pair(screenState, cost)
                    if mempool_blocks:
                        n_txs = len(mempool_blocks[idx_item_mempool].transactions)
                        info = '   '.join([f"mempool_{idx_item_mempool}", f"txs: {human_int(n_txs)}",
                                           f"cost: {human_int(cost)}", f"used: {band_used_text(cost)}"])
                    else:
                        info = 'mempool_empty'
                base_point += UIgraph.Point(rec_dim.x + block_spacer, 0)
                current_idx -= 1
                continue
            if len(mempool_blocks) > 0:
                mempool_block: WDB.MempoolBlock = mempool_blocks[idx_item_mempool]
                total_cost = mempool_block.total_cost
                P_mempool = mempool_band_pair(screenState, total_cost)

                p = base_point
                create_text(win_band, p, f'mempool_{idx_item_mempool}', P_mempool, True)
                p = p + UIgraph.Point(0, 1)
                draw_rect(win_band, p, rec_dim, P_mempool)
                p = p + UIgraph.Point(0, 1)
                create_text(win_band, p, f'txs: {human_int(len(mempool_block.transactions))}', P_mempool, True, inv_color=True)
                p = p + UIgraph.Point(0, 1)
                create_text(win_band, p, f'cost: {human_int(total_cost)}', P_mempool, True, inv_color=True)
                p = p + UIgraph.Point(0, 1)
                fullness = truncate(total_cost / BLOCK_MAX_COST * 100, 2)
                fullness = f"{fullness:.3g}%"
                create_text(win_band, p, f'used: {fullness}', P_mempool, True, inv_color=True)

            else:
                logging(debug_logger, "DEBUG", f"RAISE Mempool empty: ___")
                p = base_point
                P_mempool = mempool_band_pair(screenState, None)
                create_text(win_band, p, f'mempool_empty', P_mempool, True)
                p = p + UIgraph.Point(0, 1)
                draw_rect(win_band, p, rec_dim, P_mempool)

            if current_idx == selected_idx_local:
                p = base_point
                mem_text = f'mempool_{idx_item_mempool}'
                mem_text = f"{mem_text}{' ' * (rec_dim.x - len(mem_text))}"
                create_text(win_band, p, mem_text, P_selected_block, True, inv_color=True)

                p = p + UIgraph.Point(0, rec_dim.y + 1)
                create_text(win_band, p, ' ' * rec_dim.x, P_selected_block, True, inv_color=True)

                ps = base_point
                for i in range(rec_dim.y + 2):
                    pp = ps + UIgraph.Point(rec_dim.x, i)
                    create_text(win_band, pp, u'\u258c', P_selected_block_vertical, True, inv_color=False)

            base_point += UIgraph.Point(rec_dim.x + 2, 0)

        current_idx -= 1

    if current_idx == current_peak + separator and base_point.x < size.x:
        ##################### band stripe ##############################

        P_option = P_separator
        if current_idx == selected_idx_local:
            P_option = P_selected

        if current_idx == selected_idx_local:
            info = f"peak: {current_peak_global:_}"
            P_info = P_separator
        stripe_margin = 0 if compact else 1
        base_point += UIgraph.Point(stripe_margin, 0)
        for i in range(rec_dim.y if compact else rec_dim.y + 3):
            p = base_point
            if i % 2:
                create_text(win_band, p + UIgraph.Point(0, i), u'\u25E2', P_option, True)
                create_text(win_band, p + UIgraph.Point(1, i), u'\u25E4', P_option, True)
                create_text(win_band, p + UIgraph.Point(2, i), u'\u25E2', P_option, True)
            else:
                create_text(win_band, p + UIgraph.Point(0, i), u'\u25E4', P_option, True)
                create_text(win_band, p + UIgraph.Point(1, i), u'\u25E2', P_option, True)
                create_text(win_band, p + UIgraph.Point(2, i), u'\u25E4', P_option, True)

        base_point += UIgraph.Point(separator_len + block_spacer - stripe_margin, 0)

        current_idx -= 1

    ######### blocks ###############

    count = 0

    while current_idx >= 0:
        if base_point.x >= size.x:
            break

        count += 1
        block = None

        if current_idx < len(block_states):
            block: WDB.BlockState = block_states[current_idx]

        if compact:
            if block is None:
                P_item, dim, text = P_text, rec_dim, ''
            elif block.height == 675317 and selected_idx < 675317:
                P_item, dim, text = P_btc_inv, rec_dim, ''
            elif block.is_transaction_block is True:
                P_item, dim, text = block_band_pair(screenState, block.cost), rec_dim, band_fullness_text(block.cost)
            else:
                P_item, dim, text = P_block_mini, rec_mini_dim, ''
            band_compact_item(win_band, base_point, dim, P_item, text,
                              current_idx == selected_idx_local, P_selected_block)
            if current_idx == selected_idx_local:
                info = band_block_info(block)
                P_info = P_item
            base_point += UIgraph.Point(dim.x + block_spacer, 0)
            current_idx -= 1
            continue

        if block is None:

            p = base_point
            p = p + UIgraph.Point(0, 1)
            draw_rect(win_band, p, rec_dim, P_text)
            p = p + UIgraph.Point(0, 3)
            create_text(win_band, p, f'No data...', P_text, True, inv_color=True)
            p = p + UIgraph.Point(0, 1)
            create_text(win_band, p, f'idx: {current_idx}', P_text, True, inv_color=True)

            p1 = base_point
            P_option = P_text
            if current_idx == selected_idx_local:
                P_option = P_selected_block

                b_height = f'No data...'
                b_height = f"{b_height}{' ' * (rec_dim.x - len(b_height))}"
                create_text(win_band, p1, b_height, P_option, True, inv_color=True)
                p1 += UIgraph.Point(0, rec_dim.y + 1)

                time_passed = f"No data..."
                create_text(win_band, p1, f'{time_passed}', P_option, True, inv_color=True)

                ps = base_point
                for i in range(rec_dim.y + 2):
                    pp = ps + UIgraph.Point(rec_dim.x, i)
                    create_text(win_band, pp, u'\u258c', P_selected_block_vertical, True, inv_color=False)

            base_point += UIgraph.Point(rec_dim.x + 2, 0)

        elif block.height == 675317 and selected_idx < 675317:

            p = base_point
            p = p + UIgraph.Point(0, 1)
            draw_rect(win_band, p, rec_dim, P_btc_inv)

            time_passed = time_ago(datetime.fromtimestamp(block.timestamp))
            p1 = base_point
            P_option = P_btc_text
            if current_idx == selected_idx_local:
                P_option = P_selected_block

                b_height = f'{block.height:_}'
                b_height = f"{b_height}{' ' * (rec_dim.x - len(b_height))}"
                time_passed = f"{time_passed}{' ' * (rec_dim.x - len(time_passed))}"

                create_text(win_band, p1, b_height, P_option, True, inv_color=True)
                p1 += UIgraph.Point(0, rec_dim.y + 1)
                create_text(win_band, p1, f'{time_passed}', P_option, True, inv_color=True)
                ps = base_point
                for i in range(rec_dim.y + 2):
                    pp = ps + UIgraph.Point(rec_dim.x, i)
                    create_text(win_band, pp, u'\u258c', P_selected_block_vertical, True, inv_color=False)
            else:
                b_height = f'{block.height:_}'
                create_text(win_band, p1, b_height, P_option, True)
                p1 += UIgraph.Point(0, rec_dim.y + 1)
                create_text(win_band, p1, f'{time_passed}', P_option, True)

            base_point += UIgraph.Point(rec_dim.x + 2, 0)

        elif block.is_transaction_block is True:
            P_tx = block_band_pair(screenState, block.cost)

            p = base_point
            p = p + UIgraph.Point(0, 1)
            draw_rect(win_band, p, rec_dim, P_tx)
            p = p + UIgraph.Point(0, 1)
            create_text(win_band, p, f'sp: {block.signage_point_index}', P_tx, True, inv_color=True)
            p = p + UIgraph.Point(0, 1)
            create_text(win_band, p, f'fee: {human_mojo(block.fees)}', P_tx, True, inv_color=True)
            p = p + UIgraph.Point(0, 1)
            create_text(win_band, p, f'cost: {human_int(block.cost)}', P_tx, True, inv_color=True)
            p = p + UIgraph.Point(0, 1)
            fullness = truncate(block.cost / BLOCK_MAX_COST * 100, 2)
            fullness = f"{fullness:.3g}%"
            create_text(win_band, p, f'used: {fullness}', P_tx, True, inv_color=True)

            time_passed = time_ago(datetime.fromtimestamp(block.timestamp))
            p1 = base_point
            P_option = P_tx
            if current_idx == selected_idx_local:
                P_option = P_selected_block

                b_height = f'{block.height:_}'
                b_height = f"{b_height}{' ' * (rec_dim.x - len(b_height))}"
                time_passed = f"{time_passed}{' ' * (rec_dim.x - len(time_passed))}"

                create_text(win_band, p1, b_height, P_option, True, inv_color=True)
                p1 += UIgraph.Point(0, rec_dim.y + 1)
                create_text(win_band, p1, f'{time_passed}', P_option, True, inv_color=True)
                ps = base_point
                for i in range(rec_dim.y + 2):
                    pp = ps + UIgraph.Point(rec_dim.x, i)
                    create_text(win_band, pp, u'\u258c', P_selected_block_vertical, True, inv_color=False)
            else:
                b_height = f'{block.height:_}'
                create_text(win_band, p1, b_height, P_option, True)
                p1 += UIgraph.Point(0, rec_dim.y + 1)
                create_text(win_band, p1, f'{time_passed}', P_option, True)

            base_point += UIgraph.Point(rec_dim.x + 2, 0)
        else:
            p = base_point + UIgraph.Point(0, 3)
            b_height = f'...{str(block.height)[-2:]}'
            create_text(win_band, p, b_height, P_block_mini, True)
            p = p + UIgraph.Point(0, 1)
            draw_rect(win_band, p, rec_mini_dim, P_block_mini)
            create_text(win_band, p, f'sp{block.signage_point_index}', P_block_mini, True, inv_color=True)

            p1 = base_point + UIgraph.Point(0, 3)
            if current_idx == selected_idx_local:
                P_option = P_selected_block
                b_height = f"{b_height}{' ' * (rec_mini_dim.x - len(b_height))}"
                create_text(win_band, p1, b_height, P_option, True, inv_color=True)
                p1 += UIgraph.Point(0, 4)
                create_text(win_band, p1, ' ' * rec_mini_dim.x, P_option, True, inv_color=True)
                pp = base_point + UIgraph.Point(0, 3)
                for i in range(rec_mini_dim.y + 2):
                    ps = pp + UIgraph.Point(rec_mini_dim.x, i)
                    create_text(win_band, ps, u'\u258c', P_selected_block_vertical, True, inv_color=False)

            base_point += UIgraph.Point(rec_mini_dim.x + 2, 0)

        current_idx -= 1

    if compact:  # the line of the selected item, in its color with dark text
        row = UIgraph.Point(0, BLOCK_BAND_COMPACT_BLOCK_ROWS)
        create_text(win_band, row, ' ' * size.x, P_info, inv_color=True)
        create_text(win_band, row + UIgraph.Point(1, 0), info[:max(size.x - 2, 0)], P_info, True, inv_color=True)

    win_band.overwrite(stdscr, 0, 0, position.y, position.x, position.y + size.y - 1, position.x + size.x - 1)

    return scope


VDF_LANES = 5     # rows of blocks (2 lines each), always kept so the graph does not change height;
                  # where more are needed, the top one says "+N more"
VDF_COMPACT_LANES = 2  # rows of blocks in the compact graph (1 line each), plus one for "+N more"
VDF_BAR_ROWS = 8  # VDF bars of the selected block: 5 of the block, 3 of the sub-slot end it carries (none if not)


def create_vdf_chains(win, screenState: ScreenState, pos: UIgraph.Point, width: int, max_lines: int,
                      sub_slots: list, peak_total_iters, selected, block_vdfs: dict, compact: bool = False):
    """Draw the blocks, the slots, the sub-slots and the three VDF chains on a real time axis
    (iterations), newest on the left like the block band, and the VDFs of the selected block.
    sub_slots: list of WDB.VdfSubSlot, sorted, with their blocks
    peak_total_iters: infusion point of the peak (the tip of the chains). None if the peak is
        not in sub_slots
    selected: WDB.VdfBlockPoint of the selected block, or None (the tip is shown)
    block_vdfs: WDB.load_block_vdfs of the selected block, or None. The first block of a sub-slot
        carries the end of the sub-slots finished before it: their links are highlighted and
        their VDFs shown with the block's ones
    The height is fixed: VDF_LANES rows of blocks (the blocks that do not fit are counted in a
    "+N more" label in the top row) and
    VDF_BAR_ROWS bars (more if the block carries sub-slot ends).
    compact: for small windows, one row for each row of blocks (no "▀▀▀"), one row between the
    chains for the ▼ ▲ links (no ip and sp labels) and no VDF bars
    Return (lines used, rows of the VDF table: [vdf, from, to, iterations], legend items to
    highlight) for create_vdf_tabs."""

    P_text = screenState.colorPairs["body"]
    P_white = screenState.colorPairs["down"]
    P_cc = screenState.colorPairs["vdf_cc"]
    P_icc = screenState.colorPairs["vdf_icc"]
    P_rc = screenState.colorPairs["vdf_rc"]
    P_dim = screenState.colorPairs["vdf_dim"]
    P_slot = [screenState.colorPairs["vdf_sub_slot_a"], screenState.colorPairs["vdf_sub_slot_b"]]
    P_slot_long = screenState.colorPairs["btc_text"]
    P_block = {True: screenState.colorPairs["vdf_block_tx"], False: screenState.colorPairs["vdf_block_no_tx"]}
    P_block_half = {True: screenState.colorPairs["vdf_block_tx_half"], False: screenState.colorPairs["vdf_block_no_tx_half"]}
    P_selected = screenState.colorPairs["vdf_selected"]
    P_selected_half = screenState.colorPairs["vdf_selected_half"]

    if len(sub_slots) == 0:
        return 0, [], set()

    label_width = 12
    plot_x = pos.x + label_width
    plot_width = width - label_width
    if plot_width < 10:
        return 0, [], set()
    sp_intervals = 64  # signage points in a sub-slot
    cols_per_sp = 3    # about 3 s for each column

    sub_slot_iters = (selected.sub_slot_iters if selected is not None else sub_slots[-1].sub_slot_iters)
    iters_per_col = sub_slot_iters / sp_intervals / cols_per_sp

    # time on the left edge (column 2; column 0 is left empty, column 1 has the tip mark):
    # the selected block at a third of the width, or the tip of the chains
    newest = peak_total_iters if peak_total_iters is not None else sub_slots[-1].end
    left_iters = newest
    if selected is not None:
        left_iters = min(newest, selected.ip_total_iters + int(plot_width // 3 * iters_per_col))
    at_tip = left_iters == peak_total_iters

    def col(iters):
        """column in the plot (0 = plot_x) of an iteration, it can be outside the plot"""
        return 2 + int((left_iters - iters) // iters_per_col)

    def visible(c):
        return 0 <= c < plot_width

    # the plot is drawn in a grid of cells (char, color pair, inverse) and then written in runs
    blank = (' ', P_text, False)

    def new_row():
        return [blank] * plot_width

    def put(r, c, text, P_color, inv=False):
        for k, ch in enumerate(text):
            if visible(c + k):
                r[c + k] = (ch, P_color, inv)

    oldest_iters = left_iters - (plot_width - 3) * iters_per_col
    blocks = [b for sub_slot in sub_slots for b in sub_slot.blocks
              if oldest_iters <= b.ip_total_iters <= left_iters]

    # blocks: 2 rows x 3 columns ("~NN", then the lower half of the block), at their infusion point;
    # newest first, each one in the lowest row where it does not touch another block
    lanes = []
    placed = []
    for block in sorted(blocks, key=lambda b: -b.ip_total_iters):
        x0 = col(block.ip_total_iters) - 1
        x1 = x0 + 2
        for n_lane, lane in enumerate(lanes):
            if all(x1 + 1 < a or x0 > z + 1 for a, z in lane):
                lane.append((x0, x1))
                placed.append((n_lane, x0, block))
                break
        else:
            lanes.append([(x0, x1)])
            placed.append((len(lanes) - 1, x0, block))
    # VDF_LANES rows of blocks (VDF_COMPACT_LANES if compact). The blocks that do not fit are
    # counted in a label, "+N more" (or the selected block if it is one of them), where the first
    # of them is: compact in a row of its own above the blocks, full in the top row of blocks,
    # whose blocks under the label are counted with the others
    n_lanes = VDF_COMPACT_LANES if compact else VDF_LANES

    def label_groups(hidden):
        """the hidden blocks close to each other share one label"""
        groups = []
        for n_lane, x0, block in sorted(hidden, key=lambda p: p[1]):
            if groups and x0 <= groups[-1]['end'] + 1:
                groups[-1]['blocks'].append(block)
            else:
                groups.append({'x0': x0, 'blocks': [block]})
            g = groups[-1]
            g['end'] = g['x0'] + len(f"+{len(g['blocks'])} more")
        return groups

    hidden = [p for p in placed if p[0] >= n_lanes]
    while hidden and not compact:
        spans = [(g['x0'], g['end']) for g in label_groups(hidden)]
        under = [p for p in placed if p[0] == n_lanes - 1 and p not in hidden
                 and any(p[1] <= z + 1 and p[1] + 3 >= a for a, z in spans)]
        if not under:
            break
        hidden += under
    placed = [p for p in placed if p not in hidden]

    heights_row = new_row()
    spacer_row = new_row()
    rows_per_lane = 1 if compact else 2
    label_rows = 1 if compact else 0  # the row of the labels, compact only
    lane_rows = [new_row() for _ in range(n_lanes * rows_per_lane + label_rows)]
    # full height every 10 blocks, with "▕" just before its first digit, down through all the block rows
    for n_lane, x0, block in placed:
        if block.height % 10 == 0:
            label = f"{block.height:_}"
            lx = max(1, min(x0, plot_width - len(label)))
            put(heights_row, lx - 1, '▕' + label, P_white)
            for r in [spacer_row] + lane_rows:
                put(r, lx - 1, '▕', P_white)
    for n_lane, x0, block in placed:
        top = (n_lanes - 1 - n_lane) * rows_per_lane + label_rows
        is_selected = selected is not None and block.height == selected.height
        P_body = P_selected if is_selected else P_block[block.is_transaction_block]
        P_half = P_selected_half if is_selected else P_block_half[block.is_transaction_block]
        put(lane_rows[top], x0, f"~{block.height % 100:02d}", P_body)
        if not compact:
            put(lane_rows[top + 1], x0, "▀▀▀", P_half)

    # the labels of the hidden blocks, in the first row (the top row of blocks if not compact)
    for g in label_groups(hidden):
        sel = [b for b in g['blocks'] if selected is not None and b.height == selected.height]
        if sel:
            more = len(g['blocks']) - 1
            put(lane_rows[0], g['x0'], f"~{sel[0].height % 100:02d}", P_selected)
            if more:
                put(lane_rows[0], g['x0'] + 3, f" +{more}", P_white)
        else:
            put(lane_rows[0], g['x0'], f"+{len(g['blocks'])} more", P_white)

    # slots: one or more sub-slots, a slot ends where the infused challenge chain goes into the challenge chain
    slot_row = new_row()
    sub_slot_row = new_row()
    done = peak_total_iters if peak_total_iters is not None else sub_slots[-1].end
    slot_groups = [[]]
    for sub_slot in sub_slots:
        slot_groups[-1].append(sub_slot)
        if sub_slot.icc_into_cc and sub_slot.end <= done:
            slot_groups.append([])
    slot_groups = [g for g in slot_groups if g]

    def draw_band(r, start, end, finished, char, P_color, labels):
        """a full row band from start to end (iterations), with the first label that fits in it
        and a gap at the end"""
        c_end, c_start = col(end), col(start)
        if c_start < 0 or c_end >= plot_width:
            return
        put(r, max(c_end, 0), char * (c_start - max(c_end, 0)), P_color)
        lx = max(c_end, 0) + 3
        for label in labels:
            if lx + len(label) < min(plot_width, c_start):
                put(r, lx, label, P_color, inv=True)
                break
        if finished:
            put(r, c_end, ' ', P_text)

    # time of the sub-slots and slots, from the timestamps of the blocks around them
    all_points = [b for sub_slot in sub_slots for b in sub_slot.blocks]
    now = time.time()

    def duration(m_start, m_end, ssi):
        """seconds from m_start to m_end (finished), or None"""
        clock = WDB.VdfClock.fit(all_points, m_start - ssi // 2, m_end + ssi // 2)
        return None if clock is None else (m_end - m_start) / clock.speed

    def running(m_start, m_end, ssi):
        """(seconds so far, seconds left) from m_start to m_end (not finished yet), or None"""
        clock = WDB.VdfClock.fit(all_points, m_start - ssi, done)
        if clock is None:
            return None
        so_far = now - clock.time_at(m_start)
        return so_far, (m_end - m_start) / clock.speed - so_far

    def time_labels(m_start, m_end, ssi, with_left=True):
        """texts to add to a band label, the longest first"""
        if m_end <= done:
            seconds = duration(m_start, m_end, ssi)
            return [] if seconds is None else [f"~{UTILS.mm_ss(seconds)}"]
        times = running(m_start, m_end, ssi)
        if times is None:
            return []
        so_far, left = times
        if not with_left:
            return [UTILS.mm_ss(so_far)]
        if left > 0:
            return [f"{UTILS.mm_ss(so_far)}, ~{UTILS.mm_ss(left)} left", UTILS.mm_ss(so_far)]
        return [f"{UTILS.mm_ss(so_far)}, ending", UTILS.mm_ss(so_far)]

    def band_labels(text, m_start, m_end, ssi, with_left=True):
        return [f" {text} · {t} " for t in time_labels(m_start, m_end, ssi, with_left)] + [f" {text} "]

    for n, g in enumerate(slot_groups):
        text = f"slot  {len(g)} sub-slot{'s' if len(g) > 1 else ''}"
        # the color of its first sub-slot, so slot and sub-slot match after a slot of 2+ sub-slots;
        # orange: a slot that needed 2 or more sub-slots
        P_band = P_slot_long if len(g) > 1 else P_slot[sub_slots.index(g[0]) % 2]
        draw_band(slot_row, g[0].start, g[-1].end, g[-1].end <= done, '█', P_band,
                  # a running slot can go on after its sub-slot, so no time left
                  band_labels(text, g[0].start, g[-1].end, g[-1].sub_slot_iters, with_left=False))
    for n, sub_slot in enumerate(sub_slots):
        P_band = P_slot[n % 2]
        text = f"deficit {sub_slot.deficit_start}→{sub_slot.deficit_end}" if sub_slot.blocks else "empty"
        draw_band(sub_slot_row, sub_slot.start, sub_slot.end, sub_slot.end <= done, '▇', P_band,
                  band_labels(text, sub_slot.start, sub_slot.end, sub_slot.sub_slot_iters))

    # chains: 3 rows each, the line in the middle row; compact: right under the sub-slots, one row
    # between them for the links
    if compact:
        chain_rows = [new_row() for _ in range(5)]
        CC, ICC, RC = 0, 2, 4
    else:
        chain_rows = [new_row() for _ in range(9)]
        CC, ICC, RC = 1, 4, 7
    cc, icc, rc = chain_rows[CC], chain_rows[ICC], chain_rows[RC]

    def vertical(c, row_from, row_to, P_color):
        for n_row in range(row_from, row_to + 1):
            put(chain_rows[n_row], c, '┃', P_color)

    def between(n_row, c, text, P_color):
        """arrows in the rows between the chains"""
        put(chain_rows[n_row], c, text, P_color)

    def ip_sp_label(n_row, c, text, P_color):
        """the ip and sp labels of the selected block, not in the compact graph"""
        if not compact:
            put(chain_rows[n_row], c, text, P_color)

    def chain_line(r, start, end, P_color):
        c_end, c_start = max(col(end), 0), min(col(start), plot_width)
        if c_start > c_end:
            put(r, c_end, '━' * (c_start - c_end), P_color)

    for sub_slot in sub_slots:
        end = min(sub_slot.end, done)
        chain_line(cc, sub_slot.start, end, P_cc)
        chain_line(rc, sub_slot.start, end, P_rc)
        if sub_slot.icc_start is not None and sub_slot.icc_start <= end:
            chain_line(icc, sub_slot.icc_start, end, P_icc)
            c_icc = col(sub_slot.icc_start)
            if sub_slot.icc_start > sub_slot.start:
                # the infused challenge chain starts from the challenge chain
                put(cc, c_icc, '┳', P_cc)
                vertical(c_icc, CC + 1, ICC - 1, P_cc)
                between(ICC - 1, c_icc, '▼', P_cc)
                put(icc, c_icc, '┛', P_icc)
            # blocks infused in the infused challenge chain
            for block in sub_slot.blocks:
                if block.ip_total_iters > sub_slot.icc_start:
                    put(icc, col(block.ip_total_iters), '●', P_icc)
        if sub_slot.end <= done:
            c_end = col(sub_slot.end)
            # challenge chain into the reward chain; the infused challenge chain crosses it when it goes on
            put(cc, c_end, '┳', P_cc)
            vertical(c_end, CC + 1, RC - 1, P_cc)
            between(RC - 1, c_end, '▼', P_cc)
            put(rc, c_end, '┻', P_cc)
            if sub_slot.icc_start is not None and not sub_slot.icc_into_cc:
                put(icc, c_end, '╋', P_cc)
            if sub_slot.icc_into_cc:
                # infused challenge chain into the challenge chain
                put(cc, c_end + 1, '┳', P_cc)
                vertical(c_end + 1, CC + 1, ICC - 1, P_icc)
                between(CC + 1, c_end + 1, '▲', P_icc)
                put(icc, c_end + 1, '┗', P_icc)
    for block in blocks:
        put(rc, col(block.ip_total_iters), '●', P_rc)

    has_vdfs = selected is not None and block_vdfs is not None and block_vdfs['height'] == selected.height
    end_of_sub_slots = block_vdfs['end_of_sub_slots'] if has_vdfs else []

    # sub-slot ends carried by the selected block: their links in the selection color
    for eos in end_of_sub_slots:
        c_end = col(eos['end'])
        put(cc, c_end, '┳', P_selected_half)
        vertical(c_end, CC + 1, RC - 1, P_selected_half)
        between(RC - 1, c_end, '▼', P_selected_half)
        put(rc, c_end, '┻', P_selected_half)
        if eos['icc_into_cc']:
            put(cc, c_end + 1, '┳', P_selected_half)
            vertical(c_end + 1, CC + 1, ICC - 1, P_selected_half)
            between(CC + 1, c_end + 1, '▲', P_selected_half)
            put(icc, c_end + 1, '┗', P_selected_half)
        elif eos['icc'] is not None:
            put(icc, c_end, '╋', P_selected_half)

    # selected block: its infusion points and its signage point in the selection color, with their
    # label, "ip" above the line and "sp" below
    if selected is not None:
        c_ip = col(selected.ip_total_iters)
        c_sp = col(selected.sp_total_iters)
        ip_rows = [RC]
        if block_vdfs is not None and block_vdfs.get('icc_ip') is not None:
            ip_rows.append(ICC)
        for n_row in ip_rows:
            put(chain_rows[n_row], c_ip, '●', P_selected_half)
            ip_sp_label(n_row - 1, c_ip, 'ip', P_selected_half)
        if any(sub_slot.icc_start == selected.ip_total_iters for sub_slot in sub_slots):
            # challenge block: the infused challenge chain starts at its infusion point, the link
            # stays and "ip" goes next to it
            put(cc, c_ip, '┳', P_selected_half)
            vertical(c_ip, CC + 1, ICC - 1, P_selected_half)
            between(ICC - 1, c_ip, '▼', P_selected_half)
            put(icc, c_ip, '┛', P_selected_half)
            ip_sp_label(ICC - 1, c_ip + 1, 'ip', P_selected_half)
        for n_row in (CC, RC):
            put(chain_rows[n_row], c_sp, '◆', P_selected_half)
            ip_sp_label(n_row + 1, c_sp, 'sp', P_selected_half)

    # edges: the tip of the chains (or newer blocks off screen) on the left, older ones on the right;
    # column 0 stays empty, for the "▕" lines of the full heights
    for r in [slot_row, sub_slot_row] + chain_rows:
        r[0] = blank
        if not at_tip:
            r[1] = blank
    for r, P_color in ((cc, P_cc), (icc, P_icc), (rc, P_rc)):
        if r[2][0] != ' ':
            put(r, 1, '╸' if at_tip else '◀', P_color)
        if r[plot_width - 2][0] != ' ':
            put(r, plot_width - 1, '▶', P_color)
    # the bands go on off screen: their end is cut diagonally (◢ newer, ◤ older), in the band color
    for r in (slot_row, sub_slot_row):
        if not at_tip and r[2][0] != ' ':
            put(r, 1, '◢', r[2][1])
        # the band color from the last cells (one can be the space after a label)
        band = [r[c] for c in (plot_width - 1, plot_width - 2) if r[c][0] != ' ']
        if band:
            put(r, plot_width - 1, '◤', band[0][1])

    # write the grid
    # compact: no spacer between the heights and the blocks
    rows = [('', heights_row)] if compact else [('', heights_row), ('', spacer_row)]
    rows += [('blocks' if n == len(lane_rows) - rows_per_lane else '', r) for n, r in enumerate(lane_rows)]
    rows += [('slot', slot_row), ('sub-slot', sub_slot_row)]
    chain_labels = {CC: ('challenge', P_cc), ICC: ('infused ch.', P_icc), RC: ('reward', P_rc)}
    rows += [(chain_labels.get(n, ('', P_text)), r) for n, r in enumerate(chain_rows)]

    line = 0
    for label, r in rows:
        if line >= max_lines:
            break
        label, P_label = label if isinstance(label, tuple) else (label, P_text)
        y = pos.y + line
        if label:
            create_text(win, UIgraph.Point(pos.x, y), label, P_label)
        n = 0
        while n < plot_width:
            ch, P_color, inv = r[n]
            k = n
            text = ''
            while k < plot_width and r[k][1] == P_color and r[k][2] == inv:
                text += r[k][0]
                k += 1
            if text.strip() or inv:
                create_text(win, UIgraph.Point(plot_x + n, y), text, P_color, inv_color=inv)
            n = k
        line += 1

    # VDFs of the selected block, from where to where. The rows are always there, also with no
    # block selected or while its VDFs load, so the graph does not jump when the block changes;
    # the end rows say none when the block carries no sub-slot end
    def block_vdf(key):
        return block_vdfs[key] if has_vdfs else None
    vdf_rows = [
        ("cc sp vdf", block_vdf('cc_sp'), P_cc),
        ("cc ip vdf", block_vdf('cc_ip'), P_cc),
        ("icc ip vdf", block_vdf('icc_ip'), P_icc),
        ("rc sp vdf", block_vdf('rc_sp'), P_rc),
        ("rc ip vdf", block_vdf('rc_ip'), P_rc),
    ]
    for eos in end_of_sub_slots or [{'cc': None, 'icc': None, 'rc': None}]:
        vdf_rows += [
            ("cc end vdf", eos['cc'], P_cc),
            ("icc end vdf", eos['icc'], P_icc),
            ("rc end vdf", eos['rc'], P_rc),
        ]

    # right under the row of the sp labels; none in the compact graph (the VDF tab has them)
    bars_end = line if compact else line + max(VDF_BAR_ROWS, len(vdf_rows))
    for label, vdf, P_vdf in vdf_rows:
        if compact or line >= max_lines:
            break
        y = pos.y + line
        create_text(win, UIgraph.Point(pos.x, y), label, P_vdf)
        if has_vdfs and vdf is None:
            create_text(win, UIgraph.Point(plot_x + 2, y), "none", P_dim)
        elif has_vdfs:
            # newest on the left: the bar goes from the end (left) to the start (right)
            c_left = col(vdf['end'])
            c_right = col(vdf['end'] - vdf['iterations'])
            bar = '┃' if c_right <= c_left else '┣' + '━' * (c_right - c_left - 1) + '┫'
            if c_right >= plot_width:
                bar = bar[:plot_width - 1 - c_left] + '▶'
            if 0 <= c_left < plot_width:
                create_text(win, UIgraph.Point(plot_x + c_left, y), bar, P_vdf)
        line += 1

    # the VDFs in numbers, for the VDF tab
    table = []
    if has_vdfs:
        idx_selected = 0
        for n, sub_slot in enumerate(sub_slots):
            if sub_slot.start == selected.ip_sub_slot_start:
                idx_selected = n

        def where(iters, is_end):
            """is_end: a VDF that ends at the end of a sub-slot is in that sub-slot, one that starts there is in the next"""
            for n, sub_slot in enumerate(sub_slots):
                if sub_slot.start <= iters < sub_slot.end or (is_end and iters == sub_slot.end):
                    sp = (iters - sub_slot.start) / (sub_slot.sub_slot_iters / sp_intervals)
                    rel = n - idx_selected
                    if is_end and iters == sub_slot.end:
                        return "end of sub-slot" + (f" ({rel:+})" if rel != 0 else "")
                    text = f"sp {sp:4.1f}"
                    if rel != 0:
                        text += f" (sub-slot {rel:+})"
                    return text
            return "?"

    # all the rows, like the bars: none where there is no VDF, so the table keeps its size
    for label, vdf, P_vdf in vdf_rows:
        if vdf is None:
            table.append([label, 'none', 'none', 'none'])
        else:
            table.append([label, where(vdf['end'] - vdf['iterations'], False), where(vdf['end'], True),
                          f"{vdf['iterations']:,}"])

    # the legend items the selected block uses, in the selection color
    active = set()
    if selected is not None:
        active.add("◆ ●")
        if any(sub_slot.icc_start == selected.ip_total_iters for sub_slot in sub_slots):
            active.add("┳ ▼ ┛")
    for eos in end_of_sub_slots:
        active.update(("end vdfs", "┳ ▼ ┻"))
        if eos['icc_into_cc']:
            active.add("┳ ▲ ┗")
        elif eos['icc'] is not None:
            active.add("╋")

    return bars_end, table, active


VDF_LEGEND_TERMS = [
    ("sp", "signage point"),
    ("ip", "infusion point"),
    ("cc", "challenge chain"),
    ("icc", "infused challenge chain"),
    ("rc", "reward chain"),
    ("cc sp vdf", "cc, from the sub-slot start to the sp"),
    ("cc ip vdf", "cc, from the sub-slot start to the ip"),
    ("icc ip vdf", "icc, from the previous block to the ip"),
    ("rc sp vdf", "rc, from the previous block to the sp"),
    ("rc ip vdf", "rc, from the previous block to the ip"),
    ("end vdfs", "sub-slot ends carried by the block"),
]
VDF_LEGEND_SYMBOLS = [
    ("●", "a block infused in the chain"),
    ("◆ ●", "sp and ip of the selected block"),
    ("┳ ▼ ┻", "end of sub-slot: cc goes into rc"),
    ("┳ ▲ ┗", "end of slot: icc goes into cc"),
    ("╋", "end of sub-slot: icc goes on"),
    ("┳ ▼ ┛", "challenge block: icc starts from cc"),
    ("╸", "tip of the chains (the peak)"),
    ("◀ ▶", "newer / older off screen"),
    ("◢ ◤", "slot / sub-slot goes on off screen"),
    ("deficit", "blocks needed before icc goes into cc"),
    ("slot", "sub-slots to icc into cc, orange if 2+"),
    ("sub-slot", "64 signage points, about 10 minutes"),
]


VDF_TABLE_ROWS = 8  # rows of the VDF table: 5 of the block, 3 of the sub-slot end it carries


def create_vdf_tabs(win, screenState: ScreenState, keyboardState, parent_scope: Scope, pos: UIgraph.Point,
                    max_y: int, vdf_table: list, active: set, tab_selected: int) -> bool:
    """The VDF table and the legend of the blocks and vdf chains screen, two tables like the
    address viewer ones (enter goes in, the rows can be selected and copied). One on top of the
    other if there is room, otherwise tabs, and only the selected one is drawn (tab_selected:
    0 vdf, 1 legend).
    max_y: last line the tables can use, their bottom frame included
    vdf_table and active: from create_vdf_chains
    Return True if they are tabs to switch."""

    P_title = screenState.colorPairs["title"]
    P_title_selected = screenState.colorPairs["xch"]
    P_tab_soft = screenState.colorPairs["tab_soft"]
    C_background = screenState.colors["background"]
    C_white = screenState.colors["white"]

    vdf_legend = ['vdf', 'from', 'to', 'iterations']
    # before the chains are loaded
    vdf_data = vdf_table or [[label, 'none', 'none', 'none'] for label in (
        "cc sp vdf", "cc ip vdf", "icc ip vdf", "rc sp vdf", "rc ip vdf", "cc end vdf", "icc end vdf", "rc end vdf")]
    # the cells padded to the same length, so the columns do not move when the block changes
    # (create_tab sizes the columns from their longest value)
    vdf_data = [[str(v).ljust(w) for v, w in zip(row, (11, 22, 22, 13))] for row in vdf_data]

    # terms and symbols side by side, the ones the selected block uses in white
    legend_legend = ['term', 'meaning', 'symbol', 'meaning']
    legend_data, legend_colors = [], []
    for n in range(max(len(VDF_LEGEND_TERMS), len(VDF_LEGEND_SYMBOLS))):
        row, colors = [], []
        for items in (VDF_LEGEND_TERMS, VDF_LEGEND_SYMBOLS):
            item = items[n] if n < len(items) else ('', '')
            row += list(item)
            colors += [C_white if item[0] in active else None] * 2
        legend_data.append(row)
        legend_colors.append(colors)

    # a table: legend (3 lines) + rows + bottom bar, and its frame under it
    vdf_height = 4 + max(VDF_TABLE_ROWS, len(vdf_data))
    legend_height = 4 + len(legend_data)
    stacked = pos.y + 2 + vdf_height + 2 + 2 + legend_height <= max_y

    def vdf_tab(p, h):
        create_tab(win, screenState, parent_scope, "vdf_table", vdf_data, None, None, False, p,
                   UIgraph.Point(80, h), keyboardState, ScopeActions.exit_scope, False, False, vdf_legend)

    def legend_tab(p, h):
        # the rows never change, only their colors: no frame cache, and new column sizes on resize
        name = f"{parent_scope.id}_vdf_legend"
        if screenState.screen_resized and name in screenState.scopes:
            screenState.scopes[name].data['column_sizes'] = None
        create_tab(win, screenState, parent_scope, "vdf_legend", legend_data, None, legend_colors, False, p,
                   UIgraph.Point(80, h), keyboardState, ScopeActions.exit_scope, False, False, legend_legend,
                   no_cache=True)

    def title(p, text, selected):
        P_used = P_title_selected if selected else P_title
        create_text_double_space(win, screenState, p, text, P_used, C_background, 3, True)
        # its bottom row joins the table top, like the address viewer tabs
        if selected:
            create_text(win, p + UIgraph.Point(0, 2), '▀' * (len(text) + 2), P_tab_soft, True)
        else:
            create_text(win, p + UIgraph.Point(0, 2), ' ' * (len(text) + 2), P_used, True)
        return len(text) + 2

    # the tab titles after the tables, so the selected one joins its table
    if stacked:
        pos_legend = pos + UIgraph.Point(0, 2 + vdf_height + 2)
        vdf_tab(pos + UIgraph.Point(0, 2), vdf_height)
        legend_tab(pos_legend + UIgraph.Point(0, 2), legend_height)
        title(pos, " VDF ", True)
        title(pos_legend, " LEGEND ", True)
    else:
        height = max_y - pos.y - 2
        if height > 4:
            (vdf_tab if tab_selected == 0 else legend_tab)(pos + UIgraph.Point(0, 2), height)
        x = title(pos, " VDF ", tab_selected == 0)
        title(pos + UIgraph.Point(x, 0), " LEGEND ", tab_selected == 1)

    return not stacked


def create_vdf_header(win, screenState: ScreenState, pos: UIgraph.Point, width: int, parts: list,
                      compact: bool = False) -> int:
    """One line of text on the grey background of the table legends, with half a block above
    and below (not if compact). parts: (text, text color or None). Return the number of lines used."""
    C_background = screenState.colors["background"]
    C_soft = screenState.colors["tab_soft"]
    P_soft = screenState.colorPairs["tab_soft"]
    P_frame = UIgraph.addCustomColorTuple((C_soft, C_background), screenState.cursesColors)

    y = 0 if compact else 1
    if not compact:
        create_text(win, pos, '▄' * width, P_frame, True)
        create_text(win, pos + UIgraph.Point(0, 2), '▀' * width, P_frame, True)
    create_text(win, pos + UIgraph.Point(0, y), ' ' * width, P_soft, True)
    x = 1
    for text, color in parts:
        text = text[:max(0, width - x - 1)]
        P_part = P_soft if color is None else UIgraph.addCustomColorTuple((color, C_soft), screenState.cursesColors)
        create_text(win, pos + UIgraph.Point(x, y), text, P_part, True)
        x += len(text)
    return 1 if compact else 3


HEATMAP_AXIS_LIGHTNESS = 0.08  # the second band of the graph background and of the axes: no_data this much lighter in OKLab
# the text of a band on the column labels: (column band, top band), strftime of its start
HEATMAP_BAND_TEXT = {'6m': ('%M', '%Hh'), '15m': ('%H', '%a %Y-%m-%d'), '6h': ('%d', '%Y-%m'),
                     '24h': ('%m', '%Y'), '1mo': ('%Y', '')}
# when the top text has no day: (the text of the first label, of a label at the start of a day)
HEATMAP_DAY_TEXT = {'6m': ('%m-%d %Hh', '%m-%d')}
# the names of the scales on the graph, from the biggest: the length of their macro column
# (HeatmapView.macro_columns)
HEATMAP_SCALE_TEXT = {'1mo': 'year', '24h': 'month', '6h': 'day', '15m': 'hour', '6m': '24 minutes'}
HEATMAP_INFO_GAP = 2  # the columns between the value of the selection, the color legend and the scale names
HEATMAP_LEGEND_SPACE = 3  # the columns between two items of the color legend
# square mode: the keys that grow the selection, (dx, dy)
HEATMAP_EXTEND_KEYS = {chr(curses.KEY_SLEFT): (-1, 0), chr(curses.KEY_SRIGHT): (1, 0),
                       chr(curses.KEY_SR): (0, -1), chr(curses.KEY_SF): (0, 1),
                       'H': (-1, 0), 'L': (1, 0), 'K': (0, -1), 'J': (0, 1)}


def heatmap_band_row(view: HEAT.HeatmapView, unit, fmt: str, day_fmt=None):
    """The bands of `unit` on the visible columns: [band id, first column from the left, columns,
    text]. The text is '' when it does not fit in its band with a space after it. With day_fmt
    (first, new day): the band at the start of a day has only the day (new day), the first label
    shown has the day too (first), the others use fmt"""
    bands = []
    for col in range(view.left_col, view.right_col + 1):
        w0 = HEAT.column_wall(col, view.scale_idx)[0]
        b = HEAT.band_id(w0, unit)
        if bands and bands[-1][0] == b:
            bands[-1][2] += 1
        else:
            bands.append([b, col - view.left_col, 1, time.gmtime(math.floor(w0))])
    last_day = None
    for band in bands:
        start, width = band[3], band[2]
        text = time.strftime(fmt, start).lower()
        if day_fmt and start[3:6] == (0, 0, 0):
            text = time.strftime(day_fmt[1], start).lower()
        elif day_fmt and start[:3] != last_day:
            text = time.strftime(day_fmt[0], start).lower()
        if len(text) >= width:
            text = ''
        elif day_fmt:
            last_day = start[:3]
        band[3] = text
    return bands


def heatmap_time_text(t: float, step):
    d = datetime.fromtimestamp(t)
    if step < 1:
        return d.strftime('%a %Y-%m-%d %H:%M:%S.%f')[:-3]
    if step < 60:
        return d.strftime('%a %Y-%m-%d %H:%M:%S')
    return d.strftime('%a %Y-%m-%d %H:%M')


def create_time_heatmap(win, screenState: ScreenState, keyboardState: KeyboardState, parent_scope: Scope,
                        name: str, pos: UIgraph.Point, size: UIgraph.Point, series,
                        view: HEAT.HeatmapView, style: HEAT.HeatmapStyle, scope_activation_func=None,
                        value_method: str = 'count', top_left: int = None):
    """Time heat map (the chiaharvestgraph graph): one column for each time bucket of view's scale,
    newest on the right, each column cut in as many squares as the height has (two in each line,
    with ▀), read top to bottom; a square is colored by the number of events of `series` in it.
    It is an element: enter goes into it. In column mode ←→ move the selected macro column (the
    columns of one background band, HeatmapView.macro_columns), i cuts it in the columns of the
    next scale down and o goes up, s goes to square mode. In square mode ←→↑↓ move the selected
    square, shift+←→↑↓ (or H J K L) select more squares, from the first one to the cursor in the
    order of time; esc goes back to column mode (KEYBOARD.heatmap_execution). 0 goes back to
    now. enter runs scope_activation_func(scope, screenState, ...) with scope.data['cell'] =
    (t0, t1) of the selection.
    value_method: the method of `series` that gives the value of a cell: count() for the number
    of events, max_value() for a heat map colored by the biggest value (e.g. a depth).
    The background of the columns alternates two shades, by the hour, day or month
    (HEAT.COLUMN_BAND), also on the column labels. There is no y axis legend.
    2 rows above pos (the row of the tab titles), at the right: the value of the selection, the
    color legend and the names of the scales (the length of their macro column); top_left is the
    first free column of that row (after the tabs).
    Lines: the top bands (the day of the hours), the column bands (dark on white over the
    selected columns), the grid, the bottom line (its part under the selected columns is white). A right line closes the grid,
    white on the selected row in square mode; the two lines are drawn like the frame of a table,
    only when the graph is selected. It uses all of size.y.
    Return (scope, lines used)"""

    scope_name = f"{parent_scope.id}_{name}"
    if scope_name not in screenState.scopes:
        scope = Scope(scope_name, parent_scope.screen, screenState)
        scope.parent_scope = parent_scope
        scope.main_scope = parent_scope
        scope.exec = ScopeActions.activate_scope
        scope.exec_own = scope_activation_func if scope_activation_func else (lambda s, *args: s)
        scope.keyboard_exec = KEYBOARD.heatmap_execution
        parent_scope.sub_scopes[scope_name] = scope
    scope: Scope = screenState.scopes[scope_name]
    scope.set_visible()
    scope.base_point = pos
    scope.data['view'] = view
    active = screenState.activeScope is scope
    selected = screenState.activeScope is parent_scope and parent_scope.sub_scope_selected is scope
    if not active:
        view.mode = 'column'

    P_selection = UIgraph.addCustomColorTuple((screenState.colors["white"], screenState.colors["background"]),
                                              screenState.cursesColors)
    framed = active or scope.selected()  # the frame of the tables: ▌ on the right, ▀ under it
    P_frame = screenState.colorPairs["body" if active else "win_selected"]
    value_func = getattr(series, value_method)

    # enter only when it does something (rule 3)
    enter_hint = f"| {style.count_name}=enter " if scope_activation_func else ''
    if active:
        keys = keyboardState.keys
        if view.mode == 'column':
            if keyboardState.moveLeft:
                view.move(dx=-1)
            if keyboardState.moveRight:
                view.move(dx=1)
            if 'i' in keys:  # on the most recent macro column with data
                view.zoom_in(has_data=lambda t0, t1: series.count(t0, t1) > 0)
            if 'o' in keys:
                view.zoom_out()
            if 's' in keys:
                view.mode = 'square'
            screenState.footer_text += (f"| column=←→ | zoom=i o | squares=s | now=0 "
                                        + enter_hint)
        else:
            if keyboardState.moveLeft:
                view.move(dx=-1)
            if keyboardState.moveRight:
                view.move(dx=1)
            if keyboardState.moveUp:
                view.move(dy=-1)
            if keyboardState.moveDown:
                view.move(dy=1)
            for key in keys:  # shift+arrows (or H J K L) select more squares
                if key in HEATMAP_EXTEND_KEYS:
                    view.move(*HEATMAP_EXTEND_KEYS[key], extend=True)
            screenState.footer_text += (f"| move=←→↑↓ | more squares=shift+←→↑↓ | columns=esc | now=0 "
                                        + enter_hint)
        if keyboardState.home:
            view.go_now()
    elif selected:
        screenState.footer_text += "| graph=enter "

    now = time.time()
    n_lines = max(1, size.y - 3)
    view.layout(size.x - 1, n_lines * 2, now)
    cursor_col, cursor_row = view.cursor()
    (first_col, first_row), (last_col, last_row) = view.selected_squares()
    t0_sel, t1_sel = view.selection()
    scope.data['cell'] = (t0_sel, t1_sel)
    square_mode = active and view.mode == 'square'

    def put(y, x, text, pair, attr=0):
        try:
            win.addstr(y, x, text, curses.color_pair(pair) | attr)
        except curses.error:
            pass  # the last cell of the window

    # counts, cached by column; the columns that reach now are counted again every frame
    key = (view.scale_idx, view.n_rows, id(series), series.version, value_method)
    if scope.data.get('heat_key') != key:
        scope.data['heat_key'] = key
        scope.data['heat_counts'] = {}
    counts = scope.data['heat_counts']
    start = series.start
    cells = {}
    view_max = 0
    for col in range(view.left_col, view.right_col + 1):
        if col not in counts or view.column_bounds(col)[1] > now - 1:
            column = []
            for row in range(view.n_rows):
                t0, t1 = view.cell_bounds(col, row)
                if t0 > now:
                    column.append(None)  # future
                elif start is None or t1 <= start:
                    column.append(-1)  # no data
                else:
                    column.append(value_func(t0, t1))
            counts[col] = (column, view.square_seconds(col), HEAT.column_band(col, view.scale_idx))
        cells[col] = counts[col]
        view_max = max(view_max, max((v for v in counts[col][0] if v is not None), default=0))
    if len(counts) > 4 * view.cols:  # forget the columns far from the view
        for col in [c for c in counts if c not in cells]:
            counts.pop(col)

    # the graph background (no data) and the bands on the axes: style.no_data and the same color lighter
    nd_l, nd_a, nd_b = HEAT.rgb_to_oklab(style.no_data)
    background = (style.no_data, HEAT.oklab_to_rgb((nd_l + HEATMAP_AXIS_LIGHTNESS, nd_a, nd_b)))

    def cell_color(col, row):
        if square_mode and (col, row) == (cursor_col, cursor_row):
            return style.cursor
        column, seconds, band = cells[col]
        value = column[row]
        if value is not None and value < 0:
            color = background[band]
        else:
            color = style.future if value is None else style.color(value, seconds, view_max)
            color = style.shaded(color) if band else color
        if square_mode and (first_col, first_row) <= (col, row) <= (last_col, last_row):
            return style.selected(color)
        return color

    pairs = scope.data.setdefault('heat_pairs', {})

    def pair(top, bottom):
        if (top, bottom) not in pairs:
            pairs[(top, bottom)] = UIgraph.addCustomColorTuple_FAST((top, bottom), screenState.cursesColors)
        return pairs[(top, bottom)]

    # column labels: the top bands, then the column bands, each with its text if it fits
    x0 = pos.x
    x_right = x0 + view.cols
    colors = screenState.cursesColors
    # the axis bands: the background of the tabs (tab_soft) and the same color a little lighter
    P_axis = [UIgraph.addCustomColorTuple((screenState.colors["white"], UIgraph.addCustomColor(c, colors)), colors)
              for c in background]
    P_axis_selection = UIgraph.addCustomColorTuple((screenState.colors["tab_dark"], screenState.colors["white"]), colors)
    column_fmt, top_fmt = HEATMAP_BAND_TEXT[view.scale_name]
    day_fmt = HEATMAP_DAY_TEXT.get(view.scale_name)
    sel0, sel1 = view.selection_columns()
    sel_x0, sel_x1 = max(sel0, view.left_col) - view.left_col, min(sel1, view.right_col) - view.left_col
    for y, unit, fmt, first_fmt in ((pos.y, HEAT.TOP_BAND[view.scale_name], top_fmt, day_fmt),
                                    (pos.y + 1, HEAT.COLUMN_BAND[view.scale_name], column_fmt, None)):
        row_text = ' ' * view.cols
        if unit is None:  # no band on this row
            put(y, x0, row_text, P_axis[0])
        else:
            row_text = ''
            for b, x, width, text in heatmap_band_row(view, unit, fmt, first_fmt):
                put(y, x0 + x, f"{text:<{width}}", P_axis[b % 2])  # a gap after it
                row_text += f"{text:<{width}}"
        # the row right above the grid: dark on white over the selected columns, like the bottom line
        if y == pos.y + 1 and sel_x0 <= sel_x1:
            put(y, x0 + sel_x0, row_text[sel_x0:sel_x1 + 1], P_axis_selection)
    # the names of all the scales (their macro column) 2 rows above the graph (the row of the tab
    # titles), at its right end, in the colors of the tab bar, the selected one in green (xch): no
    # half line above them, the half line under them (the row above the graph) in their background.
    # They end at the right line, which goes up to their top row while the graph is selected
    # (without the frame, their background takes its place)
    names = [(f" {text} ", scale == view.scale_name) for scale, text in HEATMAP_SCALE_TEXT.items()]
    x_names = x = x_right - sum(len(text) for text, _ in names)
    P_scale = curses.color_pair(screenState.colorPairs["title"])
    P_scale_selected = curses.color_pair(screenState.colorPairs["xch"])
    try:
        win.addstr(pos.y - 1, x, ' ' * (x_right - x), P_scale)
        for text, selected in names:
            win.addstr(pos.y - 2, x, text, (P_scale_selected if selected else P_scale) | curses.A_BOLD)
            x += len(text)
    except curses.error:
        pass
    for y in (pos.y - 2, pos.y - 1):
        if framed:
            put(y, x_right, '▌', P_frame)
        else:
            put(y, x_right, ' ', screenState.colorPairs["title"])
    for y in (pos.y, pos.y + 1):
        put(y, x_right, '▌' if framed else ' ', P_frame)

    # the grid, closed by the right line
    for line in range(n_lines):
        y = pos.y + 2 + line
        for col in range(view.left_col, view.right_col + 1):
            top = cell_color(col, line * 2)
            bottom = cell_color(col, line * 2 + 1)
            put(y, x0 + col - view.left_col, '▀', pair(top, bottom))
        # the selected row is the right line in white, not another character: ncurses compares the
        # lines by their characters only, so a character on one line only (e.g. ◀) moving to the
        # next line looks like the grid moved, and ncurses scrolls it and repaints it (flicker)
        P_right = P_selection if square_mode and cursor_row // 2 == line else P_frame
        put(y, x_right, '▌' if framed else ' ', P_right)

    # the bottom line, white under the selected columns
    y_bottom = pos.y + 2 + n_lines
    put(y_bottom, x0, '▀' * view.cols + '▘' if framed else ' ' * (view.cols + 1), P_frame)
    for col in range(max(sel0, view.left_col), min(sel1, view.right_col) + 1):
        put(y_bottom, x0 + col - view.left_col, '▀', P_selection)

    # on the row of the scale names, on their left, each after a gap of HEATMAP_INFO_GAP: the color
    # legend, then the value of the selection on its left. Both white on the tab background, with
    # the half line under them, like the scale names. They stop at top_left (the end of the tabs):
    # without space the value loses its column and square part, then it is not drawn, then the legend
    square = view.square_seconds(cursor_col)
    count = value_func(t0_sel, t1_sel)
    value = f"{style.count_name}: {count:,}"
    if style.expected_rate:
        value += f" ({count / (style.expected_rate * (t1_sel - t0_sel)):.0%} of expected)"
    if start is None or t1_sel <= start:
        value += ", no data"
    column_text = f" | column {view.scale_name}, square {HEAT.human_duration(square)}"
    legend = style.legend(view_max)
    legend_w = 1 + sum(len(label) + 2 for _, label in legend) + HEATMAP_LEGEND_SPACE * (len(legend) - 1) + 1
    x_min = pos.x if top_left is None else top_left
    x_legend = x_names - HEATMAP_INFO_GAP - legend_w
    if x_legend >= x_min:
        try:
            win.addstr(pos.y - 1, x_legend, ' ' * legend_w, P_scale)
            x = x_legend
            win.addstr(pos.y - 2, x, ' ', P_scale)
            x += 1
            for k, (color, label) in enumerate(legend):
                if color == style.no_data:  # the tab background: the lighter no data shade, to be seen
                    color = background[1]
                P_square = curses.color_pair(heatmap_pair_fg(screenState, pairs, color, 'tab_soft'))
                # the space between the items, after the last one a single space (in legend_w)
                after = ' ' * HEATMAP_LEGEND_SPACE if k < len(legend) - 1 else ' '
                win.addstr(pos.y - 2, x, '■', P_square)
                win.addstr(pos.y - 2, x + 1, f" {label}{after}", P_scale)
                x += len(label) + 2 + len(after)
            x_end = x_legend - HEATMAP_INFO_GAP
            for text in (f" {value}{column_text} ", f" {value} "):
                if x_end - len(text) >= x_min:
                    win.addstr(pos.y - 2, x_end - len(text), text, P_scale)
                    win.addstr(pos.y - 1, x_end - len(text), ' ' * len(text), P_scale)
                    break
        except curses.error:
            pass

    return scope, n_lines + 3


def heatmap_pair_fg(screenState: ScreenState, pairs: dict, color, background_name: str = 'background'):
    """Pair of an rgb color on the background (a name of screenState.colors)"""
    key = ('fg', color, background_name)
    if key not in pairs:
        background = UIgraph.customColors_findByValue(screenState.cursesColors, screenState.colors[background_name])
        pairs[key] = UIgraph.addCustomColorTuple_FAST((tuple(color), background), screenState.cursesColors)
    return pairs[key]
