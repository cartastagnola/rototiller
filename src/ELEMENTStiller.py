from __future__ import annotations
import functools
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
import re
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

from src.TYPEStiller import Scope, ScopeActions, ScreenState, KeyboardState, TableSection
from src.UTILStiller import time_ago, human_mojo, human_int, Timer, truncate
from src.UTILStiller import parse_filter, filter_match  # the filter text (FILTER_HELP), also for the log search processes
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
                  P_text_field=None, C_selected=None, search=False, hint: str = None):
    """prompt text. search=True: the search prompt of its screen, / or ctrl-f moves the focus to
    it from anywhere in the screen (ui-rules, 4). hint: a short text of what the field accepts,
    mid_gray inside the empty field where the text goes, gone as soon as enter goes into the
    field (ui-rules 9)"""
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
    # every search: prompt reads the same text (parse_filter): the keys banner explains how (ui rule 3)
    label = pre_text.strip().rstrip(':')
    filter_syntax = label == 'filter' or (search and label == 'search')
    if filter_syntax:  # its section, named after it: the screen can add its lines to it
        screen_state.help_sections.setdefault(label, [])
    if search and scope is not screen_state.activeScope and screen_state.activeScope.is_inside(parent_scope):
        if keyboard_state.search:
            parent_scope.select_sub_scope(scope)
            screen_state.activeScope = scope
        else:
            # named after the prompt's label: search=/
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
        if search and filter_syntax:
            screen_state.footer_text += FILTER_HELP  # how to write a filter (rule 4)
        P_select = P_selected
        # an error stays until the text changes (a banner that saves from its field keeps the cursor there)
        if not scope.data["valid_data"]:
            if 'invalid_text' not in scope.data:
                scope.data['invalid_text'] = scope.data['prompt']
            elif scope.data['invalid_text'] != scope.data['prompt']:
                scope.data["valid_data"] = True
        if scope.data["valid_data"]:
            scope.data.pop('invalid_text', None)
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
    show_hint = bool(hint) and not prompt and not scope_state and field_length > 0
    if show_hint:  # where the text goes, cut at the end of the field; not while typing in it
        field_background = UIgraph.customColorsPairs_findByValue(screen_state.cursesColors, P_text_field)[1]
        mid_gray = UIgraph.customColors_findByValue(screen_state.cursesColors, screen_state.colors['mid_gray'])
        P_hint = UIgraph.addCustomColorTuple((mid_gray, field_background), screen_state.cursesColors)
        stdscr.addstr(pos.y, pos.x + len(pre_text), hint[:field_length], curses.color_pair(P_hint))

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


# the note of a table that highlights what a filter found (TableLook.highlight, ui rule 19): it
# comes with the table, in the keys banner of every screen that has one
HIGHLIGHT_NOTE = ("search: what it found is dark on white in the table, the <...> of a cell when it is in "
                  "the part that does not fit")


def filter_words(groups: list) -> list:
    """The texts a parsed filter (parse_filter) looks for, without the negated ones: what a table
    highlights (TableLook.highlight)"""
    return sorted({text for group in groups for negated, text in group if not negated}, key=len, reverse=True)


def highlight_spans(text: str, words: list) -> list:
    """Where the words are in the text, case-insensitive: (start, end) in characters, sorted, not
    overlapping (the longer word first, filter_words sorts them so)"""
    folded = text.casefold()
    if len(folded) != len(text):  # a character that casefolds to more (ß): positions by lower()
        folded = text.lower()
    taken = []
    for word in words:
        start = folded.find(word)
        while start != -1 and word:
            end = start + len(word)
            if all(end <= a or start >= b for a, b in taken):
                taken.append((start, end))
            start = folded.find(word, end)
    return sorted(taken)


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
                           empty_label: str = "no matching item", column_max: list = None, search: bool = True):
    """A search prompt with its dropdown menu attached under the input. Each option is
    (searchable_text, row, key); all whitespace-separated search terms must occur in its
    searchable text, without regard to case. The prompt and menu share one scope: type to filter,
    ↑↓ to move through the menu, enter to choose, esc to leave.
    The menu opens when the search has text, right under the text field box (after pre_text),
    its first column under the typed text; then the text field gets as long as the menu
    (prompt_length at least, also without a search), and the selection line of the prompt goes
    around both (ui-rules, 9). The rows alternate the two backgrounds of a table (create_tab).
    search=False: a selector, not the search prompt of its screen (/ does not go to it; one search
    prompt per screen, ui-rules 4)"""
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
        pre_text, prompt_length, P_text_color, True, False, search=search)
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
# the boxes beside a title, by what they say (ui rule 15): the pair of each kind
TAG_PAIRS = {'value': 'tag_value', 'type': 'tag_type', 'held by': 'tag_held', 'not known': 'tag_not_known',
             'flag': 'header', 'ok': 'xch', 'danger': 'error_white'}


def create_tag(scr, screenState: ScreenState, x: int, y: int, text: str, kind: str) -> int:
    """A box beside a title, like the title's, in the color of its kind (TAG_PAIRS: value, type,
    held by, not known, flag, ok, danger); returns where the next one goes (a space after it)"""
    create_text_double_space(scr, screenState, UIgraph.Point(x, y), text, screenState.colorPairs[TAG_PAIRS[kind]],
                             screenState.colors["background"], 3, True)
    return x + len(text) + 4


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


def color_legend_width(items: list) -> int:
    """Columns needed for a color legend: leading space, each '■ label' separated by
    HEATMAP_LEGEND_SPACE, and a trailing space"""
    if not items:
        return 0
    return 2 + sum(len(label) + 2 for _, label in items) + HEATMAP_LEGEND_SPACE * (len(items) - 1)


def table_rect_in(win, table_scope: Scope):
    """(left, top, width, height) of table_scope in win's coordinates, or None if not drawn"""
    data = getattr(table_scope, 'data', None)
    rect = data.get('table_rect') if isinstance(data, dict) else None
    if not rect:
        return None
    abs_x, abs_y, w, h = rect
    win_y, win_x = win.getbegyx()
    return abs_x - win_x, abs_y - win_y, w, h


def _draw_color_legend(win, screenState: ScreenState, y: int, right: int, x_min: int, items: list) -> bool:
    """Draw a color legend on row y ending before column right: a ■ in the color (None: the usual
    one of a table) and its label in title color. Returns True if drawn, False if skipped"""
    if not items or y < 0 or y >= win.getmaxyx()[0]:
        return False
    x = right - color_legend_width(items)
    if x < x_min:
        return False
    P_label, P_table = screenState.colorPairs["title"], screenState.colorPairs["tab_soft"]
    C_usual, C_back = curses.pair_content(P_table)
    try:
        win.addstr(y, x, ' ' * (right - x), curses.color_pair(P_label))
        x += 1
        for color, label in items:
            P_square = UIgraph.addCustomColorTuple((C_usual if color is None else color, C_back),
                                                   screenState.cursesColors)
            win.addstr(y, x, '■', curses.color_pair(P_square))
            win.addstr(y, x + 2, label, curses.color_pair(P_label))
            x += len(label) + 2 + HEATMAP_LEGEND_SPACE
    except curses.error:  # past the window edge
        pass
    return True


def create_table_color_legend(win, screenState: ScreenState, table_scope: Scope, items: list,
                              x_min: int = None) -> bool:
    """What the colors of the rows of a table mean, on the row right above it and aligned to its
    right edge (also when the table is in a derwin with gutters). items: [(color, label)]"""
    rect = table_rect_in(win, table_scope)
    if rect is None:
        return False
    left, top, w, _ = rect
    return _draw_color_legend(win, screenState, top - 1, left + w,
                              left if x_min is None else max(left, x_min), items)


def create_tab_titles(scr, screenState: ScreenState, scope: Scope, pos: UIgraph.Point, titles: list,
                      selected: int, max_width: int = None, P_selected=None, P_other=None,
                      color_legend: list = None, table_scope: Scope = None) -> int:
    """The titles of a tab selector (docs/ui-rules.md rule 2), drawn after the table they sit on:
    the ▀ under the selected title is the table's top border. When they do not fit max_width,
    the titles scroll so the selected one is always visible, and a fade (TAB_FADE) touches them on
    the side where there are more: on the right of the last one, on the left of the first one (the
    titles then start after it, else with the table). The first visible title is kept in
    scope.data, so the titles move only when the selection leaves the view.
    When table_scope is given, max_width is clamped to its drawn right edge; when color_legend is
    given, it is drawn right-aligned on the tabs' text row (leaving room for the tabs when >= 40).
    Returns the x after the last thing drawn (for a status next to the tabs)."""
    if table_scope is not None:
        rect = table_rect_in(scr, table_scope)
        if rect is not None:
            room = max(0, rect[0] + rect[2] - pos.x)
            max_width = room if max_width is None else min(max_width, room)
    if max_width is None:
        max_width = max(0, scr.getmaxyx()[1] - pos.x - 2)
    if color_legend:
        legend_w = color_legend_width(color_legend)
        tabs_max = max_width - legend_w - 2 if max_width - legend_w - 2 >= 40 else max_width
    else:
        tabs_max = max_width

    P_selected = P_selected if P_selected is not None else screenState.colorPairs["xch"]
    P_other = P_other if P_other is not None else screenState.colorPairs["title"]
    P_tab_soft = screenState.colorPairs["tab_soft"]
    C_background = screenState.colors["background"]

    n = len(titles)
    selected = selected % n
    widths = [len(t) + 2 for t in titles]  # create_text_double_space adds a space on each side
    key = 'tab_titles_first'

    if sum(widths) <= tabs_max:
        first, last, arrows = 0, n - 1, False
    else:
        arrows = True
        avail = tabs_max - 2 * len(TAB_FADE)  # a fade on each side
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

    # screenState.colors are curses color numbers: their RGB, to fade one into the other
    def rgb(color_name):
        return UIgraph.customColors_findByValue(screenState.cursesColors, screenState.colors[color_name])

    def draw_fade(side: str, x_fade: int):
        """the fade from x_fade, as tall as the tabs: ▄ on the lower half of their first row, █ on
        their text row, ▀ on the table's top border (its lower half stays the border's color)"""
        white, background, border = rgb("white"), rgb("background"), rgb("tab_soft")
        levels = TAB_FADE[::-1] if side == 'L' else TAB_FADE  # the gray next to the titles
        for i, level in enumerate(levels):
            fg = tuple(round(b + (w - b) * level) for w, b in zip(white, background))
            UIgraph.addCustomColor(fg, screenState.cursesColors)
            for row, (ch, bg) in enumerate((('▄', background), ('█', background), ('▀', border))):
                P = UIgraph.addCustomColorTuple((fg, bg), screenState.cursesColors)
                try:
                    scr.addstr(pos.y + row, x_fade + i, ch, curses.color_pair(P))
                except curses.error:  # the last cell of the window
                    pass

    x = pos.x  # the first title starts with the table, after the left fade when there is one
    if arrows and first > 0:
        draw_fade('L', x)
        x += len(TAB_FADE)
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
    if arrows and last < n - 1:
        draw_fade('R', x)
        x += len(TAB_FADE)
    if color_legend:
        if table_scope is not None:
            create_table_color_legend(scr, screenState, table_scope, color_legend, x_min=x + 2)
        else:
            _draw_color_legend(scr, screenState, pos.y + 1, pos.x + max_width, x + 2, color_legend)
    return x


# The fade that touches the tab titles on the side where there are more out of view: the white of
# each column of the right one, faded into the background (1 white, 0 the background), from the
# titles out; the left one mirrored. In half blocks (▄ █ ▀), drawn by the terminal aligned with
# the half blocks of the tabs (a glyph of the font, ◣, has another size in every terminal)
TAB_FADE = (0.25, 0.55, 1)


# --- tables ---------------------------------------------------------------------------------------
# create_table draws a table from what it shows (TableSource) and how it looks (TableLook); its
# parts: table_rows (the rows in one form), table_columns (which columns fit, their widths),
# table_window (the visible rows), table_move (the cursor), draw_table_rows. create_tab is the
# old signature over it

TABLE_COLUMN_SEPARATOR = 3  # columns after a column; the first column has two of them
TABLE_LEGEND_ROWS = 3  # the legend: its top border, the titles, its bottom border
ID_COLUMN_WIDTH = 15  # a column of ids (hashes, coin ids, addresses) without a width: its width, cut with <...>
ID_TEXT = re.compile(r'(0x)?[0-9a-fA-F]{32,}|[a-z][a-z:]{0,15}1[02-9ac-hj-np-z]{38,}')  # hex, or bech32m (xch1, nft1)


# TableSection (a row that is the title of a section) is in TYPEStiller: the data modules make it too


def is_table_section(row) -> bool:
    return bool(row) and isinstance(row[0], TableSection)


@dataclass
class TableSource:
    """What a table shows. rows: a list of rows (of columns with transpose); keys: one per row,
    given to the activation on enter; colors: the text color of each cell (None: the table's).
    Or loader: a WDB.DataChunkLoader, the rows it has loaded, and parser (rows -> rows, keys).
    fixed: this list (of rows, or the one the loader gives) never changes, other rows come as another list: a table of thousands of rows
    then looks only at the ones on the screen, not at all of them every frame"""
    rows: list = None
    keys: list = None
    colors: list = None
    transpose: bool = False
    loader: object = None
    parser: Callable = None
    fixed: bool = False
    sort_keys: list = None  # opt-in sorting (s, S): one tuple of sort values per row, one value per column
    #   (a number, a text or None, which goes last); ignored with a loader: it has only part of the rows


def table_sort_default_desc(sort_keys: list, col: int) -> bool:
    """A column of numbers sorts from the biggest first, the others A to Z"""
    value = next((k[col] for k in sort_keys if k[col] is not None), None)
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def table_sort_order(sort_keys: list, col: int, desc: bool) -> list:
    """The row indexes sorted by column col: None always last, text without case, ties in the order they had"""
    have = [i for i, k in enumerate(sort_keys) if k[col] is not None]
    none = [i for i, k in enumerate(sort_keys) if k[col] is None]

    def value(i):
        v = sort_keys[i][col]
        return v.casefold() if isinstance(v, str) else v
    try:
        have.sort(key=value, reverse=desc)  # stable also in reverse
    except TypeError:  # numbers and texts in one column
        have.sort(key=lambda i: str(sort_keys[i][col]).casefold(), reverse=desc)
    return have + none


def table_sort_step(scope, keyboardState, sort_keys: list, n_cols: int) -> tuple:
    """s: the next column (the first time the first one), S: the other direction. Returns
    (column or None, descending, changed); the cursor goes to the first row when it changed"""
    col, desc = scope.data.get('sort_col'), scope.data.get('sort_desc', False)
    usable = [c for c in range(n_cols) if any(k[c] is not None for k in sort_keys)]
    changed = False
    if 's' in keyboardState.keys and usable:
        later = [c for c in usable if col is None or c > col]
        col = later[0] if later else usable[0]
        desc, changed = table_sort_default_desc(sort_keys, col), True
    elif 'S' in keyboardState.keys and usable:
        if col is None:
            col, desc = usable[0], not table_sort_default_desc(sort_keys, usable[0])
        else:
            desc = not desc
        changed = True
    if changed:
        scope.cursor = 0
        scope.data['idx_first_element'] = 0
    scope.data['sort_col'], scope.data['sort_desc'] = col, desc
    return col, desc, changed


@dataclass
class TableLook:
    """How a table looks and moves. legend: the column titles (None: no legend rows); widths: a
    fixed width or None, per column; max_widths: a hard upper cap in characters per column that
    never expands even when space is left (None: no extra cap); formatters: a function or None, per column; background_like:
    {row: row}, a row drawn with the background of another; P_frame, P_row_select: the pairs of
    the selection frame and of the selected row while the table is active, in place of green;
    cycle: ↑ on the first row goes to the last and ↓ on the last to the first, or they stop at
    the ends (None: on for a list, off for a chunk loader); row_height: the lines of a row, its
    text on the middle one; highlight: texts shown in the filter_match color where a cell has
    them, case-insensitive (filter_words: what a filter prompt found), or its <...> when they are
    in the part of the cell cut away; not None, the table adds HIGHLIGHT_NOTE to the keys banner;
    highlight_columns: the columns highlight looks in (the one a filter searched), None: all;
    marked_rows: the rows (indexes) drawn dark on white, the filter_match color, the whole row
    (e.g. the lines of a reorg in the live log), except the selected one while the table is active;
    half_rows: a row is 2 lines tall, its text line with half a
    line above and half below (▄ and ▀, shared by two rows in a row), one more line after the
    last row (row_height is not used); the rows start on the dark shade, so the half lines of the
    first one show on the table background; C_outside: the color around the table (a curses color),
    the background of the half blocks above the legend: None, the screen background (a table in a
    banner: the banner color)"""
    legend: list = None
    widths: list = None
    formatters: list = None
    background_like: dict = None
    P_frame: int = None
    P_row_select: int = None
    cycle: bool = None
    row_height: int = 1
    cell_attrs: dict = None  # {(row, column): curses attribute}: the underline of a link (rule 17)
    highlight: list = None
    highlight_columns: set = None  # the columns (indexes) highlight looks in: None, all
    marked_rows: set = None
    home_last: bool = False  # 0 or home go to the last row (the newest line of a log), not the first
    half_rows: bool = False
    C_outside: int = None
    max_widths: list = None


def table_pitch(look: TableLook) -> tuple:
    """The lines of a row of the table, and the lines after its last row (the ▀ of half rows)"""
    return (2, 1) if look.half_rows else (look.row_height, 0)


@dataclass
class TableColumns:
    """The columns of a table drawn at its width: shown, their indexes (the first one always, then
    from the horizontal scroll on, as many as fit); starts, their x; widths, their width with the
    separator (the text is cut 2 columns before)"""
    shown: list
    starts: list
    widths: list
    cursor_x: int
    hidden_left: bool = False  # columns after the first one scrolled out on the left (❮ in the legend)
    hidden_right: bool = False  # columns that do not fit on the right (❯ in the legend)


def table_rows(source: TableSource):
    """The rows of a table in one form: (rows, keys, colors, total, first_idx). total: the rows
    of the whole list (a loader has more than the loaded ones); first_idx: the index of rows[0]"""
    if source.loader:
        rows, first_idx = source.loader.get_items_hot_chunks()
        if not source.fixed:  # a fixed list has no row to come, and stays the same list
            rows = [row for row in rows if row is not None]
        keys = source.keys
        if source.parser is not None:
            rows, keys = source.parser(rows)
        return rows, keys, source.colors, source.loader.total_row_count, first_idx
    rows, colors = source.rows, source.colors
    if not rows:
        return [], source.keys, colors, 0, 0
    if source.transpose:
        rows = transpose_table(rows)
        colors = transpose_table(colors) if colors else colors
    return rows, source.keys, colors, len(rows), 0


def table_tree_marks(rows) -> dict:
    """{row index: '│' or '└'}: the rows of a section with a tree, └ on its last one"""
    marks = {}
    tree = False
    for i, row in enumerate(rows):
        if is_table_section(row):
            if marks and tree and marks.get(i - 1) == '│':
                marks[i - 1] = '└'
            tree = row[0].tree
        elif tree:
            marks[i] = '│'
    if marks:
        last = max(marks)
        if marks[last] == '│' and (last == len(rows) - 1 or is_table_section(rows[last + 1])):
            marks[last] = '└'
    return marks


def table_texts(rows, formatters, first: int = 0, marks: dict = None, titles: bool = True) -> list:
    """The text of each cell of rows (rows[0] is the row first of the table): the formatters,
    the floats rounded; the first cell of a row in a tree with its branch. A section: its title
    (titles False: an empty list, for the widths of the columns: a title goes across them)"""
    marks = marks or {}
    texts = []
    for i, row in enumerate(rows):
        if is_table_section(row):
            texts.append([row[0].title] + [''] * (len(row) - 1) if titles else [])
            continue
        text = cast_table_items_to_string([row], formatters)[0]
        if first + i in marks:
            text[0] = f"  {marks[first + i]} {text[0]}"
        texts.append(text)
    return texts


def id_columns(texts, n: int) -> list:
    """The columns of ids: at least one cell is a hash, a coin id or an address (ID_TEXT), and
    every cell wider than ID_COLUMN_WIDTH is one (a short text, None or '-', can be among them)"""
    ids = []
    for i in range(n):
        found = False
        for row in texts:
            cell = row[i].lstrip(' │└') if i < len(row) else ''
            if len(cell) <= ID_COLUMN_WIDTH:
                continue
            if not ID_TEXT.fullmatch(cell):
                break
            found = True
        else:
            if found:
                ids.append(i)
    return ids


def table_columns(texts, legend, widths, table_width: int, cursor_x: int, max_widths=None) -> TableColumns:
    """Which columns fit table_width and how wide they are. A column is as wide as its longest
    text (at most 2/3 of the table), its fixed width or its legend; the first one always shows,
    then the columns from cursor_x on (the horizontal scroll), the last ones dropped until they
    fit. Two columns that do not fit: the second one shrinks (its text cut) before it goes.
    The space left grows the fixed width columns, up to their longest text. A column of ids
    (id_columns) without a width is ID_COLUMN_WIDTH wide, as a fixed width: it shows whole only
    when all the columns fit (ui rule 16). max_widths: optional hard upper cap per column."""
    texts = [row for row in texts if row]
    n = len(texts[0]) if texts else len(legend or [])
    longest = [max([len(row[i]) for row in texts] + [0]) for i in range(n)]
    widths = list(widths) if widths else [None] * n
    for i in id_columns(texts, n):
        if widths[i] is None:
            widths[i] = ID_COLUMN_WIDTH
    max_text = int(table_width * (2 / 3))
    if max_widths is not None:
        caps = list(max_widths) + [None] * max(0, n - len(max_widths))
        dims = []
        for i in range(n):
            cap = min(max_text, caps[i]) if caps[i] else max_text
            dims.append(min(widths[i], cap) if widths[i] else min(longest[i], cap))
    else:
        caps = None
        dims = [widths[i] if widths[i] else min(longest[i], max_text) for i in range(n)]
    if legend is not None:
        dims = [max(d, len(title)) for d, title in zip(dims, legend)]
    dims = [d + TABLE_COLUMN_SEPARATOR * (2 if i == 0 else 1) for i, d in enumerate(dims)]

    cursor_x = max(0, min(cursor_x, n - 2))
    shown = [0] + list(range(1 + cursor_x, n))
    total = sum(dims[i] for i in shown)
    if total > table_width:
        while total > table_width and len(shown) > 2:
            total -= dims[shown.pop()]
        excess = total - table_width
        if excess > 0 and len(shown) == 2:
            min_width = 10 + TABLE_COLUMN_SEPARATOR
            if legend is not None:
                min_width = max(min_width, len(legend[shown[1]]) + TABLE_COLUMN_SEPARATOR)
            if dims[shown[1]] - excess >= min_width:
                dims[shown[1]] -= excess
                total -= excess
            else:
                total -= dims[shown.pop()]
    else:
        fixed = [i for i in shown if widths[i]]
        if fixed:
            per_column = (table_width - total - TABLE_COLUMN_SEPARATOR * 2) // len(fixed)
            for i in fixed:
                # up to its longest text, never below its width or its legend, with the separator
                ceiling = longest[i] + 2
                if caps is not None and caps[i]:
                    title_len = len(legend[i]) if legend is not None else 0
                    cap_dim = max(caps[i], title_len) + TABLE_COLUMN_SEPARATOR * (2 if i == 0 else 1)
                    ceiling = min(ceiling, cap_dim)
                dims[i] = max(dims[i], min(dims[i] + max(per_column, 0), ceiling))
            total = sum(dims[i] for i in shown)

    # the space left, spread between the columns after the first one
    spread = (table_width - total) // (n - 1) if n > 1 else 0
    starts = [1]
    if len(shown) > 1:
        starts.append(1 + dims[shown[0]])
        for i in shown[1:-1]:
            starts.append(starts[-1] + dims[i] + spread)
    return TableColumns(shown, starts, [dims[i] for i in shown], cursor_x,
                        hidden_left=cursor_x > 0 and n > 1, hidden_right=bool(shown) and shown[-1] < n - 1)


def table_window(cursor: int, first: int, visible: int, total: int, is_section=None):
    """The first and the last (excluded) visible row: the cursor always in view, and no empty
    rows at the end while rows above are hidden (after a resize, or fewer rows). is_section(i):
    the section titles right above the window come into it while the cursor stays in view, so
    a title that can not be selected (the first row of the table) shows again on the way up"""
    first, last, _ = recalcultate_first_and_last_element(cursor, first, visible)
    if first > 0 and last > total:
        first = max(min(cursor, total - visible), 0)
        last = first + visible
    while is_section is not None and first > 0 and cursor < first - 1 + visible and is_section(first - 1):
        first -= 1
        last -= 1
    return first, last


def table_move(scope: Scope, keyboardState, rows, total: int, first_idx: int, page: int, cycle: bool,
               home_last: bool = False):
    """The cursor of an active table: page up and down by page, 0 or home to the first row, or the
    last one with home_last (they stop at the ends, only ↑↓ go round when cycle); a section row is
    skipped, in the direction of the move"""
    # the direction of the move, before the cursor goes round: ↑↓ move it after the screen is
    # drawn (from where it was in the last frame, -1 above the first row), the page keys here
    step = -1 if scope.cursor < scope.data.get('table_last_cursor', scope.cursor) else 1
    if total and (keyboardState.pageUp or keyboardState.pageDown or keyboardState.home):
        step = -1 if keyboardState.pageUp or (keyboardState.home and home_last) else 1
        if keyboardState.home:
            scope.cursor = total - 1 if home_last else 0
        elif keyboardState.pageUp:
            scope.cursor = max(0, scope.cursor - page)
        else:
            scope.cursor = min(total - 1, scope.cursor + page)
    scope.update_no_sub(total, circular=cycle)
    if not total:
        return
    for _ in range(total):
        local = scope.cursor - first_idx
        if not (0 <= local < len(rows) and is_table_section(rows[local])):
            break
        nxt = scope.cursor + step
        if cycle:
            nxt %= total
        elif not 0 <= nxt < total:
            step = -step  # the end: back the other way
            nxt = scope.cursor + step
        scope.cursor = nxt
    scope.data['table_last_cursor'] = scope.cursor


def create_table(scr, screenState: ScreenState, parent_scope: Scope, tab_name: str,
                 source: TableSource, look: TableLook, position: UIgraph.Point, size: UIgraph.Point,
                 keyboardState, activation, prepped_scope: Scope = None, no_cache: bool = False) -> Scope:
    """A table (docs/ui-rules.md): source, the rows; look, how it looks and moves. As wide as the
    screen from position.x; size.y rows high at most, the legend included. activation: on enter,
    (scope, screenState, key of the row). prepped_scope: a scope the screen made (named
    {parent_scope.id}_{tab_name}). no_cache: the column widths again every frame"""
    tab_name = f"{parent_scope.id}_{tab_name}"
    if tab_name not in screenState.scopes and prepped_scope is None:
        scope = Scope(tab_name, parent_scope.screen, screenState)
        scope.parent_scope = parent_scope
        scope.main_scope = parent_scope
        scope.exec = ScopeActions.activate_scope
        parent_scope.sub_scopes[tab_name] = scope
        scope.visible = True
        scope.exec_own = activation
    scope: Scope = screenState.scopes[tab_name]
    scope.set_visible()
    scope.base_point = position

    rows, keys, colors, total, first_idx = table_rows(source)
    legend = look.legend
    active = scope is screenState.activeScope
    n_cols = len(legend) if legend is not None else (len(rows[0]) if rows else 0)
    sortable = bool(source.sort_keys) and not source.loader and len(source.sort_keys) == len(rows) \
        and total > 0 and n_cols > 0 and all(len(k) == n_cols for k in source.sort_keys)
    sort_col, sort_desc, sort_changed = None, False, False
    if sortable:
        if active:
            sort_col, sort_desc, sort_changed = table_sort_step(scope, keyboardState, source.sort_keys, n_cols)
            screenState.footer_text += "| sort=s | reverse=S "
        else:
            sort_col, sort_desc = scope.data.get('sort_col'), scope.data.get('sort_desc', False)
    if sortable and sort_col is not None and 0 <= sort_col < n_cols:
        # the sorted rows are one list as long as the rows and the sort do not change (a fixed table keeps its rows)
        kept = scope.data.get('table_sorted')
        sort_state = (sort_col, sort_desc, id(source.sort_keys) if source.fixed else tuple(source.sort_keys))
        if kept is None or (kept[0] is not rows if source.fixed else False) or kept[1] != sort_state:
            order = table_sort_order(source.sort_keys, sort_col, sort_desc)
            kept = (rows, sort_state, [rows[i] for i in order],
                    [keys[i] for i in order] if keys and len(keys) == len(rows) else keys,
                    [colors[i] for i in order] if colors and len(colors) == len(rows) else colors)
            scope.data['table_sorted'] = kept
        rows, keys, colors = kept[2:]
        legend = list(legend) if legend is not None else None
        if legend is not None:
            legend[sort_col] = f"{legend[sort_col]} {'▼' if sort_desc else '▲'}"
    else:
        sort_col = None
    if look.highlight is not None and HIGHLIGHT_NOTE not in screenState.help_notes:  # ui rule 19
        screenState.help_notes.append(HIGHLIGHT_NOTE)
    cycle = look.cycle if look.cycle is not None else not source.loader
    kept = scope.data.get('table_fixed') if source.fixed else None  # (the rows, their marks)
    same_rows = kept is not None and kept[0] is rows
    marks = kept[1] if same_rows else table_tree_marks(rows)
    scope.data['table_fixed'] = (rows, marks) if source.fixed else None

    # an empty table has nothing to open: no activation (enter on the "empty table" row crashed
    # the watchlist); it comes back with the first row
    if total:
        if scope.exec_own is None and scope.data.get('activation') is not None:
            scope.exec_own = scope.data.pop('activation')
    elif scope.exec_own is not None:
        scope.data['activation'] = scope.exec_own
        scope.exec_own = None

    # the keys
    exec_args = [screenState]
    if active:
        page_height = min(size.y, scr.getmaxyx()[0] - position.y - 1)
        pitch, extra = table_pitch(look)
        page = max(1, (page_height - 1 - extra - (TABLE_LEGEND_ROWS if legend is not None else 0)) // pitch)
        table_move(scope, keyboardState, rows, total, first_idx, page, cycle, look.home_last)
        screenState.scope_exec_args = exec_args
        screenState.footer_text += f"| copy=y | page=pgup pgdn | {'last' if look.home_last else 'top'}=0 "
    cursor = scope.cursor
    if source.loader:
        source.loader.update_offset(cursor)

    shown_rows = rows if rows else [["empty table"] + [''] * (len(legend) - 1 if legend else 0)]

    # the geometry: as wide as the window from position.x, not past its bottom
    parent_h, parent_w = scr.getmaxyx()
    parent_y, parent_x = scr.getbegyx()
    width = parent_w - position.x - 2  # the frame on the right
    height = min(size.y, parent_h - position.y - 1)
    legend_rows = TABLE_LEGEND_ROWS if legend is not None else 0
    visible_lines = height - 1 - legend_rows  # the last line: the end of the table
    pitch, extra = table_pitch(look)
    visible = max((visible_lines - extra) // pitch, 1)  # rows (draw_table_rows skips one that does not fit)

    # the columns: again only when the rows, the width or the horizontal scroll change
    snapshot = None if source.fixed else [tuple(row) for row in shown_rows]
    columns_key = (width, scope.cursor_x, sort_col, sort_desc,
                   tuple(look.max_widths) if look.max_widths else None)
    columns: TableColumns = scope.data.get('table_columns')
    if (no_cache or columns is None or screenState.screen_resized
            or (not same_rows if source.fixed else scope.data.get('table_snapshot') != snapshot)
            or scope.data.get('table_columns_key') != columns_key):
        columns = table_columns(table_texts(shown_rows, look.formatters, first_idx, marks, titles=False), legend,
                                look.widths, width, scope.cursor_x, look.max_widths)
        scope.cursor_x = columns.cursor_x
        scope.data['table_columns'] = columns
        scope.data['table_snapshot'] = snapshot
        scope.data['table_columns_key'] = (width, scope.cursor_x, sort_col, sort_desc,
                                           tuple(look.max_widths) if look.max_widths else None)
    if sort_changed and sort_col and sort_col not in columns.shown:  # the sorted column comes into view
        scope.cursor_x = sort_col - 1
        columns = table_columns(table_texts(shown_rows, look.formatters, first_idx, marks, titles=False), legend,
                                look.widths, width, scope.cursor_x, look.max_widths)
        scope.cursor_x = columns.cursor_x
        scope.data['table_columns'] = columns
        scope.data['table_columns_key'] = (width, scope.cursor_x, sort_col, sort_desc,
                                           tuple(look.max_widths) if look.max_widths else None)

    # the visible rows
    first, last = table_window(cursor, scope.data.get('idx_first_element', 0), visible, total,
                               lambda i: 0 <= i - first_idx < len(rows) and is_table_section(rows[i - first_idx]))
    scope.data['idx_first_element'] = first
    # when the visible rows move, ncurses sees the same lines on other rows and scrolls that part
    # of the terminal, then repaints: between the two the old selected row flashes one row away
    # from where the new one is. redrawln makes it send the rows again instead (rule 13)
    if scope.data.get('drawn_first_element', first) != first:
        try:
            scr.redrawln(position.y, min(height + 1, parent_h - position.y))
        except curses.error:
            pass
    scope.data['drawn_first_element'] = first

    if height < legend_rows + 2:  # no room for a row and the end line: not drawn (it would go past the window)
        scope.data['selected_key'] = None
        if active:
            exec_args.append(None)  # enter: nothing is selected
        return scope

    table = scr.subwin(height, width, position.y + parent_y, position.x + parent_x)
    table.bkgd(' ', curses.color_pair(screenState.colorPairs["tab_soft"]))
    scope.data['table_rect'] = (position.x + parent_x, position.y + parent_y, width, height)

    # the frame of the selected table
    if scope.selected():
        P_frame = screenState.colorPairs["win_selected"]
        if active:
            P_frame = screenState.colorPairs["body"] if look.P_frame is None else look.P_frame
        scr.addstr(position.y + height, position.x, '▀' * width, curses.color_pair(P_frame))
        scr.addstr(position.y + height, position.x + width, '▘', curses.color_pair(P_frame))
        for i in range(height):
            scr.addstr(position.y + i, position.x + width, '▌', curses.color_pair(P_frame))

    if active and (columns.hidden_left or columns.hidden_right):  # ui rule 16
        screenState.footer_text += "| columns=←→ "
    if legend is not None:
        draw_table_legend(table, screenState, [legend[i] for i in columns.shown], columns, width, look.C_outside)
    selected_row, drawn = draw_table_rows(table, screenState, shown_rows, colors, look, columns, marks,
                                          first - first_idx, last - first_idx, cursor - first_idx, first_idx,
                                          legend_rows, width, active)
    scope.data['selected_key'] = (keys[cursor - first_idx]
                                  if rows and keys and 0 <= cursor - first_idx < len(keys) else None)
    if active and selected_row is not None and rows:
        exec_args.append(keys[cursor - first_idx] if keys else None)
    draw_table_end(table, screenState, total, visible, visible_lines, first, legend_rows,
                   legend_rows + drawn * pitch + (extra if drawn else 0), height, width)

    # y: the copy banner, with all the columns of the row (also those that do not fit, ui rule 14)
    copy_scope = screenState.scopes['copy']
    if selected_row is not None and rows and (
            (keyboardState.yank and active) or (scope.selected() and screenState.activeScope == copy_scope)):
        def copy_action():
            create_copy_banner(table, screenState, scope, list(selected_row), False)
        screenState.pending_action.append([1, copy_action])
    return scope


def draw_table_legend(table, screenState: ScreenState, titles: list, columns: TableColumns, width: int,
                      C_outside: int = None):
    """The legend: the column titles on the light background, half blocks above and under (above
    on C_outside, the color around the table: the screen background by default)"""
    P_border = UIgraph.addCustomColorTuple(
        (screenState.colors["tab_soft"], C_outside or screenState.colors["background"]), screenState.cursesColors)
    table.attron(curses.color_pair(P_border) | curses.A_BOLD)
    table.addstr(0, 0, '▄' * width)
    table.addstr(2, 0, '▀' * width)
    table.attron(curses.color_pair(screenState.colorPairs["tab_soft"]))
    table.addstr(1, 0, ' ' * width)
    for title, x in zip(titles, columns.starts):
        table.addstr(1, x, str(title))
    # the columns out of view, in white: ❮ where they are scrolled out, after the first column; ❯ at the end
    P_arrow = UIgraph.addCustomColorTuple((screenState.colors["white"], screenState.colors["tab_soft"]),
                                          screenState.cursesColors)
    if columns.hidden_left and len(columns.starts) > 1:
        table.addstr(1, columns.starts[1] - 2, '❮', curses.color_pair(P_arrow) | curses.A_BOLD)
    if columns.hidden_right:
        table.addstr(1, width - 2, '❯', curses.color_pair(P_arrow) | curses.A_BOLD)
    table.attroff(curses.A_BOLD)


CUT_MARK = "<...>"  # where cut_cell_text took a part of a cell away


def char_width(ch: str) -> int:
    """Columns of one character (text_width)"""
    if ch in '‍︎️' or unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ('W', 'F') else 1


def take_width(text: str, width: int, from_end: bool = False) -> str:
    """The start (or the end) of text in at most width columns"""
    taken, used = [], 0
    for ch in (reversed(text) if from_end else text):
        used += char_width(ch)
        if used > width:
            break
        taken.append(ch)
    return ''.join(reversed(taken) if from_end else taken)


def cut_cell_text(text: str, room: int) -> str:
    """The text of a cell in room columns (text_width: an emoji takes 2): the start and the end
    with <...> between. Without the emoji selectors, as pad_text: ncurses counts ⏲️ as 1 column, the
    terminal draws it in 2, and the rest of the row (the frame of the table) would move by one"""
    text = text.replace('️', '').replace('︎', '')
    width = len(text) if text.isascii() else text_width(text)
    if width <= room:
        return text
    if room > 10:
        return take_width(text, room - 10) + CUT_MARK + take_width(text, 5, from_end=True)
    if room > len(CUT_MARK):
        return take_width(text, room - len(CUT_MARK)) + CUT_MARK
    return "." * room


def draw_table_rows(table, screenState: ScreenState, rows, colors, look: TableLook, columns: TableColumns,
                    marks: dict, start: int, stop: int, selected: int, first_idx: int, top: int,
                    width: int, active: bool):
    """The rows start to stop (indexes in rows) from the line top, on two backgrounds in turn; the
    selected one green while the table is active. Returns the selected row (None: not in view,
    or a section) and the number of rows drawn"""
    C_bk = [screenState.colors["tab_soft"], screenState.colors["tab_dark"]]
    P_bk = [screenState.colorPairs["tab_soft"], screenState.colorPairs["tab_dark"]]
    P_select = screenState.colorPairs["tab_select"]
    if active and look.P_row_select is not None:
        P_select = look.P_row_select
    background_like = look.background_like or {}
    selected_row = None
    start = max(start, 0)
    texts = table_texts(rows[start:stop], look.formatters, first_idx + start, marks)
    pitch, extra = table_pitch(look)
    max_lines = table.getmaxyx()[0]
    # half rows: the color above the row, the table background over the first one; they start
    # on the dark shade, else the half lines of the first row are the color of the background
    bg_table = curses.pair_content(screenState.colorPairs["tab_soft"])[1]
    bg_above = bg_table
    first_shade = 1 if look.half_rows else 0
    P_match = screenState.colorPairs.get("filter_match")
    drawn = 0
    for line, (i, row, text) in enumerate(zip(range(start, stop), rows[start:stop], texts)):
        row_top = top + line * pitch
        if row_top + pitch + extra > max_lines:
            break  # a row that does not fit whole is not drawn: it would go past the window
        drawn += 1
        y = row_top + (1 if look.half_rows else pitch // 2)  # the text on the middle line of the row
        shade = first_shade + line + background_like.get(i + first_idx, i + first_idx) - (i + first_idx)
        C_row, P_row_n = C_bk[shade % 2], P_bk[shade % 2]
        section = is_table_section(row)
        on_white = False
        if i == selected and not section:
            selected_row = row
            if active:
                P_row_n = P_select
        if look.marked_rows and (i + first_idx) in look.marked_rows and P_match is not None \
                and not (i == selected and active):
            P_row_n, on_white = P_match, True
        P_row = curses.color_pair(P_row_n)
        if look.half_rows:
            bg_row = curses.pair_content(P_row_n)[1]
            draw_half_line(table, screenState, row_top, width, '▄', bg_row, bg_above)
            bg_above = bg_row
            table.attron(P_row)
            table.addstr(y, 0, ' ' * width)
        else:
            table.attron(P_row)
            for row_line in range(row_top, row_top + pitch):
                table.addstr(row_line, 0, ' ' * width)
        if section:  # its title, white bold, from the first column
            P_title = UIgraph.addCustomColorTuple((screenState.colors["white"], C_row), screenState.cursesColors)
            table.attron(curses.color_pair(P_title) | curses.A_BOLD)
            table.addstr(y, columns.starts[0], cut_cell_text(text[0], width - columns.starts[0] - 1))
            table.attroff(curses.A_BOLD)
            table.attron(P_row)
            continue
        for col, x, col_width in zip(columns.shown, columns.starts, columns.widths):
            color = colors[i][col] if colors and i < len(colors) and colors[i] else None
            if color is not None and (i != selected or not active) and not on_white:
                pair = color if isinstance(color, tuple) else (color, C_row)
                table.attron(curses.color_pair(UIgraph.addCustomColorTuple(pair, screenState.cursesColors)))
            attr = (look.cell_attrs or {}).get((i + first_idx, col), 0)
            if attr:
                table.attron(attr)
            cell = cut_cell_text(text[col], col_width - 2)
            table.addstr(y, x, cell)
            if attr:
                table.attroff(attr)
            if look.highlight and P_match is not None and (look.highlight_columns is None
                                                           or col in look.highlight_columns):  # the found words again, in their color
                for a, b in cell_highlight_spans(text[col], cell, look.highlight):
                    table.addstr(y, x + text_width(cell[:a]), cell[a:b], curses.color_pair(P_match) | curses.A_BOLD)
            table.attron(P_row)
    if look.half_rows and drawn:  # the half line under the last row
        draw_half_line(table, screenState, top + drawn * pitch, width, '▀', bg_above, bg_table)
    return selected_row, drawn


def cell_highlight_spans(full: str, cell: str, words: list) -> list:
    """What to highlight in a cell (cell: the full text as cut_cell_text shows it): the words
    found in it, and the <...> of the cut when the full text has more of them than the cell shows
    (a word in the part cut away, or cut in two)"""
    spans = highlight_spans(cell, words)
    marker = cell.find(CUT_MARK)
    if cell != full and marker != -1 and len(highlight_spans(full, words)) > len(spans):
        end = marker + len(CUT_MARK)
        if all(end <= a or marker >= b for a, b in spans):
            spans.append((marker, end))
    return spans


def draw_half_line(table, screenState: ScreenState, y: int, width: int, char: str, fg: int, bg: int):
    """A line of half blocks (▄ or ▀) between two half rows of a table: fg and bg are curses color
    numbers (curses.pair_content), the half block in fg"""
    pair = UIgraph.addCustomColorTuple((fg, bg), screenState.cursesColors)
    try:
        table.addstr(y, 0, char * width, curses.color_pair(pair))
    except curses.error:  # the last cell of the window
        pass


def draw_table_end(table, screenState: ScreenState, total: int, visible: int, lines: int, first: int,
                   top: int, end: int, height: int, width: int):
    """The scroll bar on the right, when there are more rows than fit (visible rows, on lines),
    and the ╱ lines from end to the last line of the table"""
    steps = total - visible
    if steps > 0:
        bar_size = max(lines - steps, 1)
        bar_at = floor(first / steps * min(steps, lines - 1))
        for i in range(lines):
            P = "tab_dark" if bar_at <= i < bar_at + bar_size else "tab_soft_bg"
            table.attron(curses.color_pair(screenState.colorPairs[P]))
            table.addstr(top + i, width - 1, '█')
    table.attron(curses.color_pair(screenState.colorPairs["tab_soft_bg"]) | curses.A_BOLD)
    for y in range(end, height):
        try:
            # TAB_END_CHAR: ╱, or / if a terminal is slow to draw it (GNOME Terminal was)
            table.addstr(y, 0, TAB_END_CHAR * width)
        except curses.error:  # the last cell of the window
            pass
    table.attroff(curses.A_BOLD)


def create_tab(scr, screenState: ScreenState, parent_scope: Scope, tab_name: str, dataTable,
               data_table_keys: List[str], data_table_color, transpose: bool, position: UIgraph.Point,
               size: UIgraph.Point, keyboardState, scope_activation_func, active=False,
               multipleSelection=False, data_table_legend=None, column_widths=None, formatters=None,
               chunk_loader: WDB.DataChunkLoader = None, chunk_data_parser=None, prepped_scope=None,
               no_cache=False, background_like=None, P_frame=None, P_row_select=None, cycle=None,
               row_height=1, marked_rows=None, home_last=False, highlight=None, highlight_columns=None,
               C_outside=None):
    """The old signature of create_table (the screens move to it one at a time). active and
    multipleSelection are not used"""
    source = TableSource(dataTable, data_table_keys, data_table_color, transpose, chunk_loader, chunk_data_parser)
    look = TableLook(data_table_legend, column_widths, formatters, background_like, P_frame, P_row_select, cycle,
                     row_height, marked_rows=marked_rows, home_last=home_last, highlight=highlight,
                     highlight_columns=highlight_columns, C_outside=C_outside)
    return create_table(scr, screenState, parent_scope, tab_name, source, look, position, size,
                        keyboardState, scope_activation_func, prepped_scope, no_cache)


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
                          extra_text: str = None, C_extra=None, C_extra_text=None):
    """Banner with a question and two buttons: confirm_text and cancel (esc cancels too).
    extra_text: a third button between them (e.g. the quit banner's turn everything off), in
    C_extra (C_confirm by default) with the text C_extra_text (C_button_text by default); it returns 'extra' in the frame it is pressed. Cancel is then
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
                                     C_text=C_extra_text or white, C_selection=C_selection,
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


BANNER_REOPEN_GAP = 0.5  # seconds without the save banner drawn: the next one is a new banner


def create_save_address_banner(stdscr, screenState: ScreenState, parent_scope: Scope,
                               address: str, what: str = 'address', save_action=None, kind: str = 'save',
                               prefill: str = None, notes: bool = False, prefill_note: str = None):
    """The banner that saves a value to a watchlist with a name. what: the word for the value
    ('address', 'coin'), its scope is {kind}_{what}_banner; save_action: what enter in the name
    field does (ScopeActions.save_address by default). kind 'rename': the banner renames an
    entry, prefill (given on the frame it opens) is its current name, put in the text field.
    It opens in the name field: enter saves, esc closes the banner. No button: the green
    '{kind} {what} >' at the end of the field says what enter does.
    notes: a notes field above the name one (prefill_note, its text on the frame it opens); the
    banner still opens in the name field. Esc in a field goes up to the fields: ↑↓ chooses one,
    enter goes into it, esc closes the banner. Enter in the notes field goes to the name field;
    enter in the name field saves the name and the note (save_action gets the note after the
    prompt)"""
    scope_name = f"{kind}_{what}_banner"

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
    # the banner scope stays: it goes back to the screen that shows it now, not the first one
    scope.parent_scope = parent_scope
    scope.main_scope = parent_scope.main_scope
    scope.set_visible()
    scope_exec_args = [screenState, address]

    if scope is screenState.activeScope:
        scope.update_2d()  # the fields one above the other (rule 4)
        screenState.scope_exec_args = scope_exec_args

    #### init

    P_body = screenState.colorPairs["body"]
    P_banner = screenState.colorPairs["copy_banner"]  # change with a paste bannnnner
    temp_vec = stdscr.getmaxyx()
    win_dim = UIgraph.Point(temp_vec[1], temp_vec[0])
    width = int(win_dim.x * 0.85)
    # blank, the question, the value, blank, (the notes field, blank,) the name field, blank; the
    # last line is the body
    height = 9 if notes else 7
    pos_x = (win_dim.x - width) // 2
    pos_y = win_dim.y // 2 - height // 2

    banner = stdscr.subwin(height, width, pos_y, pos_x)
    banner.bkgd(' ', curses.color_pair(P_body))

    ban_dim = UIgraph.Point(width, height)

    for i in range(height - 1):
        create_text(banner, UIgraph.Point(0, i), ' ' * ban_dim.x, P_banner, True)

    margin = UIgraph.Point(0,1)
    text = f"do you want to {kind} the following {what}?"  # lowercase, ui rule 8
    create_text_aligned(banner, margin, text, P_banner, align_h=1)
    margin += UIgraph.Point(0,1)
    create_text_aligned(banner, margin, f"{address}", P_banner, bold=True, align_h=1)

    def field_scope(prompt_name: str) -> Scope:
        prompt_scope_name = f"{scope.id}_{prompt_name}"
        if prompt_scope_name not in screenState.scopes:
            prompt_scope = Scope(prompt_scope_name, parent_scope.screen, screenState)
            prompt_scope.parent_scope = scope
            prompt_scope.main_scope = scope.main_scope
            prompt_scope.exec = ScopeActions.activate_scope
            scope.sub_scopes[prompt_scope_name] = prompt_scope
            prompt_scope.visible = True
            prompt_scope.data["prompt"] = ""
            prompt_scope.data["cursor"] = 0
            prompt_scope.data["valid_data"] = True
            prompt_scope.data["invalid_data_message"] = 'INV'
        return screenState.scopes[f"{scope.id}_{prompt_name}"]

    # the fields, placed before the selection: update_2d orders them by their place
    pre_text = f"{what} name: "
    note_pre_text = "notes: ".rjust(len(pre_text))
    prompt_len = 40
    tot_len = len(pre_text) + prompt_len
    label = f" {kind} {what} > "  # what enter does, at the end of the field
    bbox = UIgraph.Point(tot_len + len(label) + 1, 1)  # the field, the label, the frame (▌)
    margin += UIgraph.Point(0,2)
    note_scope = None
    if notes:
        note_pos = align_bounding_box(banner, bbox, margin, align_h=1)
        margin += UIgraph.Point(0, 2)
        note_scope = field_scope('note')
        note_scope.base_point = note_pos
    pos = align_bounding_box(banner, bbox, margin, align_h=1)
    prompt_scope = field_scope('address_name')
    prompt_scope.base_point = pos
    fields = [f for f in (note_scope, prompt_scope) if f is not None]

    # just opened (not drawn in the frames before): empty fields, then the prefill
    just_opened = time.monotonic() - scope.data.get('drawn_at', 0) > BANNER_REOPEN_GAP
    scope.data['drawn_at'] = time.monotonic()
    if just_opened:
        for field in fields:
            field.data['prompt'], field.data['cursor'] = '', 0
            field.data['valid_data'] = True
    if prefill is not None:
        prompt_scope.data["prompt"] = prefill
        prompt_scope.data["cursor"] = len(prefill)
        prompt_scope.data["valid_data"] = True
    if note_scope is not None and prefill_note is not None:
        note_scope.data["prompt"] = prefill_note
        note_scope.data["cursor"] = len(prefill_note)
    action = save_action or ScopeActions.save_address

    def reset():
        for field in fields:
            field.data['prompt'], field.data['cursor'] = '', 0

    def save_from_prompt(prompt: Scope, screen_state: ScreenState, *args):
        if note_scope is None:
            return action(prompt_scope, screen_state, address, prompt_scope.data['prompt'], prompt_scope)
        note = note_scope.data['prompt']
        result = action(prompt_scope, screen_state, address, prompt_scope.data['prompt'], prompt_scope, note)
        if screen_state.activeScope is scope:  # the name refused: back in the name field, its error on it
            scope.select_sub_scope(prompt_scope)
            screen_state.activeScope = prompt_scope
            return prompt_scope
        if screen_state.activeScope not in (scope, *fields):  # saved: the banner closed
            reset()
        return result

    def close_banner(current: Scope, screen_state: ScreenState, *args):
        reset()
        screen_state.activeScope = scope.parent_scope
        return scope.parent_scope

    def up_to_fields(field: Scope, screen_state: ScreenState, *args):
        """esc in a field with notes: up to the fields, the field still selected"""
        scope.select_sub_scope(field)
        screen_state.activeScope = scope
        return scope

    def to_name(field: Scope, screen_state: ScreenState, *args):
        """enter in the notes field: on to the name field, which saves"""
        scope.select_sub_scope(prompt_scope)
        screen_state.activeScope = prompt_scope
        return prompt_scope

    prompt_scope.exec_own = save_from_prompt  # every frame: the value is this frame's
    if note_scope is not None:
        note_scope.exec_own = to_name
    for field in fields:
        field.exec_esc = up_to_fields if notes else close_banner
    scope.exec_esc = close_banner
    if screenState.activeScope is scope and just_opened:  # in the name field
        scope.select_sub_scope(prompt_scope)
        screenState.activeScope = prompt_scope
    if screenState.activeScope is scope and not notes:  # a name refused: straight into the name field
        scope.select_sub_scope(prompt_scope)
        screenState.activeScope = prompt_scope
    if screenState.activeScope is prompt_scope:
        screenState.footer_text += f"| {kind} {what}=enter | {'fields' if notes else 'cancel'}=esc "
    elif note_scope is not None and screenState.activeScope is note_scope:
        screenState.footer_text += "| to the name=enter | fields=esc "
    elif screenState.activeScope is scope:
        screenState.footer_text += "| move=↑↓ | edit=enter | cancel=esc "

    if note_scope is not None:
        create_prompt(banner, screenState, KeyboardState, scope, 'note', note_scope.base_point,
                      note_pre_text, tot_len, P_banner, prepped_scope=note_scope,
                      ui_error_inside_the_prompt=False,
                      P_text_field=screenState.colorPairs['text_field_banner'],
                      C_selected=screenState.colors['chia_green'])
    create_prompt(banner, screenState, KeyboardState, scope, 'address_name', pos,
                  pre_text, tot_len, P_banner, prepped_scope=prompt_scope,
                  ui_error_inside_the_prompt=False,
                  P_text_field=screenState.colorPairs['text_field_banner'],
                  C_selected=screenState.colors['chia_green'])

    # the label goes inside the selection line of the field: the ▀ under it and the ▌ ▘ after it,
    # in the field's frame color, so the field and the label make one shape
    x = pos.x + tot_len
    if x + len(label) + 1 <= width:
        banner.addstr(pos.y, x, label, curses.color_pair(screenState.colorPairs["xch"]) | curses.A_BOLD)
        if prompt_scope.selected():
            P_frame = curses.color_pair(prompt_scope.data['P_frame'])
            banner.addstr(pos.y + 1, x, u'\u2580' * len(label), P_frame)
            banner.addstr(pos.y, x + len(label), u'\u258c', P_frame)
            banner.addstr(pos.y + 1, x + len(label), u'\u2598', P_frame)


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
            if scope.cursor_x == 0:  # all: the cells of the row, a tab between them (it was the Python list)
                copied_item = '\t'.join(scope.data['copied_data'][1:])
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
                  C_background=None, C_text=None, C_button=None, C_selection=None,
                  compact: bool = False, disabled: bool = False):
    """A real button... compact=True draws a 1-row button instead of 3 rows.
    disabled=True keeps the button visible in muted gray, unfocusable, and non-activatable."""

    name_str = name
    name = f"{parent_scope.id}_{name}"

    if name not in screenState.scopes:
        scope = Scope(name, parent_scope.screen, screenState)
        scope.parent_scope = parent_scope
        scope.main_scope = parent_scope
        parent_scope.sub_scopes[name] = scope
        scope.exec = None if disabled else custom_scope_function

    scope: Scope = screenState.scopes[name]
    if disabled:
        scope.visible = False
        scope.exec = None
        scope.data.pop('pressed_enter', None)
        if scope is screenState.activeScope:
            screenState.activeScope = parent_scope
    else:
        scope.set_visible()  # also back in the parent's sub scopes after a frame hidden
        scope.exec = custom_scope_function
    scope.base_point = point if compact else point + UIgraph.Point(0, 1)  # move base point to the text
    scope_exec_args = [screenState]

    if not disabled and scope is screenState.activeScope:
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
    if disabled:
        text_color_background = UIgraph.customColors_findByValue(
            screenState.cursesColors, screenState.colors['tab_soft'])
        text_color = UIgraph.customColors_findByValue(
            screenState.cursesColors, screenState.colors['mid_gray'])
        C_default_background = UIgraph.customColors_findByValue(
            screenState.cursesColors, screenState.colors["background"])
        C_default_selected = UIgraph.customColors_findByValue(
            screenState.cursesColors, screenState.colors["gray"])
    elif C_background is not None and C_button is not None and C_text is not None:
        text_color_background = UIgraph.customColors_findByValue(screenState.cursesColors, C_button)
        text_color = UIgraph.customColors_findByValue(screenState.cursesColors, C_text)
        C_default_background = UIgraph.customColors_findByValue(screenState.cursesColors, C_background)
        C_default_selected = UIgraph.customColors_findByValue(
            screenState.cursesColors,
            C_selection if C_selection is not None else screenState.colors["gray"])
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
        text_color_background_clear = tuple(max(1, min(255, int(i * 1.35))) for i in text_color_background)
        text_color_background_dark = text_color_background
    else:
        text_color_background_clear = tuple(max(1, min(255, int(i * 1.2))) for i in text_color_background)
        text_color_background_dark = tuple(max(1, min(255, int(i * 0.8))) for i in text_color_background)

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

    if compact:
        if not disabled and scope.selected():
            cp = UIgraph.addCustomColorTuple((C_default_background, C_default_selected), screenState.cursesColors)
        elif scope.bool:
            cp = text_dark
        else:
            cp = text_clear
        attr = curses.color_pair(cp) if disabled else (curses.color_pair(cp) | curses.A_BOLD)
        stdscr.addstr(pos_y, pos_x, f" {but}{symbol_true if scope.bool else symbol_false} ", attr)
        return scope

    text_attr = 0 if disabled else curses.A_BOLD
    if scope.bool:
        # upper row
        stdscr.addstr(pos_y, pos_x, u'\u2584' * (length + 1),
                      curses.color_pair(frame_cp_dark))

        # text
        x = pos_x
        stdscr.addstr(pos_y + 1, x, u'\u2588',
                      curses.color_pair(frame_cp_dark) | text_attr)
        x += 1
        stdscr.addstr(pos_y + 1, x, u'\u2588' * space,
                      curses.color_pair(frame_cp_dark) | text_attr)
        x += space
        stdscr.addstr(pos_y + 1, x, f"{but}{symbol_true}",
                      curses.color_pair(text_dark) | text_attr)
        x += length - 2 * space
        stdscr.addstr(pos_y + 1, x, u'\u2588' * space,
                      curses.color_pair(frame_cp_dark) | text_attr)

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
                      curses.color_pair(frame_cp_dark) | text_attr)
        x += 1
        stdscr.addstr(pos_y + 1, x, u'\u2588' * space,
                      curses.color_pair(frame_cp_clear) | text_attr)
        x += space
        stdscr.addstr(pos_y + 1, x, f"{but}{symbol_false}",
                      curses.color_pair(text_clear) | text_attr)
        x += length - 2 * space
        stdscr.addstr(pos_y + 1, x, u'\u2588' * space,
                      curses.color_pair(frame_cp_clear) | text_attr)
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
    if not compact and not disabled and scope.selected():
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
                       custom_scope_function=None, value_width: int = None, C_background=None,
                       compact: bool = False, C_button=None, C_text=None):
    """A drop-down button: it shows "name: value", the value is menu[scope.cursor].
    Enter opens the list over the button, the value in its place and the others above and
    under it; ↑↓ choose, enter keeps the value (custom_scope_function, default: back to the
    parent scope), esc puts back the value the list had when it opened.
    only_init: create the scope and return it without drawing; call it again at the end of
    the screen, so the open list is drawn over the rest.
    value_width: the value is padded to it, so the button keeps its size.
    The button is 3 rows from point; with the selection line, len(name) + 2 + value + 7
    columns.
    C_background: the color under the button (default: the screen background), e.g. a panel.
    C_button, C_text: optional button fill and text color ids."""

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
    scope.base_point = point if compact else point + UIgraph.Point(0, 1)  # the text row, like create_button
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
    if value_width and len(value) > value_width:
        value = value[:max(value_width - 3, 0)] + '...' if value_width >= 4 else value[:value_width]
    menu_selection = f"{prefix}: {value:<{value_width or len(value)}}"
    space = 2
    length = len(menu_selection) + space * 2

    #### colors setup #####
    if C_button is not None:
        text_color_background = UIgraph.customColors_findByValue(screenState.cursesColors, C_button)
        text_color = UIgraph.customColors_findByValue(
            screenState.cursesColors,
            C_text if C_text is not None else screenState.colors['white'])
    else:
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
    text_color_background_clear = tuple(max(1, min(255, int(i * 1.2))) for i in text_color_background)
    text_color_background_dark = tuple(max(1, min(255, int(i * 0.8))) for i in text_color_background)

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

    if compact:
        if scope.selected() and not scope_is_active:
            cp = UIgraph.addCustomColorTuple((default_background, default_selected), screenState.cursesColors)
        elif scope_is_active:
            cp = text_dark
        else:
            cp = text_clear
        stdscr.addstr(pos_y, pos_x, f" {menu_selection} ", curses.color_pair(cp) | curses.A_BOLD)
    #if scope.bool:
    elif scope_is_active:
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
    if not compact and scope.selected():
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
        text_row = pos_y if compact else pos_y + 1
        x_list = pos_x + (1 if compact else 1 + space) + len(prefix) + 1  # one column before the value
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


BTC_BLOCK = 675317  # drawn in BTC orange while the selection is before it
BLOCK_BAND_ROWS = 10  # rows of the band: the height, 4 lines in each tx block, the time ago
BLOCK_BAND_COMPACT_ROWS = 4  # the compact band, on small terminals: a row for the frame of the selected
                             # item, the blocks, then one line with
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
    """One item of the compact band, on its bottom rows (point: the top of the rows of the blocks),
    in its own color. The selected one has a white frame, on top and on its right (under it is
    the line of its data)"""
    p = point + UIgraph.Point(0, BLOCK_BAND_COMPACT_BLOCK_ROWS - dim.y)
    draw_rect(win, p, dim, P_item)
    if text:
        create_text(win, p + UIgraph.Point(0, dim.y - 1), text, P_item, True, inv_color=True)
    if selected:
        band_compact_frame(win, p, dim, P_selected)


def band_compact_frame(win, p: UIgraph.Point, dim: UIgraph.Point, P_frame):
    """The frame of the selected item of the compact band, its top left corner at p: half blocks
    on the row above and the column on its right (the spacer), so it touches the item"""
    create_text(win, p + UIgraph.Point(0, -1), '\u2584' * dim.x + '\u2596', P_frame, True)
    for i in range(dim.y):
        create_text(win, p + UIgraph.Point(dim.x, i), '\u258c', P_frame, True)


def band_item_labels(win, point: UIgraph.Point, dim: UIgraph.Point, top: str, bottom: str, P_label,
                     selected: bool, P_selected):
    """The labels of an item of the full band, its rectangle (dim) one row under point: top above
    it (the height), bottom under it (how long ago). The selected item: white, the labels as bars
    as wide as it, and a ▌ on its right. P_label None: no labels, unless selected"""
    if selected:
        create_text(win, point, top[:dim.x].ljust(dim.x), P_selected, True, inv_color=True)
        create_text(win, point + UIgraph.Point(0, dim.y + 1), bottom[:dim.x].ljust(dim.x), P_selected, True, inv_color=True)
        for i in range(dim.y + 2):
            create_text(win, point + UIgraph.Point(dim.x, i), '\u258c', P_selected, True)
    elif P_label is not None:
        if top:
            create_text(win, point, top, P_label, True)
        if bottom:
            create_text(win, point + UIgraph.Point(0, dim.y + 1), bottom, P_label, True)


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
    base_point = UIgraph.Point(0, 1)  # compact: the row above is for the frame of the selected item
    if not compact:
        base_point = UIgraph.Point(1, 1)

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
        scope.exec = ScopeActions.select_scope_next_sibling
        parent_scope.cursor_x = current_peak + separator  # separator default selection
        parent_scope.sub_scopes[name] = scope
        scope.visible = True

        ## TODO; activate next scope
        scope.exec_own = ScopeActions.select_scope_next_sibling

        scope.data["idx_last_item"] = current_peak + separator + min(mempool_blocks_count, 2)  # show max 2 mempool block by default
        scope.data["last_peak"] = current_peak
        scope.data["on_peak"] = True
        # the loader holds the blocks around the peak of roto's start: the band can be drawn the
        # first time much later, load around today's peak now and not at the next block
        blocks_loader.update_offset(current_peak)
        blocks_loader.start_updater_thread()

    scope: Scope = screenState.scopes[name]
    if not parent_scope.data.get('band_placed'):
        # another blocks screen made the band (a link opens a new one): this one starts on the peak too, not on
        # block 0; a go_to_height moves it in the same frame
        parent_scope.data['band_placed'] = True
        parent_scope.cursor_x = current_peak + separator
        scope.data["idx_last_item"] = current_peak + separator + min(mempool_blocks_count, 2)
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
    P_block_mini = block_band_pair(screenState, None)
    P_selected = screenState.colorPairs["win_selected"]
    P_not_selected = screenState.colorPairs["tab_soft_bg"]
    P_separator = screenState.colorPairs["tab_soft_bg"]
    P_btc_text = screenState.colorPairs["btc_text"]
    P_btc_inv = screenState.colorPairs["btc_inv"]

    ### highlight scope if selected
    P_option = P_not_selected
    P_selected_block = P_selected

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

    # the indexes in the loaded chunks (block_states): first_idx is the global index of the first
    local_mempool_idx = mempool_idx - first_idx
    local_peak = current_peak - first_idx

    def band_items(idx: int):
        """The items of the band from the local index idx to the left, newest first: (kind, idx,
        block, width). kind: 'mempool', 'separator' (the stripe at the peak) or 'block' (block
        None outside the loaded chunks). One list for counting what fits and for drawing it.
        Without sync the mempool blocks take no room (they are not drawn)"""
        while True:
            if idx >= local_mempool_idx:  # with no mempool block, an empty one takes the stripe's place
                yield 'mempool', idx, None, rec_dim.x if node_synced else 0
            elif idx == local_peak + separator:
                yield 'separator', idx, None, separator_len
            else:
                block = block_states[idx] if 0 <= idx < len(block_states) else None
                small = (block is not None and not block.is_transaction_block
                         and not (block.height == BTC_BLOCK and selected_idx < BTC_BLOCK))
                yield 'block', idx, block, rec_mini_dim.x if small else rec_dim.x
            idx -= 1

    # how many items fit, from the last item shown in the last frame
    items_count = 0
    used = base_point.x
    for _, _, _, width in band_items(idx_last_item - first_idx):
        if size.x < used + width + 1:  # 1 is the selection
            break
        used += width + block_spacer if width else 0
        items_count += 1

    # the first and last item, so the selection is shown
    idx_first_item, idx_last_item, selected_idx_local = recalcultate_first_and_last_element_BAND(selected_idx, idx_last_item, items_count)
    scope.data["idx_last_item"] = idx_last_item
    selected_idx_local -= first_idx
    current_peak_global = current_peak

    info = ''  # compact: the line under the band, for the selected item
    P_info = P_text  # in the color of the selected item, dark text (the pair reversed, like its %)
    x = base_point.x
    for kind, idx, block, width in band_items(idx_last_item - first_idx):
        if x >= size.x or idx < 0:
            break
        if not width:
            continue
        selected = idx == selected_idx_local
        p = UIgraph.Point(x, base_point.y)

        if kind == 'mempool':
            idx_mempool = idx - local_mempool_idx
            mempool_block = mempool_blocks[idx_mempool] if idx_mempool < len(mempool_blocks) else None
            cost = mempool_block.total_cost if mempool_block else None
            P_item = mempool_band_pair(screenState, cost)
            if compact:
                band_compact_item(win_band, p, rec_dim, P_item,
                                  band_fullness_text(cost) if mempool_block else '', selected, P_selected_block)
            else:
                draw_rect(win_band, p + UIgraph.Point(0, 1), rec_dim, P_item)
                if mempool_block:
                    lines = [f'txs: {human_int(len(mempool_block.transactions))}',
                             f'cost: {human_int(cost)}', f'used: {band_used_text(cost)}']
                    for i, line in enumerate(lines):
                        create_text(win_band, p + UIgraph.Point(0, 2 + i), line, P_item, True, inv_color=True)
                band_item_labels(win_band, p, rec_dim, f'mempool_{idx_mempool}' if mempool_block else 'mempool_empty',
                                 '', P_item, selected, P_selected_block)
            if selected:
                P_info = P_item
                info = ('   '.join([f"mempool_{idx_mempool}", f"txs: {human_int(len(mempool_block.transactions))}",
                                    f"cost: {human_int(cost)}", f"used: {band_used_text(cost)}"])
                        if mempool_block else 'mempool_empty')

        elif kind == 'separator':
            P_stripe = P_selected if selected and not compact else P_separator
            if selected:
                info = f"peak: {current_peak_global:_}"
                P_info = P_separator
            stripe_margin = 0 if compact else 1
            for i in range(rec_dim.y if compact else rec_dim.y + 3):
                create_text(win_band, p + UIgraph.Point(stripe_margin, i),
                            '\u25E2\u25E4\u25E2' if i % 2 else '\u25E4\u25E2\u25E4', P_stripe, True)
            if compact and selected:
                band_compact_frame(win_band, p, UIgraph.Point(3, rec_dim.y), P_selected_block)

        else:
            time_passed = time_ago(datetime.fromtimestamp(block.timestamp)) if block and block.timestamp else ''
            if block is None:
                P_item, P_label, dim = P_text, None, rec_dim  # no labels, only when selected
                top = bottom = 'No data...'
                lines = ['', '', 'No data...', f'idx: {idx}']
            elif block.height == BTC_BLOCK and selected_idx < BTC_BLOCK:
                P_item, P_label, dim = P_btc_inv, P_btc_text, rec_dim
                top, bottom, lines = f'{block.height:_}', time_passed, []
            elif block.is_transaction_block:
                P_item = P_label = block_band_pair(screenState, block.cost)
                dim = rec_dim
                top, bottom = f'{block.height:_}', time_passed
                lines = [f'sp: {block.signage_point_index}', f'fee: {human_mojo(block.fees)}',
                         f'cost: {human_int(block.cost)}', f'used: {band_used_text(block.cost)}']
            else:  # a block without transactions: small, at the bottom
                P_item = P_label = P_block_mini
                dim = rec_mini_dim
                top, bottom = f'...{str(block.height)[-2:]}', ''
                lines = [f'sp{block.signage_point_index}']
            if compact:
                text = band_fullness_text(block.cost) if block and block.is_transaction_block and P_item is not P_btc_inv else ''
                band_compact_item(win_band, p, dim, P_item, text, selected, P_selected_block)
            else:
                # a small block sits at the bottom: its labels end on the row of the others'
                label_point = p if dim is rec_dim else p + UIgraph.Point(0, rec_dim.y - rec_mini_dim.y)
                draw_rect(win_band, label_point + UIgraph.Point(0, 1), dim, P_item)
                first_line = 1 if dim is rec_dim else 0  # the small block: its sp on its first row
                for i, line in enumerate(lines):
                    if line:
                        create_text(win_band, label_point + UIgraph.Point(0, 1 + first_line + i), line, P_item, True, inv_color=True)
                band_item_labels(win_band, label_point, dim, top, bottom, P_label, selected, P_selected_block)
            if selected:
                info = band_block_info(block)
                P_info = P_item

        x += width + block_spacer

    if compact:  # the line of the selected item, in its color with dark text
        row = UIgraph.Point(0, base_point.y + BLOCK_BAND_COMPACT_BLOCK_ROWS)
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
    """The bands of `unit` on the visible columns (heatmap_bands), kept: they are drawn every frame"""
    return heatmap_bands(view.left_col, view.right_col, view.scale_idx, unit, fmt, day_fmt)


@functools.lru_cache(64)
def heatmap_bands(left_col: int, right_col: int, scale_idx: int, unit, fmt: str, day_fmt=None):
    """The bands of `unit` on the visible columns: [band id, first column from the left, columns,
    text]. The text is '' when it does not fit in its band with a space after it. With day_fmt
    (first, new day): the band at the start of a day has only the day (new day), the first label
    shown has the day too (first), the others use fmt"""
    bands = []
    for col in range(left_col, right_col + 1):
        w0 = HEAT.column_wall(col, scale_idx)[0]
        b = HEAT.band_id(w0, unit)
        if bands and bands[-1][0] == b:
            bands[-1][2] += 1
        else:
            bands.append([b, col - left_col, 1, time.gmtime(math.floor(w0))])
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
    elif selected:  # the zoom also without entering the graph (ui rule 4)
        keys = keyboardState.keys
        if 'i' in keys:
            view.zoom_in(has_data=lambda t0, t1: series.count(t0, t1) > 0)
        if 'o' in keys:
            view.zoom_out()
        screenState.footer_text += "| graph=enter | zoom=i o "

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
    for col in range(view.left_col, view.right_col + 1):
        if col not in counts or counts[col][3] > now - 1:
            column = []
            for row in range(view.n_rows):
                t0, t1 = view.cell_bounds(col, row)
                if t0 > now:
                    column.append(None)  # future
                elif start is None or t1 <= start:
                    column.append(-1)  # no data
                else:
                    column.append(value_func(t0, t1))
            entry = (column, view.square_seconds(col), HEAT.column_band(col, view.scale_idx),
                     view.column_bounds(col)[1])
            if counts.get(col) != entry:  # the same: the grid is not made again
                counts[col] = entry
                scope.data['heat_grid_key'] = scope.data['heat_top_key'] = None
        cells[col] = counts[col]
    # the value of the last color: the busiest cell, or a quantile of the cells (style.top_quantile)
    # Kept while no cell changes
    top_key = (key, id(style), view.left_col, view.right_col)
    if scope.data.get('heat_top_key') != top_key:
        view_max = max((v for column, *_ in cells.values() for v in column if v is not None), default=0)
        view_max = max(view_max, 0)
        view_top = style.view_top([v for column, *_ in cells.values() for v in column]) \
            if style.top_quantile else view_max
        scope.data['heat_top'], scope.data['heat_top_key'] = (view_max, view_top), top_key
    view_max, view_top = scope.data['heat_top']
    if len(counts) > 4 * view.cols:  # forget the columns far from the view
        for col in [c for c in counts if c not in cells]:
            counts.pop(col)

    # the graph background (no data) and the bands on the axes: style.no_data and the same color lighter
    nd_l, nd_a, nd_b = HEAT.rgb_to_oklab(style.no_data)
    background = (style.no_data, HEAT.oklab_to_rgb((nd_l + HEATMAP_AXIS_LIGHTNESS, nd_a, nd_b)))

    def cell_color(col, row):
        if square_mode and (col, row) == (cursor_col, cursor_row):
            return style.cursor
        column, seconds, band, _ = cells[col]
        value = column[row]
        if value is not None and value < 0:
            color = background[band]
        else:
            color = style.future if value is None else style.color(value, seconds, view_top)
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
    # half line above them, the row under them (above the graph) in their background: they control
    # the graph, so they touch it, like a tab its content (the legend and the value only describe
    # it: under them the half line of the tabs stays, a gap). They end at the right line, which
    # goes up to their top row while the graph is selected (without the frame, their background
    # takes its place)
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

    # the grid, closed by the right line. Its cells are kept while nothing in them changes, the ones
    # of the same colors side by side together: a list of (x, text, pair) a line
    grid_key = (key, id(style), view.left_col, view.right_col, n_lines, view_top, square_mode and
                (cursor_col, cursor_row, first_col, first_row, last_col, last_row))
    if scope.data.get('heat_grid_key') != grid_key:
        grid = []
        for line in range(n_lines):
            runs = []
            for col in range(view.left_col, view.right_col + 1):
                cell_pair = pair(cell_color(col, line * 2), cell_color(col, line * 2 + 1))
                if runs and runs[-1][2] == cell_pair:
                    runs[-1][1] += '▀'
                else:
                    runs.append([col - view.left_col, '▀', cell_pair])
            grid.append(runs)
        scope.data['heat_grid'], scope.data['heat_grid_key'] = grid, grid_key
    for line, runs in enumerate(scope.data['heat_grid']):
        y = pos.y + 2 + line
        for x, text, cell_pair in runs:
            put(y, x0 + x, text, cell_pair)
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
    # the half line of the tabs under them, like the scale names. They stop at top_left (the end of the tabs):
    # without space the value loses its column and square part, then it is not drawn, then the legend
    square = view.square_seconds(cursor_col)
    count = value_func(t0_sel, t1_sel)
    value = f"{style.count_name}: {count:,}"
    if style.expected_rate:
        value += f" ({count / (style.expected_rate * (t1_sel - t0_sel)):.0%} of expected)"
    if start is None or t1_sel <= start:
        value += ", no data"
    column_text = f" | column {view.scale_name}, square {HEAT.human_duration(square)}"
    legend = style.legend(view_top, view_max)
    legend_w = color_legend_width(legend)
    x_min = pos.x if top_left is None else top_left
    x_legend = x_names - HEATMAP_INFO_GAP - legend_w
    if x_legend >= x_min:
        try:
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
