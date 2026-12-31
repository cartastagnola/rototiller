import sys
import ast
import sqlite3  # remove it
from typing import List, Tuple, Dict, Union, Callable
from types import SimpleNamespace
import curses
from collections import Counter
from datetime import datetime, timezone
import threading
import time
import traceback
import json
import os
import textwrap
import hashlib
import re
from pathlib import Path

#from chia.rpc.full_node_rpc_client import FullNodeRpcClient
#from chia.rpc.rpc_server import RpcServer
#from chia.rpc.wallet_rpc_client import WalletRpcClient
#from chia.daemon.client import connect_to_daemon_and_validate
#from chia_rs.sized_bytes import bytes32, bytes48
#from chia.types.blockchain_format.program import Program
#from chia.types.spend_bundle import SpendBundle
#from clvm_tools.binutils import disassemble
from chia.util.bech32m import decode_puzzle_hash, encode_puzzle_hash
from chia_rs import SpendBundle
from chia_rs.sized_bytes import bytes32, bytes48
from chia_rs.sized_ints import uint16, uint32, uint64, uint128
from chia.types.blockchain_format.program import Program as PyProgram
from chia.types.condition_opcodes import ConditionOpcode
from clvm_tools.binutils import assemble, disassemble
from clvm.EvalError import EvalError

import src.UIgraph as UIgraph
import src.COLORStiller as COLORS
import src.KEYBOARDtiller as KEYBOARD
import src.ELEMENTStiller as ELEMENTS
import src.TEXTtiller as TEXT
import src.WDBtiller as WDB
import src.UTILStiller as UTILS
import src.RPCtiller as RPC
import src.PUZZLEtiller as PUZ
import src.CATNAMEStiller as CATNAME
import src.CANDLEtiller as CANDLE
import src.TYPEStiller as TYPES
import src.SCANtiller as SCAN
import src.PRICEtiller as PRICE
import src.HEATMAPtiller as HEAT
import src.CHIALOGtiller as CHIALOG
import src.PLATFORMtiller as PLAT
import src.SERVICEStiller as SERVICES
import src.SCOUTtiller as SCOUT
from src.TYPEStiller import (
    FingerState, CoinPriceData, ScreenState, FullNodeState, Scope, KeyboardState,
    FullNodeState, ScreenState, ScopeActions)

from src.CONFtiller import (
    debug_logger, logging, DB_BLOCKCHAIN_RO, DB_WDB, DB_SB, DB_BLOCKCHAIN_RO, SQL_TIMEOUT, XCH_FAKETAIL,
    BTC_FAKETAIL, XCH_CUR, USD_CUR, XCH_MOJO, CAT_MOJO, full_node_port, full_node_rpc_port,
    DOOM_FONT, FUTURE_FONT, BLOCK_MAX_COST, SMALL_FONT, FUTURE_FONT)
import src.CONFtiller as CONF

import src.DEBUGtiller as DEBUGtiller
DEBUG_OBJ = DEBUGtiller.DEBUG_OBJ

# UI
def deep_getsizeof(object, seen=None):
    if seen is None:
        seen = set()
    object_id = id(object)
    if object_id in seen:
        return 0

    seen.add(object_id)
    size = sys.getsizeof(object)

    if isinstance(object, dict):
        size += sum(deep_getsizeof(k, seen) + deep_getsizeof(v, seen) for k, v in object.items())
    elif isinstance(object, (list, tuple, set, frozenset)):
        size += sum(deep_getsizeof(i, seen) for i in object)

    return size


def createFullSubWin(stdscr, screenState, height, width):
    """Create a subwindow for curses considering header and footer"""
    nLinesUsed = screenState.headerLines + screenState.footerLines
    return stdscr.subwin(height - nLinesUsed, width, screenState.headerLines, 0)


def menu_select(stdscr, menu, select, point, color_pairs, color_pairs_sel,
                figlet=False):
    ##### legacy, to replace with menu_select_figlet
    """Create a menu at given coordinate. Point[y,x]"""

    if figlet:

        s_height = FUTURE_FONT.height

        for i, item in enumerate(menu):
            if select == i:
                stdscr.attron(curses.color_pair(color_pairs_sel))
            else:
                stdscr.attron(curses.color_pair(color_pairs))
            text = (str(i) + " - " + str(item))
            s = TEXT.renderFont(text, FUTURE_FONT)
            for n, line in enumerate(s):
                stdscr.addstr(point[0] + i * s_height + n, point[1], line)
    else:
        for i, item in enumerate(menu):
            if select == i:
                stdscr.attron(curses.color_pair(color_pairs_sel) | curses.A_BOLD)
            else:
                stdscr.attron(curses.color_pair(color_pairs) | curses.A_BOLD)
            stdscr.addstr(point[0] + i, point[1], (str(i) + " - " + str(item)))


def menu_select_figlet(stdscr, menu, select, point, color_pairs, color_pairs_sel,
                       figlet=False):
    ### move to ELEMENTStiller
    """Create a menu at given coordinate. Point[y,x]"""

    if figlet:

        s_height = FUTURE_FONT.height

        for i, item in enumerate(menu):
            if select == i:
                stdscr.attron(curses.color_pair(color_pairs_sel))
            else:
                stdscr.attron(curses.color_pair(color_pairs))
            text = str(item)
            s = TEXT.renderFont(text, FUTURE_FONT)
            for n, line in enumerate(s):
                stdscr.addstr(point[0] + i * s_height + n, point[1], line)
    else:
        for i, item in enumerate(menu):
            if select == i:
                stdscr.attron(curses.color_pair(color_pairs_sel) | curses.A_BOLD)
            else:
                stdscr.attron(curses.color_pair(color_pairs) | curses.A_BOLD)
            stdscr.addstr(point[0] + i, point[1], str(item))


def menu_select_def(stdscr, scope, menu, color_pairs, color_pairs_sel,
                    align_h=0, align_v=0, prefix=False, title=None, P_title=None):
    """title: where the menu is (e.g. "puzzles › lists"), above its top left corner, in P_title"""

    if "idxFirst" not in scope.data:
        scope.data["idxFirst"] = 0

    select = scope.cursor
    idxFirst = scope.data["idxFirst"]

    # aligining
    ## menu dimension
    win_size = stdscr.getmaxyx()
    height = win_size[0]
    width = win_size[1]

    if prefix:
        # the numbers right aligned (" 9 - …", "10 - …"): a space is as wide as a digit, also in
        # the figlet font
        digits = len(str(len(menu) - 1))
        for i, m in enumerate(menu):
            menu[i] = f"{i:>{digits}} - {menu[i]}"

    # precalc for the bounding box
    yDimMenu = len(menu)
    yDimMenu_fig = yDimMenu * FUTURE_FONT.height  # generalized the FUTURE_FONT

    longestLine = ''
    xDimMenu = 0
    for i in menu:
        if len(i) > xDimMenu:
            xDimMenu = len(i)
            longestLine = i

    xDimMenu_fig, a = TEXT.sizeText(longestLine, FUTURE_FONT)
    figlet = False
    # the title's rows (an item and an empty line) are kept free, so it is always in the size
    # of the items; the rows of the ▲ ▼ marks are the empty line under the title and a margin
    title_rows = FUTURE_FONT.height + 1 if title else 0
    n_rows = (height - title_rows) // FUTURE_FONT.height - 2
    bbox = UIgraph.Point(0,0)

    # using figlet or not
    if width > xDimMenu_fig * 2 and CONF.FIGLET and n_rows > 3 and width > 100:
        bbox.x = xDimMenu_fig
        figlet = True
    else:
        n_rows = height - 2 - (2 if title else 0) - 2
        bbox.x = xDimMenu

    margin = UIgraph.Point(6,3)
    n_menu, n_selection = ELEMENTS.normalize_menu(menu, scope, n_rows)

    # recalculate bbox on Y: only the items are centered
    if figlet:
        bbox.y = len(n_menu) * FUTURE_FONT.height
    else:
        bbox.y = len(n_menu)

    base_point = ELEMENTS.align_bounding_box(stdscr, bbox, margin, align_h, align_v)
    point = [base_point.y, base_point.x]

    # items out of view: ▲ above the first one, ▼ under the last one, with how many
    if len(n_menu) < len(menu):
        first = scope.data.get('first_idx', 0)
        above, below = first, len(menu) - first - len(n_menu)
        if above and base_point.y >= 1:
            put_text(stdscr, UIgraph.Point(base_point.x, base_point.y - 1), f"▲ {above} more", P_title or color_pairs,
                     bold=True)
        if below and base_point.y + bbox.y < height - 1:
            put_text(stdscr, UIgraph.Point(base_point.x, base_point.y + bbox.y), f"▼ {below} more",
                     P_title or color_pairs, bold=True)

    if title:
        # above the items, in their size (the figlet font has no ›: /), 9 columns to their left;
        # the small font when the big one does not fit above or on the right, none without room
        x = max(0, base_point.x - 9)
        candidates = ([TEXT.renderFont(title.replace('›', '/'), FUTURE_FONT)] if figlet else []) + [[title]]
        for lines in candidates:
            y = base_point.y - len(lines) - 1
            if y >= 0 and x + max(len(line) for line in lines) < width - 1:
                for n, line in enumerate(lines):
                    put_text(stdscr, UIgraph.Point(x, y + n), line, P_title, bold=True)
                break

    menu_select_figlet(stdscr, n_menu, n_selection, point, color_pairs, color_pairs_sel,
                       figlet=figlet)

    # when the visible items move, ncurses sees the same lines on other rows and scrolls the
    # terminal, which flashes a band in the selection color: redrawln makes it send the lines
    # again instead (docs/ui-rules.md, rule 13)
    first = scope.data.get('first_idx', 0)
    if scope.data.get('drawn_first_idx', first) != first:
        stdscr.redrawln(0, height)
    scope.data['drawn_first_idx'] = first


def screen_main_menu(stdscr, keyboardState: KeyboardState, screenState: ScreenState, fullNodeState: FullNodeState,
                     figlet=False):

    width = screenState.screen_size.x
    height = screenState.screen_size.y

    menu_win = createFullSubWin(stdscr, screenState, height, width)
    menu_win.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))

    activeScope: Scope = screenState.activeScope
    screenState.scope_exec_args = [screenState]

    menu_items = main_menu_items()
    make_menu_scopes(activeScope, menu_items, screenState)
    factory_menu(menu_items, stdscr, keyboardState, screenState, fullNodeState, figlet=False)


def main_menu_items() -> list:
    # internal notes: storage (internal/storage.md), services (internal/services.md), the test
    # screens (internal/ui-tests.md)
    return [
        ('full node', screen_full_node, ScopeActions.activate_scope, None),
        ('puzzles', screen_puzzles, ScopeActions.activate_scope, None),
        ('CATs', screen_cats_menu, ScopeActions.activate_scope, None),
        ('offers', screen_splash_saved, ScopeActions.activate_scope, None),  # the Splash offers, also from services, SPLASH
        ('services', screen_services, ScopeActions.activate_scope, None),
        ('storage', screen_storage, ScopeActions.activate_scope, None),
        ('trading', screen_trading, ScopeActions.activate_scope, None),
        ('menu test', screen_menu_test, ScopeActions.activate_scope, None),
        ('candle test', screen_candle_test, ScopeActions.activate_scope, None),
        ('glitch test', screen_glitch_test, ScopeActions.activate_scope, None),
        ('colors', screen_colors, ScopeActions.activate_scope, None),
        ('tag colors', screen_tag_colors_test, ScopeActions.activate_scope, None),
        ('no node colors', screen_no_node_colors_test, ScopeActions.activate_scope, None),
        ('lists test', screen_puzzle_lists, ScopeActions.activate_scope, None),
        ('wallet', screen_fingers, ScopeActions.activate_scope, None),
        ('dex', screen_dex, ScopeActions.activate_scope, None),
        ("tabs", screen_tabs, ScopeActions.activate_scope, None),
    ]


######################## levels of the screens ##########################
# ui-rules 23. A screen is ready (always shown), preview (not reviewed yet: with the hidden flags,
# the default of a screen not listed) or dev (tests and tools: only with --deep-dev). How the flags
# and the levels work: rototiller_internal/internal/release.md
SCREEN_LEVELS = {}  # screen -> 'ready', 'preview' or 'dev'; filled at the end of the module
MENU_ITEMS = {}  # menu screen -> the function of its items ((name, screen, ...)); idem
LEVEL_ORDER = ('ready', 'preview', 'dev')


def screen_level(screen) -> str:
    """The level of a screen; a menu takes the lowest level of its items"""
    level = SCREEN_LEVELS.get(screen)
    if level is not None:
        return level
    if screen in MENU_ITEMS:
        levels = [screen_level(item[1]) for item in MENU_ITEMS[screen]()]
        return min(levels, key=LEVEL_ORDER.index) if levels else 'preview'
    return 'preview'


def screen_released(screen) -> bool:
    """Shown without a flag: a ready screen, or a menu with one item ready"""
    return screen_level(screen) == 'ready'


def screen_visible(screen) -> bool:
    """Shown in this run: the levels up to CONF.SHOW_LEVEL (the flags of the script)"""
    return LEVEL_ORDER.index(screen_level(screen)) <= LEVEL_ORDER.index(CONF.SHOW_LEVEL)


def make_menu_scopes(active_scope: Scope, menu_items: list, screenState: ScreenState):
    """The scopes of the items of a menu, once: (name, screen, exec, keyboard exec); only the
    items shown in this run (screen_visible)"""
    if active_scope.sub_scopes:
        return
    for name, handler, exec_fun, exec_key in menu_items:
        if not screen_visible(handler):
            continue
        new_scope: Scope = Scope(name, handler, screenState)
        new_scope.exec = exec_fun
        new_scope.parent_scope = active_scope
        active_scope.sub_scopes[name] = new_scope
        if exec_key:
            new_scope.keyboard_exec = exec_key


def submenu(stdscr, keyboardState, screenState: ScreenState, fullNodeState: FullNodeState, items: list):
    """A menu under the main menu, drawn like it. items: (name, screen), or (name, screen, scope
    action, keyboard handler) like main_menu_items"""
    screenState.scope_exec_args = [screenState]
    menu_items = [item if len(item) == 4 else (*item, ScopeActions.activate_scope, None) for item in items]
    make_menu_scopes(screenState.activeScope, menu_items, screenState)
    factory_menu(menu_items, stdscr, keyboardState, screenState, fullNodeState, figlet=False)


def screen_not_in_version(stdscr, keyboardState, screenState: ScreenState, fullNodeState: FullNodeState, figlet=False):
    """What the main loop shows in place of a screen not shown in this run (a link to it)"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update_2d()
    win, main_win_size, pos = screen_win(stdscr, screenState, "not in this version")
    state_row(win, screenState, keyboardState, main_scope, "not_in_version_state",
              [['view', "not ready yet, esc goes back"]], pos, main_win_size)


def _install_progress_text(step, done, total):
    """The status line of the Splash install: the step, with the MB while downloading."""
    if step != "downloading" or done is None:
        return f"{step}..."
    mb = done / 1_000_000
    if not total:
        return f"downloading: {mb:,.1f} MB"
    return f"downloading: {mb:,.1f} of {total / 1_000_000:,.1f} MB"


def _progress_bar(done, total, width):
    """A bar of width columns, the done part full, and the percentage after it."""
    share = min(max(done / total, 0), 1)
    full = round(share * width)
    return "█" * full + "░" * (width - full) + f" {share:4.0%}"


def screen_splash_install(stdscr, keyboardState, screenState: ScreenState,
                          fullNodeState: FullNodeState, figlet=False):
    """Download and verify the official Splash release outside the render loop, show each
    step and the download as it goes, then an ok button back to the SPLASH tab."""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()
    win, main_win_size, pos = screen_win(stdscr, screenState, "install Splash")
    data = main_scope.data
    width = main_win_size.x - 4
    if data.get("splash_install_error") and "r" in keyboardState.keys:
        data["splash_install_started"] = False
        data["splash_install_error"] = None
    if data.get("splash_install_error"):
        screenState.footer_text += "| retry=r "
    if not data.get("splash_install_started"):
        data["splash_install_started"] = True
        data["splash_install_status"] = "starting..."
        data["splash_install_download"] = None

        def progress(step, done, total):
            data["splash_install_status"] = _install_progress_text(step, done, total)
            if step == "downloading" and total:
                data["splash_install_download"] = (done, total)

        def install():
            try:
                path = SERVICES.SPLASH_MANAGER.install(progress)
                data["splash_install_path"] = str(path)
                data["splash_install_status"] = f"installed at {path}"
                # installing it is agreeing to run it: the service starts it, now and at every start-up
                CONF.save_setting(SERVICES.SPLASH_AUTOSTART, True)
                SERVICES.SERVICE.ensure()
            except Exception as e:
                data["splash_install_error"] = str(e)
                data["splash_install_status"] = f"installation failed: {e}"

        _start_screen_thread(screenState, "install Splash", install)

    P_text = screenState.colorPairs["body"]
    P_error = screenState.colorPairs["error"]
    install_dir = str(SERVICES.SPLASH_MANAGER.install_dir)
    home = str(Path.home())
    if install_dir.startswith(home):
        install_dir = "~" + install_dir[len(home):]
    ELEMENTS.create_text(win, pos, f"per-user install (no sudo): {install_dir}"[:width], P_text)
    pos += UIgraph.Point(0, 2)
    message = data.get("splash_install_status", "starting...")
    ELEMENTS.create_text(win, pos, message[:width],
                         P_error if data.get("splash_install_error") else P_text, bold=True)
    download = data.get("splash_install_download")
    if download:
        ELEMENTS.create_text(win, pos + UIgraph.Point(0, 1),
                             _progress_bar(*download, min(50, width - 5)), P_text)

    if data.get("splash_install_path"):
        _, splash_status = UTILS.service_status('splash')
        pos += UIgraph.Point(0, 3)
        ELEMENTS.create_text(win, pos, f"Splash: {splash_status or 'the service starts it...'}"[:width],
                             P_text)
        pos += UIgraph.Point(0, 2)
        button = ELEMENTS.create_button(
            win, screenState, main_scope, "ok", pos,
            custom_scope_function=ScopeActions.press_enter, button_type="execution",
        )
        if button.data.get("pressed_enter"):
            button.data["pressed_enter"] = False
            # back to the SPLASH tab, which now has the live and saved offers
            ScopeActions.exit_scope(main_scope, screenState)


def screen_splash_uninstall(stdscr, keyboardState, screenState: ScreenState,
                            fullNodeState: FullNodeState, figlet=False):
    """Confirm and remove only the private Splash binary installed by Rototiller."""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()
    win, main_win_size, pos = screen_win(stdscr, screenState, "uninstall Splash")
    data = main_scope.data
    P_text = screenState.colorPairs["body"]
    P_error = screenState.colorPairs["error"]
    managed = SERVICES.SPLASH_MANAGER.managed_binary()

    if managed is None:
        ELEMENTS.create_text(win, pos, "no Rototiller-managed Splash binary is installed", P_error)
        return

    if data.get("splash_uninstall_job"):
        ELEMENTS.create_text(win, pos, "uninstalling Splash...", P_text, bold=True)
    elif not data.get("splash_uninstall_done"):
        message = "This removes Rototiller's binary and version marker; peer data and saved offers stay."
        ELEMENTS.create_text(win, pos, message[:main_win_size.x - 3], P_text)
        pos += UIgraph.Point(0, 2)
        button = ELEMENTS.create_button(
            win, screenState, main_scope, "uninstall Splash", pos,
            custom_scope_function=ScopeActions.press_enter, button_type="execution",
        )
        if button.data.get("pressed_enter"):
            button.data["pressed_enter"] = False
            banner_scope = ELEMENTS.confirm_banner_scope(
                screenState, main_scope, "splash_uninstall_banner"
            )
            banner_scope.cursor_x = 1
            screenState.activeScope = banner_scope

    lines = [
        "Uninstall the Splash binary installed by Rototiller?",
        "Remove only its binary, version marker, and partial download.",
        "Keep peer identity, logs, and saved offers.",
    ]
    if ELEMENTS.create_confirm_banner(
        win, screenState, main_scope, "splash_uninstall_banner", lines, "uninstall Splash"
    ):
        data["splash_uninstall_job"] = True
        data["splash_uninstall_error"] = None

        def uninstall():
            try:
                SERVICES.SPLASH_MANAGER.uninstall()
                CONF.save_setting(SERVICES.SPLASH_AUTOSTART, False)  # roto does not start it any more
                data["splash_uninstall_done"] = True
            except Exception as e:
                data["splash_uninstall_error"] = str(e)
            finally:
                data["splash_uninstall_job"] = False

        _start_screen_thread(screenState, "uninstall Splash", uninstall)

    if data.get("splash_uninstall_done"):
        ELEMENTS.create_text(win, pos, "Splash was uninstalled; saved offers and peer data remain.", P_text)
    elif data.get("splash_uninstall_error"):
        ELEMENTS.create_text(
            win, pos, f"uninstall failed: {data['splash_uninstall_error']}"[:main_win_size.x - 3], P_error
        )


def _splash_offer_rows(offers):
    rows, keys = [], []
    for offer in offers:
        offer_digest = offer["offer_digest"]
        seen = datetime.fromtimestamp(offer["last_seen"], timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        rows.append([seen, offer_digest[:12], offer["sightings"], offer["offer"], offer_digest])
        keys.append(offer_digest)
    return rows, keys


def _start_screen_thread(screenState, name, target, *args, kwargs=None, track=True):
    """Run target(*args, **kwargs) in a daemon thread (ui rule 6). track: add it to
    screenState.running_threads, so the header shows its name while it runs"""
    thread = threading.Thread(target=target, args=args, kwargs=kwargs, name=name, daemon=True)
    thread._started_at = time.monotonic()
    thread.start()
    if track:
        with screenState.lock:
            screenState.running_threads.append(thread)
    return thread


def open_child_screen(parent: Scope, screenState: ScreenState, scope_name: str, screen, /, **data) -> Scope:
    """Open screen in a new scope under parent (esc comes back to it), data in its scope's data
    (positional only: a key of data can be called name, like the arguments)"""
    new_scope = Scope(scope_name, screen, screenState)
    new_scope.parent_scope = parent
    new_scope.data.update(data)
    screenState.activeScope = new_scope
    return new_scope


# the keys of the coverage of the scanner tabs of the services screen (start_scan_job reads it again)
COVERAGE_KEYS = ('coverage_loading', 'coverage_time', 'coverage_error')


def reload_in_thread(screenState, data: dict, name: str, fn, every: float, keys: tuple, error: str = "{e}",
                     due: bool = False, keep: dict = None, clock=time.time) -> bool:
    """Read a screen's data in a thread (ui rule 6) when the last read is older than every s, or
    due (read now: the filters changed), one read at a time. fn() returns a dict that goes into data.
    keys = (loading key, time key, error key or None) of data: the error key gets error (with {e})
    when fn fails, None when it works. keep: values put in data after an error when it has none yet
    (a list read for the first time: the screen stops saying "loading"). An error that repeats is logged
    once, until a read works or the error changes. Returns True when it starts"""
    loading_key, time_key, error_key = keys
    logged_key = f'{loading_key}_logged'  # the error in the log
    if data.get(loading_key) or not (due or clock() - data.get(time_key, float('-inf')) > every):
        return False
    data[loading_key] = True

    def run():
        try:
            values = fn()
            with screenState.lock:
                data.update(values or {})
                data.pop(logged_key, None)
                if error_key:
                    data[error_key] = None
        except Exception as e:
            if data.get(logged_key) != repr(e):
                logging(debug_logger, "DEBUG", f"{name} ERROR {e}")
                UTILS.logging_traceback(name)
            with screenState.lock:
                data[logged_key] = repr(e)
                if error_key:
                    data[error_key] = error.format(e=e)
                for key, value in (keep or {}).items():
                    if data.get(key) is None:
                        data[key] = value
        finally:
            with screenState.lock:
                data[time_key] = clock()
                data[loading_key] = False

    _start_screen_thread(screenState, name, run)
    return True


def _start_data_job(screenState, data: dict, job: str, fn, keys: tuple, label: str, error: str = "{job} error: {e}"):
    """Run fn() in a thread, a job of a screen, one at a time (ui rule 6). keys = (job key, message key,
    reload key) of data: data[job key] holds the job while it runs, then data[message key] is what fn
    returns (None: no message) or the error, and data[reload key] = 0 makes the screen read its data again"""
    job_key, message_key, reload_key = keys
    data[job_key] = job
    data[message_key] = None

    def run():
        try:
            data[message_key] = fn()
        except Exception as e:
            logging(debug_logger, "DEBUG", f"{label} ERROR {job}: {e}")
            UTILS.logging_traceback(label)
            data[message_key] = error.format(job=job, e=e)
        finally:
            data[reload_key] = 0
            data[job_key] = None

    _start_screen_thread(screenState, job, run)


def screen_splash_live(stdscr, keyboardState, screenState: ScreenState,
                       fullNodeState: FullNodeState, figlet=False):
    """Show recently received offers while Splash is connected to the network."""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()
    win, main_win_size, pos = screen_win(stdscr, screenState, "live Splash offers")
    data = main_scope.data
    P_text = screenState.colorPairs["body"]
    P_error = screenState.colorPairs["error"]

    # Splash runs in the service (EXPLORING: services, internal/services.md): the offers are saved
    # also while roto is closed; this view reads its status and the offers DB. Roto starts Splash
    # only when the user agreed (installed it, or s here), or when a Splash outside roto does not
    # post to roto's hook (SERVICES.SplashJob)
    service = UTILS.service_status('splash')
    agreed = CONF.load_setting(SERVICES.SPLASH_AUTOSTART, False)
    can_start = not agreed and SERVICES.SPLASH_MANAGER.find_binary() is not None
    if can_start:
        screenState.footer_text += "| start Splash with roto=s "
    elif service is None and not SERVICES.SERVICE.running():
        screenState.footer_text += "| start the service=s "
    if "s" in keyboardState.keys and (can_start or service is None):
        try:
            if can_start:
                CONF.save_setting(SERVICES.SPLASH_AUTOSTART, True)  # from now on, at every start-up
            SERVICES.SERVICE.ensure()
            data["splash_service_error"] = None
        except Exception as e:
            data["splash_service_error"] = str(e)
    if data.get("splash_service_error"):
        status, status_color = f"the service did not start: {data['splash_service_error']}", P_error
    elif service is None and SERVICES.SERVICE.running():
        status, status_color = "the service is starting...", P_text
    elif service is None:
        status, status_color = "the service is not running: no offers are received", P_error
    else:
        pid, splash = service
        status = f"Splash in the service (pid {pid}): {splash}"
        status_color = P_error if splash.startswith(('error', 'not installed')) else P_text
    ELEMENTS.create_text(win, pos, status[:main_win_size.x - 3], status_color, bold=True)
    if service is not None and 'beside the Splash outside roto' in service[1]:
        # how the Splash outside roto could post to roto instead (then roto does not run its own)
        hook = f"http://{CONF.SPLASH_HOOK_HOST}:{CONF.SPLASH_HOOK_PORT}/offers"
        ELEMENTS.create_text(win, pos + UIgraph.Point(0, 1),
                             f"to use that one instead, start it with --offer-hook {hook}"[:main_win_size.x - 3], P_text)
        pos += UIgraph.Point(0, 1)
    pos += UIgraph.Point(0, 2)

    reload_in_thread(screenState, data, "load Splash offers",
                     lambda: {'splash_live_offers': WDB.load_splash_offers(limit=100),
                              'splash_live_count': WDB.splash_offer_count()},
                     1, ('splash_live_loading', 'splash_live_refresh', 'splash_live_error'), clock=time.monotonic)

    if data.get("splash_live_error"):
        ELEMENTS.create_text(win, pos, f"database error: {data['splash_live_error']}"[:main_win_size.x - 3],
                             P_error)
        return
    offers = data.get("splash_live_offers", [])
    if not offers:
        ELEMENTS.create_text(win, pos, "waiting for the first offer...", P_text)
        return

    rows, keys = _splash_offer_rows(offers)
    legends = ["last seen", "local digest", "seen", "offer", "full digest"]
    ELEMENTS.create_tab(
        win, screenState, main_scope, "splash_live_offers", rows, keys,
        fresh_table_colors(rows), False, pos,
        UIgraph.Point(main_win_size.x - 2, max(main_win_size.y - pos.y - 2, 5)),
        keyboardState, ScopeActions.exit_scope, False, False, legends,
        column_widths=[20, 12, 7, None, None], no_cache=True,
    )


SPLASH_STATUS_NOTE = ("active: it can be taken; taking: a bundle in the mempool takes it (the mempool recorder "
                      "saw it, not in a block yet); taken: the taker paid it (its nonce is in a spend of the block); "
                      "cancelled: its coins were spent without it (also by another offer of the same coins); "
                      "closed: a coin spent, taken or cancelled not found; expired: its time or height has passed; "
                      "unreadable: not an offer that can be read; unchecked: not read yet")


SPLASH_VIEW_STATUSES = ['all', 'active', 'taking', 'taken', 'cancelled', 'closed', 'expired', 'unreadable', 'unchecked']


def splash_side_text(sides, cats: dict, left: int = None) -> str:
    """What an offer gives or asks (WDB.read_splash_offer: [[asset, kind, amount]]), in units:
    `97.2 XCH`, `112.012 SBX` (the CAT names), an NFT by its id; '-' when not read yet. left: what is left
    of the amount of a partial offer, in mojos: `1.2 of 3 XCH` once a part is taken"""
    if sides is None:
        return '-'
    parts = []
    for asset, kind, amount in sides:
        if asset == 'xch':
            part = f"{UTILS.xch_amount(left)} of " if left is not None and left != amount else ''
            parts.append(f"{part}{UTILS.xch_amount(amount)} XCH")
        elif kind == 'singleton':
            parts.append(f"NFT {encode_puzzle_hash(bytes.fromhex(asset), 'nft')}")
        else:
            cat = CATNAME.cat_name(asset, cats) if cats else None
            ticker = (cat or {}).get('ticker') or asset[:8]
            part = f"{left / 1000:g} of " if left is not None and left != amount else ''
            parts.append(f"{part}{amount / 1000:g} {ticker}")
    return ' + '.join(parts) or '-'


def splash_price_text(offer: dict, cats: dict) -> str:
    """The price of an offer of XCH against one other asset: XCH per unit of it (`0.000703 XCH/SBX`),
    '-' for any other offer"""
    sides = (offer.get('offered') or [], offer.get('requested') or [])
    if not all(len(s) == 1 for s in sides):
        return '-'
    (give,), (ask,) = sides
    xch, other = (give, ask) if give[0] == 'xch' else (ask, give) if ask[0] == 'xch' else (None, None)
    if xch is None or other[1] == 'singleton' or not other[2]:
        return '-'
    ticker = ((CATNAME.cat_name(other[0], cats) or {}).get('ticker') if cats else None) or other[0][:8]
    price = (xch[2] / 1e12) / (other[2] / 1000)
    return f"{price:.6g} XCH/{ticker}"


def splash_fee_text(offer: dict) -> str:
    """The fee of the bundle that takes or ended an offer, in XCH; '-' without one (or not known)"""
    return f"{UTILS.xch_amount(offer['fee'])} XCH" if offer.get('fee') is not None else '-'


def splash_end_text(offer: dict) -> str:
    """When an offer ends: for an active one its expiry (time, or height), never without one; for
    an ended one when it ended"""
    def at(t):
        return datetime.fromtimestamp(t, timezone.utc).strftime('%m-%d %H:%M')
    if offer.get('status') in (None, 'active'):
        if offer.get('expires_time'):
            return f"until {at(offer['expires_time'])}"
        if offer.get('expires_height'):
            return f"until height {offer['expires_height']:,}"
        return 'never' if offer.get('status') else '-'
    return at(offer['ended_at']) if offer.get('ended_at') else '-'


def open_offer_bundle(scope: Scope, screenState: ScreenState, key):
    """enter on a saved offer: the bundle that takes or ended it, when it has one"""
    if key:
        return ScopeActions.open_transaction(scope, screenState, key)
    return None


def screen_splash_saved(stdscr, keyboardState, screenState: ScreenState,
                        fullNodeState: FullNodeState, figlet=False):
    """The offers received, saved in the local Splash database (prototype of the offers view): their
    status (checked by the service at each block), what they give and ask, when they end; a status
    list and a filter prompt"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update_2d()
    win, main_win_size, pos = screen_win(stdscr, screenState, "Splash offers")
    data = main_scope.data
    screenState.help_notes.append(f"status, checked by the service at each block: {SPLASH_STATUS_NOTE}")
    screenState.help_notes.append("asset: type a ticker, a name or an asset id and choose with enter: the offers that "
                                  "give or ask it (XCH and the CATs of the saved offers; all: every asset)")
    screenState.help_notes.append("search: a ticker (or xch) finds the offers that give or ask it; gives:SBX, asks:XCH "
                                  "one side only, pair:SBX/XCH both ways round (a ticker, xch or an asset id); times "
                                  "in UTC, like the date words after: and before:")
    screenState.help_notes.append("partial offers (their text starts with partial1, a search finds them): one can be taken "
                                  "in parts; gives: `1.2 of 3 XCH` is what is left of its amount, asks: the cost of the "
                                  "whole amount; active until all of it is taken or the maker takes back the rest")
    screenState.help_notes.append("price: XCH per unit of the other asset, for an offer of XCH against one CAT; fee: "
                                  "the fee of the bundle that takes or ended it (the mempool recorder saw it)")
    if 'splash_cats' not in data:
        data['splash_cats'] = CATNAME.load_cat_names()
        # the search finds a ticker in what an offer gives or asks (every CAT with that ticker)
        aliases = {'xch': ['xch']}
        for asset_id, cat in data['splash_cats'].items():
            for ticker, _ in cat['sources'].values():
                if ticker:
                    aliases.setdefault(ticker.strip().casefold(), []).append(asset_id)
        data['splash_aliases'] = aliases

    # the status list, the asset selector and the filter (rule 4): and, or, not, exact text, the date
    # words; side by side, the next row when the window is narrow (rule 7), the text fields on the
    # text row of the button (one row for the 2d selection)
    tab_name = "splash_saved_offers"
    value_width = max(map(len, SPLASH_VIEW_STATUSES))
    asset_length = len("asset: ") + 22
    search_length = max(30, min(60, main_win_size.x - 2 - 4))
    places = flow_places([len('status: ') + value_width + 7, asset_length + 1, search_length + 1], pos,
                         pos.x + main_win_size.x - 3)
    draw_status = lambda only_init, p=places[0]: ELEMENTS.create_button_menu(win, screenState, main_scope, 'status',
                                                                             SPLASH_VIEW_STATUSES, p, only_init,
                                                                             value_width=value_width)
    status_scope = draw_status(True)
    status = SPLASH_VIEW_STATUSES[status_scope.cursor % len(SPLASH_VIEW_STATUSES)]

    cats = data['splash_cats']
    assets = data.get('splash_assets') or {}
    if data.get('splash_asset_options_of') is not assets:  # the options, made again with the list
        options = [("all every asset", ["all", "every asset", "", ""], None)]
        for asset, n in sorted(assets.items(), key=lambda a: (-a[1], a[0])):
            if asset == 'xch':
                options.append(("xch chia", ["XCH", "Chia", f"{n:,} offers", ""], 'xch'))
                continue
            cat = CATNAME.cat_name(asset, cats) or {}
            ticker, name = cat.get('ticker') or asset[:8], cat.get('name') or ''
            options.append((f"{ticker} {name} {asset}", [ticker, name, f"{n:,} offers", asset[:16]], asset))
        data['splash_asset_options'], data['splash_asset_options_of'] = options, assets

    def choose_asset(scope, screen_state, key):
        data['splash_asset'] = key
        scope.data['prompt'] = '' if key is None else next(
            o[1][0] for o in data['splash_asset_options'] if o[2] == key)
        scope.data['cursor'] = len(scope.data['prompt'])
        data['splash_saved_query'] = None  # filter again now
        # then to the table, like enter in the search: the list closes, the field keeps the ticker
        return scopeAction_search_to_table(tab_name)(scope, screen_state)
    asset = data.get('splash_asset')

    search_scope = ELEMENTS.create_prompt(
        win, screenState, keyboardState, main_scope, "splash_offer_search", places[2] + UIgraph.Point(0, 1),
        "search: ", search_length, screenState.colorPairs["body"], True, False,
        custom_scope_function=scopeAction_search_to_table(tab_name), search=True,
    )
    pos = UIgraph.Point(pos.x, places[-1].y)
    search = search_scope.data.get("prompt", "")
    if screenState.activeScope is search_scope:
        screenState.footer_text += ("| gives:SBX | asks:XCH | pair:SBX/XCH | since=after:YYYY-MM-DD "
                                    "| until=before:YYYY-MM-DD ")
        if data.get(f"{tab_name}_rows"):
            screenState.footer_text += "| results=enter "

    query = (search, status, asset)

    def refresh_saved():
        text, after, before = WDB.split_splash_dates(search)
        text, sides = WDB.split_splash_sides(text)
        if asset:
            sides.append(('uses', [asset]))
        offers = WDB.load_splash_offers(
            ELEMENTS.parse_filter(text), after, before, limit=200,
            status=None if status == 'all' else status, aliases=data['splash_aliases'], sides=sides)
        # the fee of the bundle that takes or ended each, from the spend bundle DB
        hashes = [o['bundle_hash'] for o in offers if o['bundle_hash']]
        fees = {}
        if hashes and Path(CONF.DB_SB).exists():
            sb = sqlite3.connect(f"file:{CONF.DB_SB}?mode=ro", uri=True, timeout=CONF.SQL_TIMEOUT)
            try:
                fees = WDB.splash_bundle_fees(sb, hashes)
            finally:
                sb.close()
        for o in offers:
            o['fee'] = fees.get(o['bundle_hash'])
            o['bundle_saved'] = o['bundle_hash'] in fees
        result = {'splash_saved_offers': offers}
        # the assets of the saved offers (XCH and the CATs), loaded in the same thread every 5 min
        need_assets = 'splash_assets' not in data or time.monotonic() - data.get('splash_assets_at', 0) >= 300
        if need_assets:
            with screenState.lock:
                data['splash_saved_offers'] = offers
            try:
                result['splash_assets'] = WDB.splash_offer_assets()
            except Exception as e:
                CONF.logging(CONF.debug_logger, "DEBUG", f"Splash offer assets ERROR {e}")
                UTILS.logging_traceback("Splash offer assets")
            result['splash_assets_at'] = time.monotonic()
        return result

    # a new search: filter again now (a search typed meanwhile differs again when this one ends)
    if reload_in_thread(screenState, data, "Splash offers", refresh_saved, 2,
                        ('splash_saved_loading', 'splash_saved_refresh', 'splash_saved_error'),
                        due=data.get("splash_saved_query") != query, clock=time.monotonic):
        data["splash_saved_query"] = query

    offers = [] if data.get("splash_saved_error") else data.get("splash_saved_offers", [])
    data[f"{tab_name}_rows"] = len(offers)
    pos_labels = pos + UIgraph.Point(0, 3)  # right under the bottom rows of the button and the prompt (rule 7)
    pos += UIgraph.Point(0, 4)

    legend = ["last seen", "status", "gives", "asks", "price", "ends", "fee", "seen", "bundle", "offer", "digest"]
    if data.get("splash_saved_error"):
        rows, keys = [[f"error: {data['splash_saved_error']}"] + [''] * 10], ['error']
    elif not offers:
        message = "filtering..." if data.get("splash_saved_loading") else "no saved offer matches"
        rows, keys = [[message] + [''] * 10], ['none']
    else:
        cats = data['splash_cats']
        rows, keys = [], []
        for offer in offers:
            rows.append([datetime.fromtimestamp(offer["last_seen"], timezone.utc).strftime("%m-%d %H:%M"),
                         offer["status"] or 'unchecked',
                         splash_side_text(offer["offered"], cats, offer["amount_left"]), splash_side_text(offer["requested"], cats),
                         splash_price_text(offer, cats), splash_end_text(offer),
                         splash_fee_text(offer), offer["sightings"],
                         (f"0x{offer['bundle_hash']}" if offer.get("bundle_saved") else "not saved anymore")
                         if offer["bundle_hash"] else '-',
                         offer["offer"], offer["offer_digest"]])
            # enter opens the bundle that takes or ended it, when the spend bundle DB has it
            keys.append(f"0x{offer['bundle_hash']}" if offer.get("bundle_saved") else None)
    full_name = f"{main_scope.id}_{tab_name}"
    if full_name in screenState.scopes:
        tab_scope = screenState.scopes[full_name]
        if tab_scope.data.get("rows_query") != query:
            tab_scope.data["rows_query"] = query
            tab_scope.data["column_sizes"] = tab_scope.data["cached_data_table"] = None
            tab_scope.cursor = 0
    try:  # the words to highlight: the search without its date and side words
        text = WDB.split_splash_sides(WDB.split_splash_dates(search)[0])[0]
    except ValueError:
        text = search
    ELEMENTS.create_table(win, screenState, main_scope, tab_name,
                          ELEMENTS.TableSource(rows, keys, None),
                          ELEMENTS.TableLook(legend, widths=[11, 10, 20, 20, 20, 18, 16, 4, None, 20, None],
                                             highlight=ELEMENTS.filter_words(ELEMENTS.parse_filter(text))),
                          pos, UIgraph.Point(main_win_size.x - 2, max(main_win_size.y - pos.y - 2, 5)),
                          keyboardState, open_offer_bundle)
    table_scope = screenState.scopes.get(full_name)
    if table_scope is screenState.activeScope and offers and keys[table_scope.cursor % len(keys)]:
        screenState.footer_text += "| open bundle=enter "
    found = f"{len(offers):,} found" + (", the newest 200 shown" if len(offers) >= 200 else "")
    asset_text = None
    if asset:
        cat = CATNAME.cat_name(asset, data['splash_cats']) or {} if asset != 'xch' else {}
        asset_text = "XCH" if asset == 'xch' else f"{cat.get('ticker') or asset[:8]} ({asset[:8]}...)"
    title = " | ".join(t for t in (f"asset: {asset_text}" if asset_text else None,
                                    f"search results: {search}" if search else None) if t) or None
    table_labels(win, screenState, pos_labels, main_win_size.x - 2, found if offers else None,
                 screenState.colorPairs["title"], title)
    # the asset selector last: its open menu goes over the table (once a frame: it reads the keys)
    asset_scope, _ = ELEMENTS.create_prompt_dropdown(
        win, screenState, keyboardState, main_scope, "splash_asset", data['splash_asset_options'],
        places[1] + UIgraph.Point(0, 1), asset_length, 12, screenState.colorPairs["body"], choose_asset,
        pre_text="asset: ", empty_label="no CAT matches", column_max=[12, 24, 14, 16], search=False)
    if screenState.activeScope is asset_scope:
        screenState.footer_text += "| a ticker, a name or an asset id "
    draw_status(False)  # last: the open list goes over the rest


def screen_dex(stdscr, keyboardState: KeyboardState, screenState: ScreenState, fullNodeState: FullNodeState, figlet=False):

    width = screenState.screen_size.x
    height = screenState.screen_size.y

    # select pair
    make_pair_tickers_all()
    if 'dex' not in screenState.screen_data:
        screenState.screen_data["dex"] = {}
        screenState.screen_data["dex"]["tickers"] = loadAllTickers()
    if "idxFirst" not in screenState.screen_data:
        screenState.screen_data["dex"]["idxFirst"] = 0

    tickers = screenState.screen_data["dex"]["tickers"]
    select = screenState.activeScope.cursor
    idxFirst = screenState.screen_data["dex"]["idxFirst"]

    stdscr.attron(curses.color_pair(1))
    stdscr.addstr(11, 10, 'WHAT>>>? ' + str(tickers[0]))

    ymin = 22
    y = ymin
    yMax = 32
    yLines = yMax - ymin
    select = select % len(tickers)
    idxLast = idxFirst + yLines
    if select >= (idxLast):
        idxLast = select + 1
        idxFirst = idxLast - yLines
    elif idxFirst > select:
        idxFirst = select % len(tickers)
        idxLast = (idxFirst + yLines) % len(tickers)
    count = 0
    idTickers = range(len(tickers))
    dd = idTickers[idxFirst:idxLast]

    screenState.screen_data["dex"]["idxFirst"] = idxFirst

    for ticker, idCount in zip(tickers[idxFirst:idxLast], idTickers[idxFirst:idxLast]):
        # print(
        # propably string func is not capable of join emoji? no because it is working on WHAT>>>>
        if idCount == select:
            stdscr.attron(curses.color_pair(2))
            selTicker = ticker
        else:
            stdscr.attron(curses.color_pair(1))

        stdscr.addstr(y, 10, 'WHAT>>>? ' + str(idCount) + ' ' + ticker["base_name"] + "/" + ticker["target_name"])

        y += 1
        count += 1
        y = y % height

    stdscr.addstr(50, 10, 'WHAT>>>? ' + str(select) + ' / idxLast ' + str(idxLast) + 'idx first ' + str(idxFirst) + ' ' + str(dd))

#    if key == curses.KEY_ENTER or key == 10 or key == 13:
#        screen = "TradePair"
#        select = 0
    if keyboardState.enter is True:
        screenState.screen = screenState.menu[screenState.selection]
    if keyboardState.moveUp:
        screenState.selection -= 1
    if keyboardState.moveDown:
        screenState.selection += 1
    if keyboardState.esc is True:
        screenState.screen = 'main'


def screen_intro(stdscr, keyboardState, screenState: ScreenState, fullNodeState: FullNodeState):
    """Intro screen"""

    width = screenState.screen_size.x
    height = screenState.screen_size.y

    # intro
    text = 'rototiller'

    sizeX, sizeY = TEXT.sizeText(text, DOOM_FONT)
    stdscr.bkgd(' ', curses.color_pair(screenState.colorPairs["intro"]))

    screenState.scope_exec_args = [screenState]
    active_scope = screenState.activeScope
    active_scope.update(False)

    if height > sizeY * 2 and width > sizeX * 2:

        s = TEXT.renderFont(text, DOOM_FONT)
        s_height = len(s)
        s_length = len(s[0])

        x = (width - s_length) // 2
        y = (height - s_height) // 2
        for n, line in enumerate(s):
            stdscr.addstr(y + n, x, line, curses.A_BOLD)

    else:
        textLength = len(text)
        x = (width - textLength) // 2
        y = height // 2

        stdscr.addstr(y, x, text, curses.A_BOLD)


def menu_select_s(stdscr, screenState: ScreenState, name: str, menu_list: list, point: UIgraph.Point,
                  color_pairs, color_pairs_sel, parent_scope: Scope,
                  figlet=False):
    """Create a menu at given coordinate.
    point is a UIgraph.Point(x,y)
    """

    name = f"{parent_scope.id}_{name}"

    if name not in screenState.screen_data["scopes"]:
        scope = Scope()
        scope.parent_scope = parent_scope
        parent_scope.sub_scopes[name] = scope
        screenState.screen_data["scopes"][name] = scope

    scope = screenState.screen_data["scopes"][name]
    if scope.active:
        scope.update_no_sub(len(menu_list))

    select = scope.cursor

    if figlet:

        s_height = FUTURE_FONT.height

        if scope.active:
            stdscr.addstr(point.y + len(menu_list) * s_height + 1, point.x, "H" * 10)
        elif scope.selected():
            stdscr.addstr(point.y + len(menu_list) * s_height + 1, point.x, "-" * 10)

        for i, item in enumerate(menu_list):
            if select == i:
                stdscr.attron(curses.color_pair(color_pairs_sel))
            else:
                stdscr.attron(curses.color_pair(color_pairs))
            text = (str(i) + " - " + str(item))
            s = TEXT.renderFont(text, FUTURE_FONT)
            for n, line in enumerate(s):
                stdscr.addstr(point.y + i * s_height + n, point.x, line)
    else:

        if scope.active:
            stdscr.addstr(point.y + len(menu_list) + 1, point.x, "H" * 10)
        elif scope.selected():
            stdscr.addstr(point.y + len(menu_list) + 1, point.x, "-" * 10)

        for i, item in enumerate(menu_list):
            if select == i:
                stdscr.attron(curses.color_pair(color_pairs_sel) | curses.A_BOLD)
            else:
                stdscr.attron(curses.color_pair(color_pairs) | curses.A_BOLD)
            stdscr.addstr(point.y + i, point.x, (str(i) + " - " + str(item)))


def screen_coin_wallet(stdscr, keyboardState, screenState: ScreenState, fullNodeState: FullNodeState):
    """ waooolllet """
    # rename Token wallet

    width = screenState.screen_size.x
    height = screenState.screen_size.y

    wallet_win = createFullSubWin(stdscr, screenState, height, width)
    wallet_win.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))

    # wallet
    pk: PkState = screenState.public_keys[screenState.active_pk[0]]
    wallets: Dict[int, WalletState] = pk.wallets
    finger = pk.fingerprint

    active_scope: Scope = screenState.activeScope
    main_scope = active_scope.main_scope
    tail = main_scope.data['tail']

    coin_wallet: WalletState = wallets[tail]
    pos = UIgraph.Point(0,0)
    P_text = screenState.colorPairs["body"]
    ELEMENTS.create_text_figlet(wallet_win, pos, SMALL_FONT, f"{coin_wallet.name} - {coin_wallet.ticker}", P_text)
    #ELEMENTS.create_text_figlet(wallet_win, pos, SMALL_FONT, f"Ticker: {coin_wallet.ticker} - {coin_wallet.name}", P_text)
    #pos += UIgraph.Point(0, SMALL_FONT.height + 1)
    #ELEMENTS.create_text_figlet(wallet_win, pos, STANDARD_FONT, f"Ticker: {coin_wallet.ticker} - {coin_wallet.name}", P_text)
    #pos += UIgraph.Point(0, STANDARD_FONT.height + 1)
    #ELEMENTS.create_text_figlet(wallet_win, pos, SMBLOCK_FONT, f"Ticker: {coin_wallet.ticker} - {coin_wallet.name}", P_text)
    tail_str = str(tail)
    if tail == XCH_FAKETAIL:
        tail_str = 'chia'

    tags = ['Ticker', 'Name', 'tail', 'confirmed balance', 'spendable balance', 'upnspent coin count', 'wallet block height']
    values = [
        coin_wallet.ticker,
        coin_wallet.name,
        tail_str,
        coin_wallet.confirmed_wallet_balance,
        coin_wallet.spendable_balance,
        coin_wallet.unspent_coin_count,
        coin_wallet.block_height]

    length1 = 30
    length2 = 20

    pos += UIgraph.Point(1, SMALL_FONT.height + 1)
    sel_col = (screenState.colorPairs['tab_soft'], screenState.colorPairs['tab_dark'])
    for i in range(len(tags)):
        P_col = sel_col[i % 2]
        text = ' ' + str(tags[i]) + (length1 - len(str(tags[i]))) * ' '
        ELEMENTS.create_text(wallet_win, pos, text, P_col, True)
        pos_t = pos + UIgraph.Point(20,0)
        text = ' ' + str(values[i]) + (length2 - len(str(values[i]))) * ' '
        #wallet_win.attron(curses.A_REVERSE)
        ELEMENTS.create_text(wallet_win, pos_t, text, P_col, True)
        pos += UIgraph.Point(0,1)
        #wallet_win.attroff(curses.A_REVERSE)

    # show coins by coin
    # coin record data
    #      "coin": {
    #    "amount": 1100,
    #    "parent_coin_info": "0x9cf871f0c36acda6f98f791fac46530267531d87b854d5b9165aeba0b6e68eda",
    #    "puzzle_hash": "0x3672ba488b54541bb2e3a4ba7f9bdcb31def750e07f584244d73e224b462f60e"
    #  },
    #  "coinbase": false,
    #  "confirmed_block_index": 6388435,
    #  "spent_block_index": 0,
    #  "timestamp": 1734944921

    screenState.scope_exec_args = [screenState]
    main_scope.update()

    menu_actions = ['contemplate', 'receive', 'send', 'manage']
    pos += UIgraph.Point(0,2)
    pos_menu_actions_button = pos.deepcopy()

    def menu_actions_button(only_init):
        return ELEMENTS.create_button_menu(stdscr, screenState, main_scope,
                                           "action menu", menu_actions.copy(),
                                           pos_menu_actions_button, only_init)

    menu_actions_scope: Scope = menu_actions_button(True)
    active_action = menu_actions[menu_actions_scope.cursor]

    # pos += UIgraph.Point(0,3)

    match active_action:
        case 'contemplate':
            ELEMENTS.create_text(wallet_win, UIgraph.Point(20,30), "booeeee", P_text, True)
            pos_buttons = pos + UIgraph.Point(len("action menu: ") + len(active_action) + 8, 0)
            menu_coins = ['coin by coin', 'by address', 'by transaction']

            def menu_coins_button(only_init):
                return ELEMENTS.create_button_menu(stdscr, screenState, main_scope,
                                                   "coin menu", menu_coins.copy(),
                                                   pos_buttons, only_init)

            menu_coins_scope: Scope = menu_coins_button(True)

            active_coin_view = menu_coins[menu_coins_scope.cursor]

            pos += UIgraph.Point(0,3)

            #ELEMENTS.create_text(wallet_win, UIgraph.Point(20,20), str(active_coin_view), P_text, True)
            #ELEMENTS.create_text(wallet_win, UIgraph.Point(10,20), "mono", P_text, True)

            match active_coin_view:
                case 'coin by coin':

                    coins_table_legend = [
                        'coin id',
                        'amount',
                        'address',
                        'confirmed block index',
                        'timestamp'
                    ]


                    ELEMENTS.create_text(wallet_win, pos, 'coin by coin', P_text, True)
                    coins_table = []
                    for c in coin_wallet.coins:
                        new_coin = []
                        coin = c['coin']
                        coin_id = 0
                        new_coin.append(coin_id)
                        new_coin.append(coin['amount'])
                        address = coin['puzzle_hash']
                        new_coin.append(address)
                        confirmed_block = c['confirmed_block_index']
                        new_coin.append(confirmed_block)
                        timestamp = datetime.fromtimestamp(c['timestamp']).strftime('%Y-%m-%d %H:%M:%S')
                        new_coin.append(timestamp)

                        coins_table.append(new_coin)

                    if len(coin_wallet.coins) == 0:
                        coins_table.append([' '] * len(coins_table_legend))

                    tab_size = UIgraph.Point(width - 2, height - pos.y - 6)

                    ELEMENTS.create_tab(wallet_win,
                                        screenState,
                                        main_scope,
                                        "spendable_coins",
                                        coins_table,
                                        None,
                                        None,
                                        False,
                                        pos,
                                        tab_size,
                                        keyboardState,
                                        ScopeActions.exit_scope,
                                        False,
                                        False,
                                        coins_table_legend)

                case 'by address':
                    ELEMENTS.create_text(wallet_win, pos, 'coin by address', P_text, True)
                    pos += UIgraph.Point(0,1)
                    #for c in coin_wallet.coins:
                    #    c = c['coin']
                    #    c_text = f"pop coin {c['amount'] / mojo}, {c['puzzle_hash']}"
                    #    #c_text = f"coin {c.coin.amount}, {c.coin.puzzle_hash.hex()}"
                    #    ELEMENTS.create_text(wallet_win, pos, c_text, P_text, True)
                    #    #wallet_win.addstr(y, 10, c_text)
                    #    pos += UIgraph.Point(0,1)
                    #    ELEMENTS.create_text(wallet_win, pos, str(c), P_text, True)
                    #    pos += UIgraph.Point(0,1)
                    #    ELEMENTS.create_text(wallet_win, pos, str(c.keys()), P_text, True)
                    #    print("keys")
                    #    print(c)
                    #    print(c.keys())

                    # show coins by address
                    addresses_table_legend = [
                        'address',
                        'amount',
                        'number of coins',
                    ]

                    ELEMENTS.create_text(wallet_win, pos, 'list coins by address', P_text, True)
                    pos += UIgraph.Point(0,1)
                    addresses = {}
                    for c in coin_wallet.coins:
                        c = c['coin']
                        adx = c['puzzle_hash']
                        if adx in addresses:
                            addresses[adx].append(c['amount'])
                        else:
                            addresses[adx] = [c['amount']]
                    addresses_table = []
                    for i in addresses:
                        new_add = []
                        new_add.append(i)
                        new_add.append(sum(addresses[i]))
                        new_add.append(len(addresses[i]))

                        addresses_table.append(new_add)

                    if len(coin_wallet.coins) == 0:
                        addresses_table.append([' '] * len(addresses_table_legend))

                    ELEMENTS.create_tab(wallet_win,
                                        screenState,
                                        main_scope,
                                        "spendable_coins_add",
                                        addresses_table,
                                        None,
                                        None,
                                        False,
                                        pos,
                                        UIgraph.Point(60,10),
                                        keyboardState,
                                        ScopeActions.exit_scope,
                                        False,
                                        False,
                                        addresses_table_legend)
                case 'by transactions':
                    # for each tx:
                    # transaction id
                    # show to address: (real and not for cats)
                    # show amount
                    # show all addittion and removals

                    # show somewhere that transaction history is not deterministic and info can change
                    # if wallet is resynced. keep offer and transaction data somewhere

                    # we need nested table, to show all the inner data in a clear way 



                    # maybe later
                    # Transaction 7c0a73de82b4b0bffdbaef64a3c53064dede8b2fa9cad43fdb19a4c7179aa979
                    # Status: Confirmed
                    # Amount sent: 98 Spacebucks
                    # To address: xch1plygqsuv78z4fvqem2j5y34ja8q43sf0yy485qtlr7cjeyrcf4yqjun3jk
                    # Created at: 2025-05-01 11:50:12

                    # Transaction 6fec42dff0732393e80d5c91482acaced606a28ccd356f0456a883fef6502a03
                    # Status: Confirmed
                    # Amount sent: 99 Spacebucks
                    # To address: xch1plygqsuv78z4fvqem2j5y34ja8q43sf0yy485qtlr7cjeyrcf4yqjun3jk
                    # Created at: 2025-05-01 11:25:30

                    # Transaction aab16c799071bcf742684a626a5fa0a43319ef4d5cdc73ce6fd1a4899508590f
                    # Status: Confirmed
                    # Amount sent: 64000 Spacebucks
                    # To address: xch1ts9vg2fruyfqqasr0zyzlc3hzsajwhukvslcxpq999dnzwnswkqqsq8sej
                    # Created at: 2025-01-09 12:01:20
                    pass

            menu_coins_scope: Scope = menu_coins_button(False)

        case 'receive':
            #1 show last address
            # address | times used this asset | active coins | times used by any asset
            # address | times used | active coins
            text = "Last address: "
            ELEMENTS.create_text(wallet_win, pos, text, P_col, True)
            pos += UIgraph.Point(0,1)

            # load addresses using the chunkloader
            # the addressses it could be shared with all other cats and xch...
            # so what...?
            if 'address_loader' not in main_scope.data:
                conn = sqlite3.connect(DB_WDB, timeout=SQL_TIMEOUT)
                table_name = 'addresses'
                chunk_size = 12  # height * 2  # to be sure to have at least 2 full screen of data
                offset = 0  # start from 0
                finger = screenState.active_pk[0]
                pk_state_id = WDB.retrive_pk(conn, finger)[0]
                filters = {'pk_state_id': pk_state_id, 'hardened': False}
                main_scope.data['address_loader'] = WDB.DataChunkLoader(DB_WDB, table_name, chunk_size, offset, filters=filters)
                conn.close()

            data_chunk_loader: WDB.DataChunkLoader = main_scope.data['address_loader']

            ELEMENTS.create_tab(wallet_win,
                                screenState,
                                main_scope,
                                "addresses",
                                None,  # data_table => using chunk loader
                                None,
                                None,
                                False,
                                pos,
                                UIgraph.Point(60,10),
                                keyboardState,
                                ScopeActions.exit_scope,
                                False,
                                False,
                                None,  # addresses_table_legend,
                                chunk_loader=data_chunk_loader)  # it went in column_widths

            # conn creation should be more logic inside the update, so i can be 
            # created only when needed
            data_chunk_loader.update_loader()

            #2 show all address
            pass
        case 'send':
            text = "Reciving address: "
            ELEMENTS.create_text(wallet_win, pos, text, P_text, True)
            pos_ins = pos + UIgraph.Point(len(text), 5)
            pre_text = "add address: "
            ELEMENTS.create_prompt(wallet_win, screenState, keyboardState, main_scope, 'add', pos_ins,
                                   pre_text, 60, P_text, True, False)
            pos_ins += UIgraph.Point(0,1)
            pre_text = "add amount:  "
            ELEMENTS.create_prompt(wallet_win, screenState, keyboardState, main_scope, 'amount', pos_ins,
                                   pre_text, 60, P_text, True, False)
            pos_ins += UIgraph.Point(0,1)
            pre_text = "add fee:     "
            ELEMENTS.create_prompt(wallet_win, screenState, keyboardState, main_scope, 'fee', pos_ins,
                                   pre_text, 60, P_text, True, False)
            pos_ins += UIgraph.Point(0,3)


            ## test double
            text = "Reciving address: "
            ELEMENTS.create_text(wallet_win, pos_ins, text, 60, P_text, True)
            pos_ins = pos_ins + UIgraph.Point(len(text), 0)
            pre_text = "add address: "
            ELEMENTS.create_prompt(wallet_win, screenState, keyboardState, main_scope, 'addd', pos_ins,
                                   pre_text, 60, P_text, True, False)
            pos_ins += UIgraph.Point(0,2)
            pre_text = "add amount:  "
            ELEMENTS.create_prompt(wallet_win, screenState, keyboardState, main_scope, 'amountt', pos_ins,
                                   pre_text, 60, P_text, True, False)
            pos_ins += UIgraph.Point(0,2)
            pre_text = "add fee:     "
            ELEMENTS.create_prompt(wallet_win, screenState, keyboardState, main_scope, 'feee', pos_ins,
                                   pre_text, 60, P_text, True, False)
            pos_ins += UIgraph.Point(0,2)
            pass
            # show the filling fields
            # add menu to chose auto or manual coin selection toggle
            # if manual, add two tables, one for selection and one for selected
        case 'manage':
            pass
            # option to split or merge

    menu_actions_scope: Scope = menu_actions_button(False)



    #send_button_text = "Send"
    #send_button = ELEMENTS.create_button(stdscr, screenState, main_scope, send_button_text, pos)

    #pos_buttons = pos + UIgraph.Point(len(send_button_text) + 8, 0)
    #receive_button_text = "Receive"
    #receive_button = ELEMENTS.create_button(stdscr, screenState, main_scope, receive_button_text, pos_buttons)

    #pos_buttons += UIgraph.Point(len(receive_button_text) + 8, 0)
    #transactions_button_text = "Transactions"
    #transactions_button = ELEMENTS.create_button(stdscr, screenState, main_scope, 
    #                                            transactions_button_text, pos_buttons)






    #ELEMENTS.create_text(wallet_win, pos, f"len of the adds: {len(addresses)}", P_text, True)
    pos += UIgraph.Point(0,1)
    #for k, amounts in addresses.items():
    #    add_text = f"address: {k}, amount: {sum(amounts) / mojo}, n. coins: {len(amounts)}"
    #    ELEMENTS.create_text(wallet_win, pos, add_text, P_text, True)
    #    pos += UIgraph.Point(0,1)

    #ELEMENTS.create_text(wallet_win, pos, f"list of transactions", P_text, True)
    pos += UIgraph.Point(0,1)
    # show coins by address
    for t in coin_wallet.transactions:
        #wallet_win.addstr(y, 10, f"address: {t.to_puzzle_hash}, amount: {str(t.amount)}, n. type: {t.name}")
        pass
    # interface
    # button to select the visualization: transactions, coins, addresses


def screen_fingers(stdscr, keyboardState, screenState, fullNodeState: FullNodeState):

    width = screenState.screen_size.x
    height = screenState.screen_size.y

    wallet_win = createFullSubWin(stdscr, screenState, height, width)
    wallet_win.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))

    activeScope = screenState.activeScope
    screenState.scope_exec_args = [screenState]

    handler = screen_wallet
    for finger in screenState.public_keys:
        if finger not in screenState.scopes:
            newScope = Scope(finger, handler, screenState)
            newScope.exec = ScopeActions.activate_scope_and_set_pk
            newScope.parent_scope = activeScope
            activeScope.sub_scopes[finger] = newScope

    fingers_str = []
    for finger in activeScope.sub_scopes:
        pk_state: PkState = screenState.public_keys[finger]
        fing_name = str(finger) + " - " + pk_state.label
        if finger == screenState.active_pk[0]:
            fingers_str.append(f"{fing_name} >")
        else:
            fingers_str.append(fing_name)

    activeScope.update()

    menu_size_xy = [0, 0]
    for f in fingers_str:
        sizeX, sizeY = TEXT.sizeText(f, FUTURE_FONT)
        menu_size_xy[1] += sizeY
        if menu_size_xy[0] < sizeX:
            menu_size_xy[0] = sizeX

    # base_point_menu: UIgraph.Point = None
    figlet_bool = None
    if menu_size_xy[0] < width / 2 and menu_size_xy[1] < height / 2:
        figlet_bool = True
    else:
        figlet_bool = False

    # change immision point to Point
    wallet_win.addstr(8, 10, "select fingerprint:")
    wallet_win.addstr(9, 10, u'\u2594' * 19)
    menu_select(wallet_win, fingers_str, activeScope.cursor,
                [10, 10], screenState.colorPairs['body'], screenState.colorPairs["body_sel"],
                figlet_bool)

    # if no chia node/wallet are active next step give an error
    # implent user message no node. Maybe finally is processed only if no exception
    # arise select = select % len(screenState.public_keys)


def screen_wallet(stdscr, keyboardState, screenState: ScreenState, fullNodeState: FullNodeState):

    width = screenState.screen_size.x
    height = screenState.screen_size.y

    wallet_win = createFullSubWin(stdscr, screenState, height, width)
    wallet_win.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))

    #spacescan query
    #https://api-fin.spacescan.io/cats?version=0.1.0&network=mainnet&page=2&count=100

    try:
        active_scope: Scope = screenState.activeScope
        main_scope: Scope = active_scope.main_scope
        screenState.scope_exec_args = [screenState]

        # wallet
        finger = main_scope.name
        pk: PkState = screenState.public_keys[finger]
        wallets: Dict[int, WalletState] = pk.wallets
        finger = pk.fingerprint

        #info to dispaly
        #ifnger public key and to right, totatal value of the wallet, usd, xch
        #new all the coin, short name | graph | balance | usd value | xch value |
        #SINGLE -> red or green price with the variation of the week

        margin = 3
        pos = UIgraph.Point(margin, 1)

        # WALLET VALUE
        xch_amount = "xch 1230.43"
        btc_amount = "BTC 0.44321"
        usd_amount = "$ 23.234.38"

        items = [xch_amount, btc_amount, usd_amount]
        item_colors = ['xch', 'btc', 'dollar']
        spaces = 2
        pre_text = "Total wallet value: "

        P_text = screenState.colorPairs["body"]
        ELEMENTS.create_text(wallet_win, pos, pre_text, P_text, True)

        pos_values = pos + UIgraph.Point(len(pre_text) + 2 * spaces, 0)
        length = 0
        for item in items:
            length += len(item) + 2 * spaces

        for item, item_color in zip(items, item_colors):
            length = len(item) + 2 * spaces

            text_color_pair = UIgraph.customColorsPairs_findByValue(
                screenState.cursesColors,
                screenState.colorPairs[item_color])
            text_color_background = text_color_pair[1]
            default_background = UIgraph.customColors_findByValue(
                screenState.cursesColors,
                screenState.colors["background"])

            new_pair = (text_color_background, default_background)
            P_frame = UIgraph.addCustomColorTuple(
                new_pair,
                screenState.cursesColors
            )
            P_text = screenState.colorPairs[item_color]

            if False:
                ELEMENTS.create_text_double_space(
                    wallet_win, pos_values, f"  {item}  ", P_text,
                    P_frame, 3, True)
                pos_values += UIgraph.Point(length + 2, 0)
            else:
                #pos_t = pos_values + UIgraph.Point(0, 1)
                ELEMENTS.create_text(wallet_win, pos_values, f"  {item}  ", P_text, True)
                pos_values += UIgraph.Point(length, 0)

        # OPTION BURTONS

        # pos += UIgraph.Point(0,2)
        #button_graph = ELEMENTS.create_button(stdscr, screenState, main_scope,
        #                                      "Graph mode", pos)

        # CHIA WALLET DATA
        chia_wallet = wallets[XCH_FAKETAIL]
        chia_ticker = chia_wallet.ticker
        chia_balance = chia_wallet.confirmed_wallet_balance
        chia_coins_data: CoinPriceData = CoinPriceData()
        try:
            chia_coins_data = screenState.coins_data[XCH_FAKETAIL]
        except:
            logging(debug_logger, "DEBUG", f'still no coin data for {chia_ticker}')
        chia_current_price_currency = chia_coins_data.current_price_currency
        chia_historic_price_currency = chia_coins_data.historic_price_currency

        pre_text = "Chia wallet:"
        pos += UIgraph.Point(0,2)
        P_text = screenState.colorPairs["body"]
        ELEMENTS.create_text(wallet_win, pos, pre_text, P_text, True)

        P_chia = screenState.colorPairs["tab_soft"]
        P_chia_bg = screenState.colorPairs["tab_soft_bg"]
        data_table_legend = [
            "XCH Balance",
            "BTC price",
            "BTC 7d %",
            "USD price",
            "USD 7d %",
            "BTC value",
            "USD value"]

        btc_coin_data: CoinPriceData = screenState.coins_data[BTC_FAKETAIL]
        btc_current_price_currency = btc_coin_data.current_price_currency
        btc_historic_price_currency = btc_coin_data.historic_price_currency
        chia_current_price_btc = chia_current_price_currency / btc_current_price_currency

        chia_historic_price_btc = convert_historic_price_to_currency(
            list(btc_historic_price_currency.keys()), list(btc_historic_price_currency.values()),
            list(chia_historic_price_currency.keys()), list(chia_historic_price_currency.values()),
            True)

        hpc_keys = list(chia_historic_price_currency.keys())  # timestamps
        hpb_keys = list(chia_historic_price_btc.keys())  # timestamps
        chia_historic_price_currency_graph = []
        chia_historic_price_currency_table = [1,0]
        if len(hpc_keys) > 0:
            chia_historic_price_currency_graph = chia_historic_price_currency.copy()
            chia_historic_price_currency_table = [
                chia_historic_price_currency[hpc_keys[0]],
                chia_historic_price_currency[hpc_keys[-1]]]
            chia_historic_price_btc_table = [
                chia_historic_price_btc[hpb_keys[0]],
                chia_historic_price_btc[hpb_keys[-1]]]
        data_table = [[
            chia_balance,
            chia_current_price_btc,  # btc
            chia_historic_price_btc_table,  # btc
            chia_current_price_currency,
            chia_historic_price_currency_table,
            chia_balance * chia_current_price_btc,
            chia_balance * chia_current_price_currency]]

        transposed_table = [[row[i] for row in data_table] for i in range(len(data_table[0]))]
        data_table = transposed_table

        color_up = screenState.colors['azure_up']
        color_down = screenState.colors['white_down']
        format_funcs = [
            [(ft_standar_number_format, [], {'sig_digits': 5, 'max_size': 10})],
            [(ft_standar_number_format, [5,10], {})],
            [
                (ft_price_trend, [], {}),
                (ft_percentage_move, [color_up, color_down], {})
            ],
            [(ft_standar_number_format, [], {'sig_digits': 5, 'max_size': 10})],
            [
                (ft_price_trend, [], {}),
                (ft_percentage_move, [color_up, color_down], {})
            ],
            [(ft_standar_number_format, [], {'sig_digits': 5, 'max_size': 10})],
            [(ft_standar_number_format, [], {'sig_digits': 5, 'max_size': 10})],
        ]
        data_table, data_table_color = format_tab(data_table, format_funcs)

        # chia tab
        pos += UIgraph.Point(0,2)
        # rows 2 lines tall (the arguments of the old create_tab_large were shifted: the name in
        # place of the activation)
        ELEMENTS.create_table(
            wallet_win, screenState, main_scope, "chia_data",
            ELEMENTS.TableSource(data_table, [XCH_FAKETAIL], data_table_color),
            ELEMENTS.TableLook(data_table_legend, row_height=2),
            pos, UIgraph.Point(150, 6), keyboardState, ScopeActions.open_coin_wallet)

        #if button_graph.bool and False: # never graph
        if False:

            pos += UIgraph.Point(0,7)
            graph_height = 8
            graph_win = wallet_win.subwin(graph_height, width - 8, pos.y, pos.x)  # y, x
            graph_win.bkgd(' ', curses.color_pair(screenState.colorPairs["tab_dark_bg"]))
            graph_win.erase()
            prices = list(chia_historic_price_currency_graph.values())
            timestamp = list(chia_historic_price_currency_graph.keys())
            if len(prices) < 1:
                prices = [chia_current_price_currency]
                timestamp = [chia_coins_data.current_price_date]
            #wallet_win.addstr(pos.y, 10, f"the cat is: {prices}")
            #debug_win.addstr(y0 + 1,70, f"len: {len(prices)}; time {timestamp[0]} and prices; {prices[0]}")
            #prices, timestamp = DEX.getHistoricPriceFromTail(cat, 7)
            C_soft_background = screenState.colors["tab_soft"]
            C_dark_background = screenState.colors["tab_dark"]
            C_graph = UIgraph.addCustomColorTuple(
                (color_up, C_soft_background),
                screenState.cursesColors)
            UIgraph.drawPriceGraph(graph_win, screenState, prices, timestamp, 7, C_graph)
            # create chia graph
            pos += UIgraph.Point(0,graph_height)
        else:
            pos += UIgraph.Point(0,6)

        # CAT WALLET DATA
        tickers = []
        balances = []
        current_prices_xch = []
        historic_prices_xch = []
        current_prices_currency = []
        historic_prices_currency = []
        total_values_xch = []
        total_values_currency = []

        for wallet_dicKey in wallets:
            if wallet_dicKey == XCH_FAKETAIL:
                continue
            wallet = wallets[wallet_dicKey]
            tickers.append(wallet.ticker)
            balances.append(wallet.confirmed_wallet_balance)
            cat_coins_data: CoinPriceData = CoinPriceData()
            try:
                cat_coins_data = screenState.coins_data[wallet_dicKey]
            except:
                logging(debug_logger, "DEBUG", f'still no coin data for {wallet.ticker}')
            current_prices_xch.append(cat_coins_data.current_price)
            historic_prices_xch.append(cat_coins_data.historic_price)
            current_prices_currency.append(cat_coins_data.current_price_currency)
            historic_prices_currency.append(cat_coins_data.historic_price_currency)
            try:
                xch_value = wallet.confirmed_wallet_balance * cat_coins_data.current_price
                total_values_xch.append(xch_value)
                total_values_currency.append(xch_value * chia_current_price_currency)
            except:
                logging(debug_logger, "DEBUG", f'still no coin data for {wallet.ticker} or {chia_ticker}')
                total_values_xch.append(None)
                total_values_currency.append(None)

        ###### TEMP mod to have only first and last value if the history #####
        # next we have to create the alternarive view with the full graph or
        # simple number
        # make only the first and the last value for the hisotric data
        # maybe it was better to have 2 list for the historic prices
        historic_prices_xch_graph = historic_prices_xch.copy()
        historic_prices_xch_tab = []  # prices for the 7d percentage move
        historic_ts_xch_tab = []

        # prepare data for the percentage move
        for hpx in historic_prices_xch:
            if hpx is not None and len(hpx) > 1:
                hpx_keys = list(hpx.keys())
                hpx = [hpx[hpx_keys[0]], hpx[hpx_keys[-1]]]
                historic_prices_xch_tab.append(hpx)
                historic_ts_xch_tab.append([hpx_keys[0], hpx_keys[-1]])
            else:
                historic_prices_xch_tab.append([])
                historic_ts_xch_tab.append([])

        historic_prices_currency_tab = []  # prices for the 7d percentage move
        historic_prices_currency_graph = historic_prices_currency.copy()
        historic_ts_currency_tab = []

        for hpc in historic_prices_currency:
            if hpc is not None and len(hpc) > 1:
                hpc_keys = list(hpc.keys())
                hpc = [hpc[hpc_keys[0]], hpc[hpc_keys[-1]]]
                historic_prices_currency_tab.append(hpc)
                historic_ts_currency_tab.append([hpc_keys[0], hpc_keys[-1]])
            else:
                historic_prices_currency_tab.append([])
                historic_ts_currency_tab.append([])

        ### CAT TABLE FORMATTING
        dataTable = [tickers, balances, current_prices_xch, historic_prices_xch_tab,
                     current_prices_currency, historic_prices_currency_tab,
                     total_values_xch, total_values_currency]

        color_up = screenState.colors['azure_up']
        color_down = screenState.colors['white_down']
        format_funcs = [
            [(ft_standar_number_format, [], {'sig_digits': 5, 'max_size': 10})],
            [(ft_standar_number_format, [], {'sig_digits': 5, 'max_size': 10})],
            [(ft_standar_number_format, [5,10], {})],
            [
                (ft_price_trend, [], {}),
                (ft_percentage_move, [color_up, color_down], {})
            ],
            [(ft_standar_number_format, [], {'sig_digits': 5, 'max_size': 10})],
            [
                (ft_price_trend, [], {}),
                (ft_percentage_move, [color_up, color_down], {})
            ],
            [(ft_standar_number_format, [], {'sig_digits': 5, 'max_size': 10})],
            [(ft_standar_number_format, [], {'sig_digits': 5, 'max_size': 10})],
        ]
        dataTable, data_table_color = format_tab(dataTable, format_funcs)

        data_table_legend = ["Symbol",
                             "Balance",
                             "XCH price",
                             "XCH 7d %",
                             "USD price",
                             "USD 7d %",
                             "XCH value",
                             "USD value"]
        pre_text = "CAT wallets:"
        wallet_win.addstr(pos.y + 1, pos.x, pre_text, curses.A_BOLD)

        try:
            ### add row with all the value of the portfolio, btc, xch, usd
            ### create some frame for it?
            ###
            ### add button to chose currency BTC or USD and
            ### visualization (auto, small, big)
            ###
            ### add chia line with frame
            ###
            ### add tab with frame
            data_table_keys = list(wallets.keys())
            # pop 'chia', it should the first one
            data_table_keys.pop(0)
            main_scope.update()

            pos += UIgraph.Point(0,3)
            tab_size = UIgraph.Point(width - 2, height - pos.y - 6)
            #if not button_graph.bool:
            if True:
                ELEMENTS.create_tab(wallet_win,
                                    screenState,
                                    main_scope,
                                    "coins_data",
                                    dataTable,
                                    data_table_keys,
                                    data_table_color,
                                    True,
                                    pos,
                                    tab_size,
                                    keyboardState,
                                    ScopeActions.open_coin_wallet,
                                    True,
                                    False,
                                    data_table_legend)
            else:
                row_size = 5
                # rows row_size lines tall (create_tab_large took a graph per row, never drawn)
                ELEMENTS.create_table(
                    wallet_win, screenState, main_scope, "coins_data",
                    ELEMENTS.TableSource(dataTable, data_table_keys, data_table_color),
                    ELEMENTS.TableLook(data_table_legend, row_height=row_size),
                    pos, tab_size, keyboardState, ScopeActions.open_coin_wallet)

            #debug
            #wallet_win.addstr(31, 10, f"cursor: {str(active_scope.cursor)}")
            #wallet_win.addstr(32, 10, f"altro: {str(active_scope.cursor)}")
            #wallet_win.addstr(33, 10, f"fine keybot: {str(active_scope.cursor)}")
            #wallet_win.addstr(34, 10, f"n. sub scopes: {str(len(main_scope.sub_scopes))}")

        except Exception as e:
            wallet_win.addstr(0, 0, "still loading wallet data")
            CONF.logging(CONF.debug_logger, "DEBUG", f'SCREENS screen_wallet: wallet tab creation failed: {e}')
            UTILS.logging_traceback("SCREENS screen_wallet")

    except Exception as e:
        CONF.logging(CONF.debug_logger, "DEBUG", f'SCREENS screen_wallet: wallet failed: {e}')
        UTILS.logging_traceback("SCREENS screen_wallet")

        #    {'success': True, 'chia_wallet_balance': {'confirmed_wallet_balance': 130, 'fingerprint': 291595168, 'max_send_amount': 130, 'pending_change': 0, 'pending_coin_removal_count': 0,
        #                                         'spendable_balance': 130, 'unconfirmed_chia_wallet_balance': 130, 'unspent_coin_count': 3, 'wallet_id': 1, 'wallet_type': 0}


def ft_standar_number_format(num, sig_digits, max_size):
    """Function to format a number. It gives None for the color info"""
    if isinstance(num, float):
        num = DEX.format_and_round_number(num, sig_digits, max_size)
        return str(num), None
    return str(num), None


def ft_percentage_move(move, color_up, color_down):
    """Function to format price variation"""
    if isinstance(move, float) or isinstance(move, int):
        move_str = DEX.format_and_round_number(move * 100, 3, 4)
        if move < 0:
            return f"{str(move_str)}%", color_down
        return f"{str(move_str)}%", color_up
    return f"{str(move)}%", color_down


def ft_price_trend(prices):
    """Take a list of two price and calculate the diff %"""
    if len(prices) > 1:
        move = (prices[1] - prices[0]) / prices[0]
        return move, None
    return "--", None


def format_tab(data_table, column_format_function):
    """To format some data in a column. The list column_format_function is a list
    compose of a list of tuples: [(function1, [args], {kwargs}), (function2, ...)]
    The data_table is organized in column
    It return the data change and also a table with the colors for each cell"""
    data_table_color = []
    data_table_new = []
    cc = 0
    for col, funcs in zip(data_table, column_format_function):
        col_color = [None] * len(col)
        col_new = [None] * len(col)
        for func, args, kwargs in funcs:
            for i, data in enumerate(col):
                data_new, color = func(data, *args, **kwargs)
                col_color[i] = color
                col_new[i] = data_new
            col = col_new
        data_table_color.append(col_color)
        data_table_new.append(col_new)
        cc += 1

    return data_table_new, data_table_color


def create_tab(scr, screenState: ScreenState, parent_scope: Scope, name: str,
               dataTable, data_table_keys: List[str], data_table_color,
               transpose: bool, position: UIgraph.Point, size: UIgraph.Point,
               keyboardState, tabName, sub_scope_activation, active=False, multipleSelection=False,
               data_table_legend=None):
    """Create a beautiful and shining tab
    dataTable: 2dim data list
    data_table_keys: key used when something is selected
    active: if we can select elements"""

    win_width = screenState.screen_size.x
    win_height = screenState.screen_size.y

    name = f"{parent_scope.id}_{name}"

    if name not in screenState.scopes:
        scope = Scope(name, parent_scope.screen, screenState)
        scope.parent_scope = parent_scope
        scope.main_scope = parent_scope
        scope.exec = ScopeActions.activate_scope
        scope.base_point = position
        parent_scope.sub_scopes[name] = scope

#        # create a child to create another window
#        # probably it should be something that we define outside
#        # this function because it change every time
        child_name = name + "temp_child"
        child_scope = Scope(child_name, None, screenState)

        child_scope.exec = open_coin_wallet
        child_scope.parent_scope = scope

        scope.sub_scopes[child_name] = child_scope

    scope = screenState.scopes[name]
    tab_scope_is_active = False
    scope_exec_args = [screenState]
    if scope is screenState.activeScope:
        scope.update_no_sub(len(dataTable[0]))
        screenState.scope_exec_args = scope_exec_args
        tab_scope_is_active = True

    ### end scope stuff ####

    ### tab geometry
    pos_x = position.x
    pos_y = position.y
    x_tabSize = size.x
    y_tabSize = size.y

    height_low_bar = 1
    height_legend = 3
    if data_table_legend is None:
        height_legend = 0

    # make data as stirng
    data_table_table_str = []
    for col in dataTable:
        col_str = []
        for u in col:
            if isinstance(u, float):
                #if u > 1:
                u = DEX.format_and_round_number(u, 5, 10)
                col_str.append(str(u))
            else:
                col_str.append(str(u))
        data_table_table_str.append(col_str)

    dataTable = data_table_table_str

    # curse customs colors
    P_soft = screenState.colorPairs["tab_soft"]
    P_dark = screenState.colorPairs["tab_dark"]
    P_soft_bg = screenState.colorPairs["tab_soft_bg"]
    P_select = screenState.colorPairs["tab_select"]
    P_selected = screenState.colorPairs["tab_selected"]
    P_win_selected = screenState.colorPairs["win_selected"]
    if tab_scope_is_active:
        P_win_selected = screenState.colorPairs["body"]
    P_win_background = screenState.colorPairs["tab_soft"]

    # background for custom colors
    C_default_background = screenState.colors["background"]
    C_soft_background = screenState.colors["tab_soft"]
    C_dark_background = screenState.colors["tab_dark"]

    table_bk_colors = [C_soft_background, C_dark_background]  # these is not a pair
    table_color_pairs = [P_soft, P_dark]


    if data_table_color is None:
        row = len(dataTable)
        col = len(dataTable[0])
        data_table_color = [[None] * col] * row

    # debug
    # scr.addstr(3, 3, f"dim {len(dataTable)} and {len(dataTable[0])}")
    # scr.addstr(4, 3, f"dim {len(data_table_color)} and {len(data_table_color[0])}")
    # scr.addstr(5, 3, f"dim {str(data_table_color)}")

    # TODO eliminate one of the two transpositions

    if transpose:
        transposed_table = [[row[i] for row in dataTable] for i in range(len(dataTable[0]))]

        dataTable = transposed_table

        transposed_table = [[row[i] for row in data_table_color] for i in range(len(data_table_color[0]))]

        data_table_color = transposed_table

    ### tab creation
    # add the scroll logic above

    ## logic for multiple lines
    ## TODO -> move to scopes
    ## add logic to reset or check if the elements changes in any wat
    ## to avoid that the selection change... or find anther way to select it that
    ## is not the index. Maybe a dic with a unique key could be better
    # select pair
    if tabName not in screenState.screen_data:
        screenState.screen_data[tabName] = {}
        if multipleSelection:
            screenState.screen_data[tabName]["idx_selected"] = []
    if "idx_first_element" not in screenState.screen_data:
        screenState.screen_data[tabName]["idx_first_element"] = 0

    select = screenState.selection
    idx_first_element = screenState.screen_data[tabName]["idx_first_element"]

    # here to be clarified if we transpose or not, or how to manage the transposition
    # ideally a togle to transpose and then make the code without any transposition
    # afterward
    col_len = len(dataTable[0])
    rows_number = y_tabSize - height_low_bar - height_legend

    #select = select % col_len
    select = scope.cursor % col_len
    idx_last_element = idx_first_element + rows_number
    if select >= (idx_last_element):
        idx_last_element = select + 1
        idx_first_element = idx_last_element - rows_number
    elif idx_first_element > select:
        idx_first_element = select % col_len
        idx_last_element = (idx_first_element + rows_number) % col_len

    count = 0
    idx_dataTable = range(col_len)

    screenState.screen_data[tabName]["idx_first_element"] = idx_first_element

    # max dim for the table
    max_table_width = win_width - position.x - 3  # maybe add a global for borders
    x_tabSize = max_table_width

    table = scr.subwin(y_tabSize, x_tabSize, pos_y, pos_x)
    table.bkgd(' ', curses.color_pair(P_win_background))

    # selection
    if scope.selected():
        scr.addstr(pos_y + y_tabSize - 1, pos_x, u'\u2580' * x_tabSize,
                   curses.color_pair(P_win_selected))
        scr.addstr(pos_y + y_tabSize - 1, pos_x + x_tabSize, u'\u2598',
                   curses.color_pair(P_win_selected))
        for i in range(y_tabSize):
            scr.addstr(pos_y + i - 1, pos_x + x_tabSize, u'\u258c',
                       curses.color_pair(P_win_selected))

    # max dim for columns
    max_dims = []
    total_dims = 0
    column_separator = 2
    for idx in range(len(dataTable)):
        max_dim = 0
        for i in dataTable[idx]:
            if len(str(i)) > max_dim:
                max_dim = len(i)
        if data_table_legend is not None:
            for i in data_table_legend[idx]:
                if len(i) > max_dim:
                    max_dim = len(i)
        max_dim += column_separator
        total_dims += max_dim
        max_dims.append(max_dim)

    if total_dims > max_table_width:
        scope_x = scope.cursor_x
        scope.cursor_x = 0
        scr.addstr(25,10, f"the x scope is {scope_x}")
        idx_fix_item = 2
        # remove column based on the cursor value
        while scope_x > 0 and total_dims > max_table_width:
            dim = max_dims.pop(idx_fix_item)
            dataTable.pop(idx_fix_item)
            data_table_color.pop(idx_fix_item)
            if data_table_legend is not None:
                data_table_legend.pop(idx_fix_item)
            total_dims -= dim
            scope_x -= 1
            scope.cursor_x += 1
        # remove last column until there is enough space
        while total_dims > max_table_width:
            dim = max_dims.pop(-1)
            dataTable.pop(-1)
            data_table_color.pop(-1)
            if data_table_legend is not None:
                data_table_legend.pop(-1)
            total_dims -= dim

    x_remainder = 0

    ###### second transposition... ######
    transposed_table = [[row[i] for row in dataTable] for i in range(len(dataTable[0]))]
    dataTable = transposed_table
    transposed_table = [[row[i] for row in data_table_color] for i in range(len(data_table_color[0]))]
    data_table_color = transposed_table
    # example of the shape of the data, per line
    # [['DBX', '61.0000', '0.0041477', '-0.601%', '0.10754', '-0.601%', '0.25301', '6.55972'],
    # ['MBX', '218853', '8.2087e-07', '-0.226%', '0.000021282', '-0.226%', '0.17965', '4.65769'],

    n_columns = len(dataTable[0])
    if multipleSelection:
        n_columns += 1  # add the selection column

    x_remainder = (x_tabSize - total_dims) // n_columns

    x_colDim = []
    for i in max_dims:
        x_colDim.append(i + x_remainder)
        # x_colDim.append(i)

    x_colStart = [0]
    if multipleSelection:
        #x_colStart[0] += 4 # add the selection column
        x_colStart[0] += 7  # add the selection column
    else:
        x_colStart[0] += 1  # add the selection column
    for i in range(len(max_dims) - 1):
        x_colStart.append(x_colStart[-1] + max_dims[i] + x_remainder)

    row = 0
    ### legend loop ###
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
        for idx, leg_item in enumerate(data_table_legend):
            table.addstr(row, x_colStart[idx], str(leg_item))
        table_color_pairs.reverse()  # to begin always with the soft color
        table_bk_colors.reverse()  # to begin always with the soft color

        # disable bold
        table.attroff(curses.A_BOLD)

    ### data loop ###
    row = height_legend
    for data_row, data_idx in zip(
            dataTable[idx_first_element:idx_last_element],
            idx_dataTable[idx_first_element:idx_last_element]):

        C_custom_bk = table_bk_colors[row % 2]
        P_current_attron = curses.color_pair(table_color_pairs[row % 2])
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
            if data_idx in screenState.screen_data[tabName]['idx_selected']:
                P_current_attron = curses.color_pair(P_selected)
                C_custom_bk = screenState.colors["chia_green"]
                table.attron(P_current_attron)
                table.addstr(data_idx, 0, ' ' * (x_tabSize))
                table.addstr(row, 1, u' \u25A0')
            else:
                table.addstr(row, 1, u' \u25A1')

        for i_col, col in enumerate(data_row):
            text_color = data_table_color[data_idx][i_col]
            if text_color is not None and (data_idx != select or not tab_scope_is_active):
                text_c_pair = UIgraph.addCustomColorTuple(
                    (text_color, C_custom_bk),
                    screenState.cursesColors)
                table.attron(curses.color_pair(text_c_pair))

            table.addstr(row, x_colStart[i_col], str(col))
            table.attron(P_current_attron)

        row += 1
        count += 1

    ### end of the window
    while row <= (y_tabSize - height_low_bar):
        table.attron(curses.color_pair(P_soft_bg) | curses.A_BOLD)
        try:
            table.addstr(row, 0, u'\u2571' * (x_tabSize))
        except:
            # last line curses bug
            pass
        row += 1
    table.attroff(curses.A_BOLD)


def screen_tabs(stdscr, keyboardState, screenState: ScreenState, fullNodeState: FullNodeState, figlet=False):

    width = screenState.screen_size.x
    height = screenState.screen_size.y

    debug_win = createFullSubWin(stdscr, screenState, height, width)
    debug_win.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))

    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()

    legend = ["bab", "okment", "t-1"]

    color_up = screenState.colors['azure_up']
    color_down = screenState.colors['white_down']
    format_funcs = [
        [(ft_standar_number_format, [], {'sig_digits': 5, 'max_size': 10})],
        [(ft_percentage_move, [color_up, color_down], {})],
        [(ft_standar_number_format, [], {'sig_digits': 5, 'max_size': 10})]
    ]
    theListTranspose = [[row[i] for row in theList]
                        for i in range(len(theList[0]))]
    theListTranspose, theListTransposeColor = format_tab(theListTranspose, format_funcs)

    theListColor = [[row[i] for row in theListTransposeColor]
                    for i in range(len(theListTransposeColor[0]))]

    active = False
    create_tab(debug_win, screenState, main_scope,
               "tab_a", theList, None, theListColor, True,
               UIgraph.Point(10,5), UIgraph.Point(150,10),
               keyboardState, "test_tabs", active, False, legend)

    create_tab(debug_win, screenState, main_scope,
               "tab_b", theList2, None, None, True,
               UIgraph.Point(15,19), UIgraph.Point(100,8),
               keyboardState, "test_tabs_small", active, False, legend)

    create_tab(debug_win, screenState, main_scope,
               "tab_c", theList2, None, None, True,
               UIgraph.Point(20,30), UIgraph.Point(50,8),
               keyboardState, "test_tabs_small", active, False, legend)


MENU_NUMBER_WAIT = 0.2  # s: on a menu of more than 10 items, the wait for the second digit of a number


def menu_number_jump(scope: Scope, keyboardState: KeyboardState, now: float = None):
    """Digits typed on a menu move its cursor to the item with that number. With 10 items or
    fewer a digit moves at once; with more, a digit that can start a number of two digits waits
    MENU_NUMBER_WAIT for the second one (12), then moves to its own item (1). Called every frame,
    so the wait ends also without keys"""
    n_items = len(scope.sub_scopes)
    if not n_items:
        return
    now = time.time() if now is None else now
    pending = scope.data.get('menu_number')  # (first digit, when it was typed)
    for key in keyboardState.keys:
        if not ('0' <= key <= '9'):
            continue
        digit = int(key)
        if pending is not None:
            number = pending[0] * 10 + digit
            pending = None
            if number < n_items:
                scope.cursor = number
                continue
        if n_items > 10 and 0 < digit and digit * 10 < n_items:
            pending = (digit, now)  # it can be the first digit of a number of two
        elif digit < n_items:
            scope.cursor = digit
    if pending is not None and now - pending[1] >= MENU_NUMBER_WAIT:
        scope.cursor = pending[0]
        pending = None
    scope.data['menu_number'] = pending


def factory_menu(menu_items, stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """TODO: move scope creation here? -> menu_items: is a list of tuple (name: str, called_function: callable,
    scope_action callable(scope), keyboard_exec callable)"""
    # use dexy logic for infine loop
    width = screenState.screen_size.x
    height = screenState.screen_size.y

    factory_win = createFullSubWin(stdscr, screenState, height, width)
    factory_win.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))

    #test_win = createFullSubWin(stdscr, screenState, height // 2, width // 2)
    test_win = createFullSubWin(stdscr, screenState, height, width)
    test_win.bkgd(' ', curses.color_pair(screenState.colorPairs["header"]))


    activeScope: Scope = screenState.activeScope
    screenState.scope_exec_args = [screenState]

    # a number typed on the menu moves the cursor to its item, as numbered on the menu
    menu_number_jump(activeScope, keyboardState)
    screenState.footer_text += "| go to item=0-9 "

    # TODO it always active?
    if activeScope is screenState.activeScope:
        activeScope.update(visibility_filter=False)
    screenState.selection = activeScope.cursor

    # where we are: the name of this menu with its number in the parent menu, as the item is
    # written there ("2 - lists"), in a mid gray; none on the main menu
    title = ''
    if activeScope.name not in ('main_menu', 'intro'):
        siblings = list(activeScope.parent_scope.sub_scopes) if activeScope.parent_scope is not None else []
        title = (f"{siblings.index(activeScope.name)} - {activeScope.name}" if activeScope.name in siblings
                 else activeScope.name)
    P_title = screenState.colorPairs['menu_title']

    # new menu
    # with a flag, a preview item has a ! after it, a dev item ## (ui-rules 23; ASCII: the menu is
    # measured with a figlet font)
    marks = {'ready': "", 'preview': " !", 'dev': " ##"}
    labels = [name + (marks[screen_level(item.screen)] if CONF.SHOW_LEVEL != 'ready' else "")
              for name, item in activeScope.sub_scopes.items()]
    menu_select_def(test_win, activeScope, labels,
                    screenState.colorPairs['body'], screenState.colorPairs["body_sel"],
                    align_h=1, align_v=1, prefix=True, title=title, P_title=P_title)


def screen_sb_watch_later(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):

    # delete screenState size dimension? and get them from stdscr? why two places?
    width = screenState.screen_size.x
    height = screenState.screen_size.y

    sb_win = createFullSubWin(stdscr, screenState, height, width)
    sb_win.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))

    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]

    P_text = screenState.colorPairs['tab_soft']
    P_watch = screenState.colorPairs['error']
    pos = UIgraph.Point(12,2)
    ELEMENTS.create_text(sb_win, pos, "WATCH LATER", P_watch, bold=True)

    ### test to load asyncronusly with a thread launched locally
    if 'watch_later_cache' not in main_scope.data:
        main_scope.data['watch_later_cache'] = []

    def load_watch_later(thread_db_lock, sleep=0):
        time.sleep(sleep)
        conn = sqlite3.connect(DB_SB, timeout=SQL_TIMEOUT)
        bundles = WDB.load_spend_bundles(conn, group_name='watch later') or []
        # a pending bundle can be confirmed or lost since the last check
        for bundle in bundles:
            if bundle.status == 'pending':
                result = WDB.refresh_bundle_status(conn, bundle.id)
                if result:
                    bundle.status, bundle.block_height = result
        with thread_db_lock:
            main_scope.data['watch_later_cache'] = bundles
        conn.close()

    if 'thread_db_lock' not in main_scope.data:
        main_scope.data['thread_db_lock'] = threading.Lock()
    thread_db_lock = main_scope.data['thread_db_lock']

    if 'thread_db' not in main_scope.data:
        main_scope.data['thread_db'] = _start_screen_thread(screenState, None, load_watch_later, thread_db_lock,
                                                            track=False)
    thread_db = main_scope.data['thread_db']

    if not thread_db.is_alive():
        sleep = 10  # seconds
        main_scope.data['thread_db'] = _start_screen_thread(screenState, None, load_watch_later, thread_db_lock, sleep)


    with thread_db_lock:
        watch_later_bundles = main_scope.data['watch_later_cache']

    legend = ["id", "sql-id", "bundle hash/tx_id", "saved at", "status", "height"]


    P_text = screenState.colorPairs['tab_soft']
    pos = UIgraph.Point(3,23)
    tab_size = UIgraph.Point(width - 2, height - pos.y - 6)


    def bundle_state_to_table(bundle_states: list[WDB.BundleState]):

        if len(bundle_states) == 0:
            return [], None

        sps = []
        sb_names = []

        for n, sp in enumerate(bundle_states):
            sp_t = []
            sp_t.append(n)
            sp_t.append(sp.id)
            sp_t.append(sp.spend_bundle_hash)
            sp_t.append(datetime.fromtimestamp(sp.timestamp))
            sp_t.append(sp.status)
            sp_t.append('' if sp.block_height is None else f"{sp.block_height:,}")
            sps.append(sp_t)
            sb_names.append(sp.spend_bundle_hash)

        return sps, sb_names


    watch_later_bundles, sb_names = bundle_state_to_table(watch_later_bundles)


    main_scope.update()
    tab_scope = ELEMENTS.create_tab(sb_win,
                                    screenState,
                                    main_scope,  # main_scope
                                    "sb_watch_later",
                                    watch_later_bundles,
                                    sb_names,
                                    None,
                                    False,
                                    pos,
                                    tab_size,
                                    keyboardState,
                                    ScopeActions.open_transaction,
                                    True,
                                    False,
                                    legend)




def screen_sb_archive(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):

    # delete screenState size dimension? and get them from stdscr? why two places?
    width = screenState.screen_size.x
    height = screenState.screen_size.y

    sb_win = createFullSubWin(stdscr, screenState, height, width)
    sb_win.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))

    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]

    archive_loader = fullNodeState.spend_bundle_archive_loader

    attrs = {
        "id": "id",
        "sql-id": "id",
        "bundle hash/tx_id": "spend_bundle_hash",
        "timestamp": "timestamp"
    }

    legend = []
    for key, attribute in attrs.items():
        legend.append(key)


    P_text = screenState.colorPairs['tab_soft']
    pos = UIgraph.Point(3,23)
    tab_size = UIgraph.Point(width - 2, height - pos.y - 6)

    def bundle_state_to_table(bundle_states: list[WDB.BundleState]):
        sps = []
        sp_names = []

        for n, sp in enumerate(bundle_states):
            sp_t = []
            sp_t.append(n)
            sp_t.append(sp.id)
            sp_t.append(sp.spend_bundle_hash)
            sp_t.append(datetime.fromtimestamp(sp.timestamp))
            sps.append(sp_t)
            sp_names.append(sp.spend_bundle_hash)

        return sps, sp_names



    main_scope.update()
    tab_scope = ELEMENTS.create_tab(sb_win,
                                    screenState,
                                    main_scope,  # main_scope
                                    "sb_archive",
                                    None,
                                    None,
                                    None,
                                    False,
                                    pos,
                                    tab_size,
                                    keyboardState,
                                    ScopeActions.open_transaction,
                                    True,
                                    False,
                                    legend,
                                    archive_loader,
                                    bundle_state_to_table)

    #archive_loader.update_offset(tab_scope.cursor)
    archive_loader.start_updater_thread()


# EXPLORING: spend bundles (internal/spend-bundles.md): every saved bundle, grouped by pattern
SB_VIEW_MAX_ROWS = 5_000  # bundles in the table: the newest that match; filter to find older ones
SB_PATTERNS_LEGEND = ['pattern', 'bundles', 'share', 'never confirmed', 'median fee', 'first seen', 'last seen']
# what the bundle is first (its id, what it does), then when and where, then its numbers
SB_BUNDLES_LEGEND = ['bundle hash/tx_id', 'pattern', 'spend paths', 'first seen', 'status', 'height', 'spends',
                     'fee', 'fee/cost', 'cost']
SB_ACTIONS_WIDTH = 24  # the solution actions of a spend, in the coins tables of a bundle ('add liquidity, swap x3')
SB_WATCH_LATER_LEGEND = ['name'] + SB_BUNDLES_LEGEND  # the name given when it was saved


# the lines of the bundle lists in the search section of the keys banner, before how to write a filter
# (as wide as its lines: the banner fits in 80 columns)
SB_SEARCH_HELP = [('xch1…', 'a whole address: its coins, CATs and NFTs'),
                  ('64 hex', 'bundle hash, coin id or puzzle hash, 0x or not')]
SB_SEARCH_NOTE = "an address or 64 hex is searched alone: no and, or, not"  # one line at 80 columns



SB_FILTER_FIELDS = [('pattern', 'pattern'), ('status', 'status'), ('solution_action', 'spend path'),
                    ('height', 'height'), ('hash', 'hash/tx_id')]
SB_TEXT_FILTERS = {'height', 'hash'}


def _sb_filter_values(field: str, loaded: dict) -> list:
    if field == 'status':
        return [(s, s) for s in WDB.SB_STATUSES]
    if field == 'solution_action':
        return [(o['solution_action_id'], o['solution_action']) for o in loaded['solution_actions']]
    if field == 'pattern':
        return [(p['pattern'], p['pattern']) for p in loaded['patterns']]
    return []


def _sb_filter_text(field: str, value: str, names: dict) -> str:
    label = next((l for f, l in SB_FILTER_FIELDS if f == field), field)
    display = names.get(value, value) if field == 'solution_action' else value
    return f"{label}: {display}"


class _SbSearchStopped(Exception):
    """A search replaced by another one: its thread stops, the next frame starts the new one"""


def sb_search_target(text: str):
    """What the search: text of a bundle list is when it is not words to find in the rows:
    ('address', its puzzle hash) for a whole address, ('hex', 32 bytes) for 64 hex characters, 0x or
    not (a bundle hash, a coin id or a puzzle hash); None for any other text"""
    text = text.strip()
    if re.fullmatch(r'(0[xX])?[0-9a-fA-F]{64}', text):
        return 'hex', bytes.fromhex(text[-64:])
    if text.lower().startswith(CONF.ADD_PREFIX + '1') and ' ' not in text:
        try:
            return 'address', bytes(decode_puzzle_hash(text.lower()))
        except Exception:
            return None
    return None


def _sb_node_conn():
    """The node DB, read only, for the search by coin and address; None when it can not be opened
    (then only the bundles that keep their coins are found)"""
    try:
        return sqlite3.connect(CONF.DB_BLOCKCHAIN_RO, uri=True, timeout=SQL_TIMEOUT)
    except sqlite3.Error:
        UTILS.logging_traceback("SB NODE DB")
        return None


def _sb_page_load(loaded: dict, watched: bool, filters: list, search: str, groups: list, progress) -> tuple:
    """(rows of WDB.bundle_page, how many) of a bundle list: watched only or all, matching the
    column filters (done by the database: the values of one field are alternatives, the fields
    must all match) and the search: prompt, the newest first. A whole address or 64 hex characters
    in the prompt are found by the indexes (WDB.bundles_of_search), any other text in the rows.
    progress(phase, done, total, found): 'coins' (the node DB lists them), 'bundles' (the coins
    looked up), 'rows' (the rows read by the text)"""
    values = {}
    for field, value in filters:
        values.setdefault(field, []).append(value)
    pattern_ids = None
    if 'pattern' in values:
        pattern_ids = [i for i, p in loaded['pattern_of'].items() if p in values['pattern']]
    target = sb_search_target(search)
    names = SCAN.solution_action_names()
    match, found = None, None
    if set(values) <= {'pattern'} and not groups and not watched:
        # how many: from the kept statistics, not a count of the bundles
        found = loaded['bundles'] if pattern_ids is None else sum(loaded['pattern_bundles'].get(i, 0) for i in pattern_ids)
    if groups and target is None:
        def match(row):
            return ELEMENTS.filter_match(groups, [row.get('name') or '', row['status'],
                                                  _sb_solution_actions_text(row, names),
                                                  loaded['pattern_of'].get(row['pattern_id'], '-'),
                                                  f"0x{row['hash']}"])
    conn = sqlite3.connect(DB_SB, timeout=SQL_TIMEOUT)
    try:
        ids = None
        if target is not None:
            kind, value = target
            progress('coins', 0, 0, 0)
            node_conn = _sb_node_conn()
            try:
                ids = WDB.bundles_of_search(conn, node_conn, bundle_hash=value if kind == 'hex' else None,
                                            coin_id=value if kind == 'hex' else None, puzzle_hash=value,
                                            progress=lambda done, total, n: progress('bundles', done, total, n))
            finally:
                if node_conn is not None:
                    node_conn.close()
        return WDB.bundle_page(conn, pattern_ids, values.get('solution_action'), watched=watched, match=match,
                               limit=SB_VIEW_MAX_ROWS, found=found, statuses=values.get('status'),
                               heights=values.get('height'), hashes=values.get('hash'), ids=ids,
                               progress=(lambda done, total, n: progress('rows', done, total, n)) if match else None)
    finally:
        conn.close()


def _sb_page(screenState: ScreenState, data: dict, signature: tuple, fn):
    """The page of the bundles for this signature (selection, filter), read in a thread when it
    changes (rule 6): data['sb_page'] = (signature, result), fn(progress) reads it. While it runs
    data['sb_progress'] = (phase, done, total, found) for the bar of the label; a new signature
    stops it at its next step. Returns the last page read, maybe of another signature while the
    new one is read"""
    data['sb_page_want'] = signature
    page = data.get('sb_page')
    if (page is None or page[0] != signature) and not data.get('sb_page_loading'):
        data['sb_page_loading'] = True

        def progress(phase, done, total, found):
            if data.get('sb_page_want') != signature:
                raise _SbSearchStopped()
            data['sb_progress'] = (phase, done, total, found)

        def run():
            data['sb_progress'] = None
            try:
                data['sb_page'] = (signature, fn(progress))
                data['sb_page_error'] = None
            except _SbSearchStopped:
                pass
            except Exception as e:
                UTILS.logging_traceback("SB PAGE")
                data['sb_page'], data['sb_page_error'] = (signature, ([], 0)), f"reading the bundles: error: {e}"
            finally:
                data['sb_page_loading'] = False
                data['sb_progress'] = None

        _start_screen_thread(screenState, "reading the bundles", run)
    return page


def _sb_solution_actions_text(row: dict, names: dict) -> str:
    return ', '.join(sorted(names.get(o, o) for o in row['solution_actions'])) or '-'


def _sb_time(t) -> str:
    return datetime.fromtimestamp(t).strftime('%Y-%m-%d %H:%M') if t else '-'


def _sb_fee(fee) -> str:
    return '-' if fee is None else UTILS.human_amount(int(fee))  # ui rule 18


def sb_group_rows(groups_of_bundles: list, groups: list, field: str) -> tuple:
    """The rows and keys of the patterns view (field 'pattern'), the ones the filter takes"""
    rows, keys = [], []
    for p in groups_of_bundles:
        if not ELEMENTS.filter_match(groups, p[field]):
            continue
        rows.append([p[field], f"{p['bundles']:,}", f"{p['share']:.1%}",
                     f"{p['never_confirmed']:,} ({p['never_confirmed'] / p['bundles']:.0%})",
                     _sb_fee(p['median_fee']), _sb_time(p['first_seen']), _sb_time(p['last_seen'])])
        keys.append(p[field])
    return rows, keys


def sb_bundle_rows(bundles: list, pattern_of: dict, names: dict, with_name: bool = False) -> tuple:
    """The rows and keys (the bundle hashes) of the bundle lists, from the rows of WDB.bundle_page;
    pattern_of: pattern id -> pattern, names: solution action id -> name; with_name: the name of
    the bundle in watch later first (SB_WATCH_LATER_LEGEND)"""
    rows, keys = [], []
    for b in bundles:
        rows.append(([b.get('name') or '-'] if with_name else []) + [f"0x{b['hash']}", pattern_of.get(b['pattern_id'], '-'),
                     _sb_solution_actions_text(b, names), _sb_time(b['first_seen']), b['status'],
                     f"{b['block_height']:,}" if b['block_height'] else '-',
                     '-' if b['spends'] is None else b['spends'], _sb_fee(b['fee']),
                     f"{b['fee'] / b['cost']:.2f}" if b['fee'] is not None and b['cost'] else '-',
                     f"{b['cost']:,}" if b['cost'] else '-'])
        keys.append(f"0x{b['hash']}")
    return rows, keys


def scopeAction_open_pattern_bundles(scope: Scope, screenState: ScreenState, pattern: str = None):
    """enter on a pattern: open the spend_bundles view filtered to that pattern"""
    if pattern is None:
        return scope
    # select_table: the table selected, not the prompt: enter goes into it
    return open_child_screen(scope, screenState, f"{scope.parent_scope.name}_pattern_{pattern}",
                             screen_spend_bundles_all, filters=[('pattern', pattern)], select_table=True)


def _draw_filter_panel(win, stdscr, screenState: ScreenState, keyboardState, main_scope: Scope,
                       pos: UIgraph.Point, main_win_size: UIgraph.Point, filters_button: Scope,
                       filters: list, fields: list, text_fields: set, values_for, menus: list,
                       extra_rows_below: int = 1) -> UIgraph.Point:
    """Draw the column-filter panel under the filters button (ui-rules rule 12).
    Wraps the action buttons onto a second row when the terminal is narrow (e.g. 80x24)
    and switches sub-buttons to 1-row compact mode when the table below would have < 7 rows.
    Returns pos under the panel."""
    C_panel = screenState.colors["dark_green"]
    P_panel = UIgraph.addCustomColorTuple((screenState.colors["chia_green"], C_panel), screenState.cursesColors)
    if not filters_button.selected():
        button_width = len('filters') + 2 * 2 + 3 + 1
        put_text(win, pos + UIgraph.Point(0, -1), ' ' * button_width, P_panel)
    P_panel_field = UIgraph.addCustomColorTuple((screenState.colors["chia_green"], screenState.colors["background"]),
                                                screenState.cursesColors)
    panel_width = main_win_size.x - 2
    panel_buttons = dict(C_background=C_panel, C_button=screenState.colors["chia_green"],
                         C_text=screenState.colors["white"], C_selection=screenState.colors["gray"])

    # Compute positions first so we know whether the panel wraps and whether compact mode is needed
    row_x = pos.x + 2
    max_x = pos.x + panel_width - 1
    field_labels = [label for _, label in fields]
    field_width = max(len(label) for label in field_labels)
    x = row_x + len('filter') + 2 + field_width + 7 + 2
    field_scope = ELEMENTS.create_button_menu(win, screenState, main_scope, 'filter',
                                              field_labels, UIgraph.Point(row_x, pos.y), True,
                                              value_width=field_width, C_background=C_panel)
    field = fields[field_scope.cursor % len(fields)][0]
    if field in text_fields:
        text_w = min(30, max(10, max_x - x - len("text: ") - 4))
        value_x = x
        x += len("text: ") + text_w + 4
    else:
        values = values_for(field)
        value_labels = [label for _, label in values] or ['-']
        content_w = min(max(len(label) for label in value_labels), 36)
        value_width = min(content_w, max(10, max_x - x - len('value') - 11))
        value_x = x
        x += len('value') + 2 + value_width + 7 + 2

    buttons_width = len('add') + 11 + len('remove last') + 11 + len('clear') + 7
    wrap = x + buttons_width > max_x
    normal_panel_rows = 6 if wrap else 3
    normal_table_rows = main_win_size.y - (pos.y + normal_panel_rows + extra_rows_below) - 2 - 4
    compact = normal_table_rows < 7
    if compact:
        panel_rows = 5 if wrap else 3
        P_panel_half = UIgraph.addCustomColorTuple((C_panel, screenState.colors["background"]), screenState.cursesColors)
        button_width = len('filters') + 2 * 2 + 3 + 1
        put_text(win, pos, ' ' * button_width, P_panel)
        put_text(win, pos + UIgraph.Point(button_width, 0), u'\u2584' * max(panel_width - button_width, 0), P_panel_half)
        for i in range(1, panel_rows - 1):
            put_text(win, pos + UIgraph.Point(0, i), ' ' * panel_width, P_panel)
        put_text(win, pos + UIgraph.Point(0, panel_rows - 1), u'\u2580' * panel_width, P_panel_half)
    else:
        panel_rows = normal_panel_rows
        for i in range(panel_rows):
            put_text(win, pos + UIgraph.Point(0, i), ' ' * panel_width, P_panel)

    ctrl_y = pos.y + 1 if compact else pos.y
    draw_field = lambda only_init, p=UIgraph.Point(row_x, ctrl_y): ELEMENTS.create_button_menu(
        win, screenState, main_scope, 'filter', field_labels, p, only_init,
        value_width=field_width, C_background=C_panel, compact=compact)
    draw_field(True)
    menus.append(draw_field)

    if field in text_fields:
        text_y = ctrl_y if compact else pos.y + 1
        text_scope = ELEMENTS.create_prompt(win, screenState, keyboardState, main_scope, 'filter_text',
                                            UIgraph.Point(value_x, text_y), "text: ", text_w, P_panel, True, False,
                                            custom_scope_function=ScopeActions.press_enter,
                                            P_text_field=P_panel_field)
        add_value = text_scope.data.get('prompt', '').strip().lower()
        add_pressed = text_scope.data.pop('pressed_enter', False)
    else:
        draw_value = lambda only_init, value_labels=value_labels, p=UIgraph.Point(value_x, ctrl_y), \
            value_width=value_width: ELEMENTS.create_button_menu(win, screenState, main_scope, 'value',
                                                                 value_labels, p, only_init,
                                                                 value_width=value_width,
                                                                 C_background=C_panel, compact=compact)
        value_scope = draw_value(True)
        menus.append(draw_value)
        add_value = values[value_scope.cursor % len(values)][0] if values else ''
        add_pressed = False

    btn_x = row_x if wrap else x
    btn_y = ctrl_y + (2 if compact else 3) if wrap else ctrl_y
    add_button = ELEMENTS.create_button(win, screenState, main_scope, 'add', UIgraph.Point(btn_x, btn_y),
                                        custom_scope_function=ScopeActions.press_enter, button_type='execution',
                                        compact=compact, **panel_buttons)
    if add_button.data.pop('pressed_enter', False) or add_pressed:
        if add_value and (field, add_value) not in filters:
            filters.append((field, add_value))
    btn_x += len('add') + 4 + 3 + 4
    for name, action in (('remove last', lambda: filters.pop() if filters else None), ('clear', filters.clear)):
        button = ELEMENTS.create_button(win, screenState, main_scope, name, UIgraph.Point(btn_x, btn_y),
                                        custom_scope_function=ScopeActions.press_enter, button_type='execution',
                                        compact=compact, **panel_buttons)
        if button.data.pop('pressed_enter', False):
            action()
        btn_x += len(name) + 4 + 3 + 4
    return pos + UIgraph.Point(0, panel_rows)


def _screen_spend_bundles_view(stdscr, keyboardState, screenState, title: str, mode: str):
    """Shared view for the spend bundles submenu (no tabs):
    - 'patterns': table of patterns; enter on a pattern opens the spend_bundles view filtered to it;
    - 'patterns' has a search: prompt (it filters the patterns);
    - 'watch_later': watched bundles, with their name, and a search: prompt;
    - 'all': all saved bundles with column filters and a search: prompt."""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update_2d()
    data = main_scope.data
    filters = data.setdefault('filters', [])
    if mode == 'watch_later':
        filters.clear()  # no column filters in watch later
    if mode == 'all' and filters and screenState.activeScope.mode != TYPES.ScopeMode.INSERT:
        if keyboardState.key == 'c':
            filters.clear()
        else:
            screenState.footer_text += "| clear filters=c "

    win, main_win_size, pos = screen_win(stdscr, screenState, title)
    P_text = screenState.colorPairs["body"]
    P_error = screenState.colorPairs["error"]
    width = main_win_size.x - 3

    # one copy of the groups for the three screens, kept in memory and read again in the
    # background (SCAN.SAVED_GROUPS): the last one is drawn at once
    if SCAN.saved_groups_due():
        _start_screen_thread(screenState, "reading the spend bundles", SCAN.load_saved_groups)
    loaded = SCAN.SAVED_GROUPS['groups']
    if loaded is None:
        if SCAN.SAVED_GROUPS['error']:
            ELEMENTS.create_text(win, pos, SCAN.SAVED_GROUPS['error'][:width], P_error)
        else:
            ELEMENTS.create_text(win, pos, SCAN.SAVED_GROUPS['progress'] or "reading the spend bundles...",
                                 P_text, bold=True)
        return
    patterns = loaded['patterns']

    # status on the title row (rule 1)
    if mode == 'watch_later':
        status = f"{loaded['watched']:,} watched"
    elif mode == 'patterns':
        status = f"{loaded['bundles']:,} bundles | {len(patterns):,} patterns | {loaded['watched']:,} watched"
    else:
        status = f"{loaded['bundles']:,} bundles | {loaded['watched']:,} watched"
    title_end = 1 + len(title) + 4 + 2
    if title_end + len(status) <= main_win_size.x - 2:
        put_text(win, UIgraph.Point(title_end, 2), status, P_text, True)
    else:
        put_text(win, pos, status[:width], P_text, True)
        pos += UIgraph.Point(0, 1)

    menus = []  # drawn last: an open list goes over the rest
    names = SCAN.solution_action_names()
    if mode == 'all':
        filters_button = ELEMENTS.create_button(win, screenState, main_scope, 'filters', pos,
                                                custom_scope_function=ScopeActions.press_enter, button_type='boolean')
        if filters_button.data.get('pressed_enter'):
            filters_button.data['pressed_enter'] = False
            data['show_filters'] = not data.get('show_filters')
        filters_button.bool = bool(data.get('show_filters'))
        filters_text = ' · '.join(_sb_filter_text(f, v, names) for f, v in filters)
        strip_x = pos.x + len('filters') + 4 + 3 + 3
        P_strip = UIgraph.addCustomColorTuple((screenState.colors["chia_green"], screenState.colors["dark_green"]),
                                              screenState.cursesColors)
        strip_max = max(main_win_size.x - strip_x - 2, 0)
        put_text(win, UIgraph.Point(strip_x, pos.y + 1), f" {filters_text or 'no filters'}"[:strip_max], P_strip, bold=True)
        pos += UIgraph.Point(0, 3)

        if data.get('show_filters'):
            pos = _draw_filter_panel(win, stdscr, screenState, keyboardState, main_scope, pos, main_win_size,
                                     filters_button, filters, SB_FILTER_FIELDS, SB_TEXT_FILTERS,
                                     lambda f: _sb_filter_values(f, loaded), menus, extra_rows_below=4)
        pos += UIgraph.Point(0, 1)
    else:
        pos += UIgraph.Point(0, 1)

    # over the table (rule 4), search: in every view: in patterns it only filters them, in the bundle
    # lists it also finds what the rows do not show (a coin, an address)
    prompt_length = min(60, max(20, main_win_size.x - 30))
    search_scope = ELEMENTS.create_prompt(win, screenState, keyboardState, main_scope, 'sb_search', pos,
                                          "search: ", prompt_length, P_text, True, False,
                                          custom_scope_function=scopeAction_search_to_table('sb_view'),
                                          search=True)
    search = search_scope.data.get('prompt', '')
    groups = ELEMENTS.parse_filter(search)
    if mode != 'patterns':  # what else the search finds, first in its section of the keys banner
        screenState.help_sections.setdefault('search', [])[:0] = SB_SEARCH_HELP
        screenState.help_notes.append(SB_SEARCH_NOTE)
    page = None
    watched = mode == 'watch_later'
    if mode == 'patterns':
        rows, keys = sb_group_rows(patterns, groups, 'pattern')
        legend = list(SB_PATTERNS_LEGEND)
        found = len(rows)
        shown = f"{found:,} found"
        widths = None
        max_widths = [max(24, main_win_size.x // 3)] + [None] * (len(legend) - 1)
    else:
        filters_snapshot = list(filters)
        page_signature = (mode, search, tuple(filters_snapshot), loaded['generation'])
        page = _sb_page(screenState, data, page_signature,
                        lambda progress: _sb_page_load(loaded, watched, filters_snapshot, search, groups, progress))
        page_rows, found = page[1] if page is not None else ([], 0)
        # the rows of a page (5,000) made once: again for another page, or other names
        made_of, made = data.get('sb_rows') or ((None, None, None), None)
        if made is None or made_of[0] is not page or made_of[1] is not loaded['pattern_of'] or made_of[2] != names:
            made = sb_bundle_rows(page_rows, loaded['pattern_of'], names, with_name=watched)
            data['sb_rows'] = ((page, loaded['pattern_of'], names), made)
        rows, keys = made
        progress = data.get('sb_progress')
        if page is None or page[0] != page_signature:
            # a slow search: its bar, as in the live log (a fast one is done before a frame shows it)
            if progress and progress[0] == 'coins':
                shown = "reading the coins..."
            elif progress and progress[2]:
                shown = _progress_bar(progress[1], progress[2], 12) + f"  {progress[3]:,} found"
            else:
                shown = "reading the bundles..."
        elif data.get('sb_page_error'):
            shown = data['sb_page_error']
        else:
            shown = f"{found:,} found" + (f", the newest {len(rows):,} shown" if found > len(rows) else '')
        legend = list(SB_WATCH_LATER_LEGEND if watched else SB_BUNDLES_LEGEND)
        widths = [None, 30, 28, 16, 9, None, None, None, None, None]
        if watched:
            widths = [24] + widths
        max_widths = None
    data['sb_view_rows'] = len(rows)
    # the labels on top of the table, as in the live log (rule 2): at the left what it shows when it
    # is not every bundle (the search, the column filters), at the right how many it found
    # (the column filters themselves are named next to the filters button: here only how many)
    search_text = search.strip()
    filters_count = f"{len(filters)} column filter{'s' if len(filters) != 1 else ''}" if filters else ''
    if search_text:
        label_title = f"search results: {search_text}" + (f" | {filters_count}" if filters_count else '')
    elif filters_count:
        label_title = f"filtered: {filters_count}"
    else:
        label_title = None
    P_state = screenState.colorPairs["error_white" if data.get('sb_page_error') else "title"]
    pos_labels = pos + UIgraph.Point(0, 2)  # right under the bottom row of the prompt (rule 7)
    pos += UIgraph.Point(0, 3)

    tab_name = 'sb_view'
    full_name = f"{main_scope.id}_{tab_name}"
    signature = (mode, search, tuple(filters), loaded['generation'], id(page))
    if full_name in screenState.scopes:
        tab_scope = screenState.scopes[full_name]
        if tab_scope.data.get('sb_signature') != signature:
            tab_scope.data['sb_signature'] = signature
            tab_scope.data['column_sizes'] = tab_scope.data['cached_data_table'] = None
            tab_scope.cursor = 0
        if screenState.activeScope is tab_scope:
            screenState.footer_text += ("| its bundles=enter " if mode == 'patterns' else "| open bundle=enter ")
    if rows:
        on_enter = scopeAction_open_pattern_bundles if mode == 'patterns' else ScopeActions.open_transaction
        # the words the search found, highlighted in the cells (rule 19)
        table_scope = ELEMENTS.create_table(win, screenState, main_scope, tab_name,
                                            ELEMENTS.TableSource(rows, keys, None, fixed=mode != 'patterns'),
                                            ELEMENTS.TableLook(legend, widths, highlight=ELEMENTS.filter_words(groups),
                                                               max_widths=max_widths),
                                            pos, UIgraph.Point(main_win_size.x - 2, max(main_win_size.y - pos.y - 2, 5)),
                                            keyboardState, on_enter)
        if data.pop('select_table', False):  # opened from a pattern: once its rows are there
            main_scope.select_sub_scope(table_scope)
    elif mode == 'patterns' or (page is not None and page[0] == page_signature):
        put_text(win, pos + UIgraph.Point(1, 1),
                 "no watched bundle: w in a bundle view adds it" if watched and not search and not filters
                 else "nothing found",
                 P_text)
    table_labels(win, screenState, pos_labels, main_win_size.x - 2, shown, P_state, label_title)

    for draw in sorted(menus, key=lambda draw: draw(True) is screenState.activeScope):
        draw(False)


def screen_spend_bundles(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """Saved spend bundles grouped by pattern and solution action"""
    _screen_spend_bundles_view(stdscr, keyboardState, screenState, 'patterns', 'patterns')


def screen_spend_bundles_watch_later(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """Saved spend bundles marked for watch later"""
    _screen_spend_bundles_view(stdscr, keyboardState, screenState, 'spend bundles watch later', 'watch_later')


def screen_spend_bundles_all(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """All saved spend bundles, newest first, searchable by bundle hash/tx_id"""
    _screen_spend_bundles_view(stdscr, keyboardState, screenState, 'all spend bundles', 'all')


def spend_bundles_menu_items() -> list:
    return [
        ('patterns', screen_spend_bundles, ScopeActions.activate_scope, None),
        ('all spend bundles', screen_spend_bundles_all, ScopeActions.activate_scope, None),
        ('watch later', screen_spend_bundles_watch_later, ScopeActions.activate_scope, None),
    ]


def screen_spend_bundles_menu(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """The spend bundles submenu: patterns, all spend bundles, watch later"""
    submenu(stdscr, keyboardState, screenState, fullNodeState, spend_bundles_menu_items())


def watchlist_menu_items() -> list:
    return [
        ('addresses', screen_address_watchlist, ScopeActions.activate_scope, None),
        ('coins', screen_coin_watchlist, ScopeActions.activate_scope, None),
    ]


def screen_watchlist_menu(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """The watchlist submenu: the saved addresses, the saved coins"""
    submenu(stdscr, keyboardState, screenState, fullNodeState, watchlist_menu_items())


def heatmaps_menu_items() -> list:
    return [
        ('reorgs', screen_reorgs, ScopeActions.activate_scope, None),
        ('errors and warnings', screen_log_heatmap, ScopeActions.activate_scope, None),
    ]


def screen_heatmaps_menu(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """The heat maps submenu: the forks of the node (reorgs), the errors and the warnings of the
    chia log"""
    submenu(stdscr, keyboardState, screenState, fullNodeState, heatmaps_menu_items())


def full_node_menu_items() -> list:
    return [
        ('blocks', screen_blocks, ScopeActions.activate_scope, KEYBOARD.block_band_execution),
        ('mempool', screen_mempool, ScopeActions.activate_scope, None),
        ('spend bundles', screen_spend_bundles_menu, ScopeActions.activate_scope, None),  # internal/spend-bundles.md
        ('search', screen_full_node_search, ScopeActions.activate_scope, None),
        ('watchlist', screen_watchlist_menu, ScopeActions.activate_scope, None),
        ('blocks and vdf chains', screen_blocks_vdf, ScopeActions.activate_scope, KEYBOARD.block_band_execution),
        ('heat maps', screen_heatmaps_menu, ScopeActions.activate_scope, None),
        ('live log', screen_live_log, ScopeActions.activate_scope, None),
        ('node scout', screen_node_scout, ScopeActions.activate_scope, None),
    ]


def screen_full_node(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    submenu(stdscr, keyboardState, screenState, fullNodeState, full_node_menu_items())


class AddressLoaders():
    def __init__(self):
        self.lock = threading.Lock()
        self.puzzle_hash: bytes32 = None
        self.start_height: uint32 = uint32(0)
        self.end_height: uint32 = uint32(2**32 - 1)
        self.remove_spent_coins: bool = False
        self.remove_self_transactions: bool = False
        self.show_phantom_coin_outputs: bool = False
        self.address_loader: WDB.DataChunkLoader = None
        self.address_loader_outbound: WDB.DataChunkLoader = None
        self.puzzle_and_sol_rpc = None
        self.puzzle_disassembled = None
        self.unrolled_puzzles = []
        self.balance = -1
        self.unspent_coin_count = -1
        self.total_coin_count = -1
        self.unspent_hinted_coin_count = -1
        self.total_hinted_coin_count = -1
        self.layered_puzzle_type = 'No data'
        self.layered_puzzle_name = 'No data'
        self.layered_puzzle_fingerprint = None  # of the puzzle of a spent coin: opens the puzzle view
        # coins hinted to the address, by the puzzle hash they use (load_hinted_groups)
        self.hinted_groups = None  # list of WDB.FetchMaker.get_hinted_groups dicts, None while loading
        self.hinted_types = {}  # puzzle_hash -> WDB.HintedPuzzle (the facts read from the chain)
        self.hinted_classes = {}  # puzzle_hash -> (catalog generation, HintedPuzzle, WDB.classify_hinted_reveal)
        self.hinted_progress = None  # (classified, to classify) while the types are classified
        self.hinted_show_spent = False  # also the puzzle hashes with no unspent coin
        # a singleton or a CAT: the DETAILS and LINEAGE tabs (load_address_facts)
        self.facts = None  # dict, None while loading
        self.lineage = None  # the coins of the singleton (WDB.FetchMaker.get_singleton_lineage)


EMPTY_LIST_HASH = bytes(PyProgram.to([]).get_tree_hash())  # a DID without a recovery list curries it


def read_spend(coin_name: bytes, spent_index: int) -> tuple:
    """(puzzle, solution) of a spent coin, from the node"""
    out = RPC.call_rpc_node('get_puzzle_and_solution', coin_id=bytes(coin_name).hex(), height=spent_index)
    return PyProgram.fromhex(out['puzzle_reveal']), PyProgram.fromhex(out['solution'])


def read_outer_facts(conn, puzzle_hash: bytes) -> dict:
    """Whether the coins of a puzzle hash are a singleton or a CAT (PUZ.outer_facts): from the
    puzzle of a spent coin; none spent, from its newest coin's parent (a singleton's parent is the
    same singleton, or its launcher; a CAT's a CAT of the same asset). {'family': None} otherwise"""
    spent = conn.execute("SELECT coin_name, spent_index FROM coin_record WHERE puzzle_hash = ? AND spent_index > 0 "
                         "LIMIT 1", (puzzle_hash,)).fetchone()
    if spent is not None:
        puzzle, _ = read_spend(bytes(spent[0]), spent[1])
        return {'family': None, **PUZ.outer_facts(puzzle)}
    newest = conn.execute("SELECT coin_parent, amount FROM coin_record WHERE puzzle_hash = ? "
                          "ORDER BY confirmed_index DESC LIMIT 1", (puzzle_hash,)).fetchone()
    parent = None if newest is None else conn.execute(
        "SELECT coin_name, puzzle_hash, spent_index FROM coin_record WHERE coin_name = ?", (bytes(newest[0]),)).fetchone()
    if parent is None:  # no coin, or a reward coin
        return {'family': None}
    odd = int.from_bytes(bytes(newest[1]), 'big') % 2 == 1
    if bytes(parent[1]) == bytes(WDB.SINGLETON_LAUNCHER_PUZZLE_HASH):
        return {'family': 'SINGLETON', 'launcher_id': bytes(parent[0])} if odd else {'family': None}
    puzzle, _ = read_spend(bytes(parent[0]), parent[2])
    facts = {'family': None, **PUZ.outer_facts(puzzle)}
    if facts['family'] == 'SINGLETON' and not odd:  # a coin the singleton made, not the singleton
        return {'family': None}
    facts.pop('inner_puzzle_hash', None)  # the parent's owner, not this coin's
    return facts


def load_address_facts(address_loaders: AddressLoaders, launcher_id: bytes = None):
    """What the DETAILS and LINEAGE tabs of the address viewer show (address_loaders.facts and
    lineage): a singleton, its lineage and its state after its last spend (PUZ.singleton_state),
    who made its launcher; a CAT, its asset id, name and who holds it. launcher_id: the singleton
    is known (its NFT or DID id was searched). Run it in a thread, again on every new block: the
    lineage is read on from where it stopped, the state again only after a new spend"""
    with address_loaders.lock:
        puzzle_hash = bytes(address_loaders.puzzle_hash)
        facts = dict(address_loaders.facts or {})
        lineage = address_loaders.lineage
    if facts and facts['family'] is None:
        return  # not a singleton nor a CAT: nothing changes on a new block
    conn = WDB.get_connection(CONF.DB_BLOCKCHAIN_RO)
    try:
        if not facts:
            facts = ({'family': 'SINGLETON', 'launcher_id': bytes(launcher_id)} if launcher_id is not None
                     else read_outer_facts(conn, puzzle_hash))
        facts['names'] = watchlist_names()

        if facts['family'] == 'CAT':
            cat = CATNAME.cat_name(facts['asset_id']) or {}
            facts['cat_name'] = ' · '.join(t for t in (cat.get('ticker'), cat.get('name')) if t)
            if 'inner_puzzle_hash' not in facts:  # the hint of its newest coin: who holds it
                hint = conn.execute("SELECT h.hint FROM coin_record cr JOIN hints h ON h.coin_id = cr.coin_name "
                                    "WHERE cr.puzzle_hash = ? ORDER BY cr.confirmed_index DESC LIMIT 1",
                                    (puzzle_hash,)).fetchone()
                facts['held_by'] = bytes(hint[0]) if hint else None
            else:
                facts['held_by'] = facts['inner_puzzle_hash']

        elif facts['family'] == 'SINGLETON':
            lineage = WDB.FetchMaker.get_singleton_lineage(CONF.DB_BLOCKCHAIN_RO, facts['launcher_id'], known=lineage)
            if lineage is None:
                facts['error'] = "no launcher coin with this id in the node DB"
            else:
                if 'creator' not in facts:  # who paid for the launcher: the puzzle hash of its parent
                    row = conn.execute("SELECT puzzle_hash FROM coin_record WHERE coin_name = ?",
                                       (lineage[0]['coin_parent'],)).fetchone()
                    facts['creator'] = bytes(row[0]) if row else None
                spent = [c for c in lineage[1:] if c['spent_index'] > 0]
                if spent and facts.get('state_of') != spent[-1]['coin_name']:
                    puzzle, solution = read_spend(spent[-1]['coin_name'], spent[-1]['spent_index'])
                    facts['state'] = PUZ.singleton_state(puzzle, solution)
                    facts['state_of'] = spent[-1]['coin_name']
                    facts['state_height'] = spent[-1]['spent_index']
    except Exception as e:
        facts.setdefault('family', None)
        facts['error'] = f"reading the details failed: {e}"
        UTILS.logging_traceback("ADDRESS FACTS")
    finally:
        conn.close()
    with address_loaders.lock:
        address_loaders.facts = facts
        address_loaders.lineage = lineage


def start_facts_load(screenState: ScreenState, address_loaders: AddressLoaders, launcher_id: bytes = None):
    _start_screen_thread(screenState, "address details", load_address_facts, address_loaders, launcher_id)


HINTS_SQL = ("SELECT DISTINCT h.hint FROM coin_record cr JOIN hints h ON h.coin_id = cr.coin_name "
             "WHERE cr.puzzle_hash = ? AND h.hint != cr.puzzle_hash")
# the coins of the new blocks: by height, then their hints (left to itself sqlite scans the whole
# hints table, or every coin of an address with many coins)
HINTS_SINCE_SQL = ("SELECT DISTINCT h.hint FROM coin_record cr INDEXED BY coin_confirmed_index "
                   "CROSS JOIN hints h ON h.coin_id = cr.coin_name "
                   "WHERE cr.confirmed_index > ? AND cr.puzzle_hash = ? AND h.hint != cr.puzzle_hash")


HINTS_SAVE_FROM = 1  # s: the hints of an address that took longer to read are saved in the cache DB
HINTS_SINCE_BLOCKS = 5_000  # more new blocks than these (3 s): all the coins of the address again
HINTS_REORG_BLOCKS = 100  # blocks read again under the last height: a reorg can have changed them


def load_hint_addresses(screenState: ScreenState, main_scope: Scope, puzzle_hash: bytes):
    """The addresses the coins of a puzzle hash are hinted to (a CAT, an NFT): one, or more when a
    wallet hinted something wrong. First one coin hinted (the flag of the title), then all of them
    (up to a minute for millions of coins: then saved in the cache DB, WDB.save_hint_hashes); after that,
    at a new block or with the saved ones, only the new coins. One read at a time: a block that comes
    meanwhile is read after it. Into main_scope.data['hints']: {'addresses': [...], 'hashes', 'done':
    bool, 'height'}"""
    data = main_scope.data
    with screenState.lock:
        if data.get('hints_loading'):
            data['hints_again'] = True
            return
        data['hints_loading'] = True
    while True:
        try:
            read_hint_addresses(screenState, data, bytes(puzzle_hash))
        except Exception as e:
            logging(debug_logger, "DEBUG", f"hint addresses: {e}")
        with screenState.lock:
            if not data.pop('hints_again', False):
                data['hints_loading'] = False
                return


def read_hint_addresses(screenState: ScreenState, data: dict, ph: bytes):
    """One read of load_hint_addresses"""
    def put(found, done, height=None):
        with screenState.lock:
            data['hints'] = {'addresses': [encode_puzzle_hash(bytes32(h), CONF.ADD_PREFIX) for h in found],
                             'hashes': found, 'done': done, 'height': height}

    def hashes(rows):
        return [bytes(r[0]) for r in rows if UTILS.is_bytes32(r[0])]

    with screenState.lock:
        known = data.get('hints') or {}
    conn = WDB.get_connection(CONF.DB_BLOCKCHAIN_RO)
    cache_conn = WDB.get_connection(CONF.DB_CACHED_BLOCKCHAIN)
    try:
        saved = WDB.load_hint_hashes(cache_conn, ph)
        found, height = (known['hashes'], known['height']) if known.get('done') else saved or (None, None)
        peak = conn.execute("SELECT MAX(confirmed_index) FROM coin_record").fetchone()[0] or 0
        if found is not None:
            put(found, True, height)
            above = height - HINTS_REORG_BLOCKS
            followed = WDB.followed_height(cache_conn, ph)
            if followed is not None and followed >= height:
                new, peak = WDB.new_coin_hints(conn, cache_conn, ph, above), followed
            elif peak - height <= HINTS_SINCE_BLOCKS:
                new = hashes(conn.execute(HINTS_SINCE_SQL, (above, ph)).fetchall())
            else:
                new = None  # too many blocks: all of them again, the ones known shown meanwhile
            if new is not None:
                found = found + [h for h in new if UTILS.is_bytes32(h) and h not in found]
                put(found, True, peak)
                if saved is not None:
                    WDB.save_hint_hashes(cache_conn, ph, found, peak)
                return
        started = time.time()
        first = None
        if found is None:
            first = conn.execute(HINTS_SQL + " LIMIT 1", (ph,)).fetchall()
            if first:
                put(hashes(first), False)
        # none: every coin was read, there is nothing more to look for
        found = hashes(conn.execute(HINTS_SQL, (ph,)).fetchall()) if first != [] else []
        put(found, True, peak)
        if time.time() - started > HINTS_SAVE_FROM:
            WDB.save_hint_hashes(cache_conn, ph, found, peak)
    finally:
        cache_conn.close()
        conn.close()


def start_hint_addresses_load(screenState: ScreenState, main_scope: Scope, puzzle_hash: bytes):
    _start_screen_thread(screenState, "hint addresses", load_hint_addresses, screenState, main_scope, puzzle_hash)


def open_singleton(scope: Scope, screenState: ScreenState, launcher_id: bytes):
    """The address viewer of the current coin of a singleton (its NFT or DID id searched, a link),
    on its DETAILS tab. None when the node DB has no singleton with this launcher id"""
    lineage = WDB.FetchMaker.get_singleton_lineage(CONF.DB_BLOCKCHAIN_RO, launcher_id, hints=False)
    if not lineage or len(lineage) < 2:  # no launcher, or not spent: no singleton yet
        return None
    new_scope = scopeAction_address_loader(scope, screenState, f"0x{lineage[-1]['puzzle_hash'].hex()}", follow=False)
    new_scope.data['launcher_id'] = bytes(launcher_id)
    new_scope.data['open_tab'] = 'DETAILS'
    return new_scope


### WHERE should i go?
def load_the_loaders(address_loaders: AddressLoaders):
    # TODO: make a class from the address_loaders
    logging(debug_logger, "DEBUG", "LOAD the loader init")
    table_name = 'coin_record'
    chunk_size = 1000  # 120  # height * 2  # to be sure to have at least 2 full screen of data
    offset = 0
    sorting_column = 'confirmed_index'
    filters = None  # {'in_main_chain': 1}

    with address_loaders.lock:
        search_value = address_loaders.puzzle_hash
        start_height = address_loaders.start_height
        start_height = address_loaders.start_height
        end_height = address_loaders.end_height
        remove_spent_coins = address_loaders.remove_spent_coins
        remove_self_transactions = address_loaders.remove_self_transactions

    # basic address stats
    balance, unspent_coin_count, total_coin_count, unspent_hinted_coin_count, total_hinted_coin_count = WDB.FetchMaker.get_total_amount_and_type_count_from_puzzle_hash(DB_BLOCKCHAIN_RO, search_value)
    with address_loaders.lock:
        address_loaders.balance = balance
        address_loaders.unspent_coin_count = unspent_coin_count
        address_loaders.total_coin_count = total_coin_count
        address_loaders.unspent_hinted_coin_count = unspent_hinted_coin_count
        address_loaders.total_hinted_coin_count = total_hinted_coin_count

    logging(debug_logger, "DEBUG", "LOAD the loader param")

    # Inbound
    fetcher = WDB.FetchMaker.puzzle_hash_fetcher(search_value, sorting_column, start_height, end_height, remove_spent_coins, remove_self_transactions)
    fetcher_first_last = WDB.FetchMaker.puzzle_hash_first_last_count_fetcher(search_value, sorting_column, start_height, end_height, remove_spent_coins, remove_self_transactions)

    add_loader = WDB.DataChunkLoader(
        DB_BLOCKCHAIN_RO, table_name, chunk_size, fetcher, fetcher_first_last, offset,
        filters=filters, sorting_column=sorting_column, data_struct=TYPES.CoinRecordRoto.to_list_inbound)
    with address_loaders.lock:
        address_loaders.address_loader = add_loader

    logging(debug_logger, "DEBUG", "LOAD the loader INbound")

    # Outbound
    fetcher = WDB.FetchMaker.puzzle_hash_outbound_fetcher(search_value, sorting_column, start_height, end_height, remove_spent_coins)
    fetcher_first_last = WDB.FetchMaker.puzzle_hash_outbound_first_last_count_fetcher(search_value, sorting_column, start_height, end_height, remove_spent_coins)

    try:
        add_loader_out: WDB.DataChunkLoader = WDB.DataChunkLoader(
            DB_BLOCKCHAIN_RO, table_name, chunk_size, fetcher, fetcher_first_last, offset,
            filters=filters, sorting_column=sorting_column, data_struct=TYPES.CoinRecordRoto.to_list_outbound)
        with address_loaders.lock:
            address_loaders.address_loader_outbound = add_loader_out
    except Exception as e:
        logging(debug_logger, "DEBUG", f"LOAD OUT exc {e}")
        logging(debug_logger, "DEBUG", f"LOAD edarbello")
        text = traceback.format_exc()
        text = text.replace("\n", "")
        logging(debug_logger, "DEBUG", f"LOAD irogram exc {text}")
        import time
        time.sleep(2)

    logging(debug_logger, "DEBUG", "LOAD the loader OUT obu")

    # Uncurry puzzle
    if add_loader_out.total_row_count > 0:
        try:
            parent = None
            puzzle = None
            amount = None
            coin_id = None
            spent_height = None
            logging(debug_logger, "DEBUG", f"LOAD pre coin: {search_value}")
            fetcher = WDB.FetchMaker.puzzle_hash_fetcher(search_value, 'spent_index', 0, uint32((2**32) - 1), True, order='DESC')

            ### TODO: when importing from the db, i convert to xch and there is the possibility to lose some precision, remove this
            conn = sqlite3.connect(DB_BLOCKCHAIN_RO, uri=True)
            with conn:
                spent_coin: TYPES.CoinRecordRoto = fetcher(conn, 0, 2)[1]
                logging(debug_logger, "DEBUG", f"LOAD i fetcher a check THIS: {spent_coin}")
                #spent_height = int(spent_coin[1])
                spent_height = spent_coin.spent_block_index
                #parent = spent_coin[4]
                parent = spent_coin.coin.parent_coin_info.hex()
                #puzzle = decode_puzzle_hash(spent_coin[3]).hex()
                puzzle = spent_coin.coin.puzzle_hash.hex()
                #amount = int(spent_coin[5] * XCH_MOJO)
                amount = spent_coin.coin.amount
            conn.close()

            logging(debug_logger, "DEBUG", f"LOAD i fetcher parenty: {parent}")
            logging(debug_logger, "DEBUG", f"LOAD i fetcher puzz: {puzzle}")
            logging(debug_logger, "DEBUG", f"LOAD i fetcher amo: {amount}")
            coin_name = UTILS.calc_coin_id(parent, puzzle, amount)  # we already have the coin_name
            logging(debug_logger, "DEBUG", f"LOAD i fetcher coin NAME: {coin_name}")

            logging(debug_logger, "DEBUG", f"LOAD i here the COIN NAMEEEEE: {coin_name}")
            logging(debug_logger, "DEBUG", f"LOAD i SPENRT NAMEEEEE: {spent_coin.coin_name}")
            out = RPC.call_rpc_node('get_puzzle_and_solution', coin_id=spent_coin.coin_name.hex(), height=spent_height)
            program = PyProgram.fromhex(out['puzzle_reveal'])
            puzzle_disassembled = disassemble(program)
            logging(debug_logger, "DEBUG", f"LOAD i fetcher program: {program}")
            unroll_puzzles = PUZ.unroll_puzzle_to_nodes(program)
            puz_names, puz_hashes = PUZ.puzzle_layers(program)
            layered_puzzle_type, layered_puzzle_name = PUZ.compare_unrolled_puzzle_to_known_layered_puzzles(puz_hashes, program)
            logging(debug_logger, "DEBUG", f"LOAD puz_hashes: {puz_hashes}")

            with address_loaders.lock:
                address_loaders.puzzle_and_sol_rpc = out
                address_loaders.puzzle_disassembled = puzzle_disassembled
                address_loaders.unrolled_puzzles = unroll_puzzles
                address_loaders.layered_puzzle_type = layered_puzzle_type
                address_loaders.layered_puzzle_name = layered_puzzle_name
                address_loaders.layered_puzzle_fingerprint = '|'.join(puz_hashes)

            logging(debug_logger, "DEBUG", f"LOAD loaders ENDED")

        except Exception as e:
            logging(debug_logger, "DEBUG", f"LOAD program exc {e}")
            logging(debug_logger, "DEBUG", f"LOAD program exc erbello")
            text = traceback.format_exc()
            s_text = text.split('\n')
            text = text.replace("\n", "")
            logging(debug_logger, "DEBUG", f"LOAD irogram exc {text}")
            for n, i in enumerate(s_text):
                logging(debug_logger, "DEBUG", f"LOAD i{n}-{i}")


    else:
        with address_loaders.lock:
            address_loaders.unrolled_puzzles = None  # no spent coins



    logging(debug_logger, "DEBUG", "LOAD the loader end")


###################### CACHE MODE #######################################
###################### CACHE MODE #######################################
###################### CACHE MODE #######################################
# s between two reloads of the viewer while the cache queue fills its address, by stage (coins,
# details, memos); with the queue in another roto (no progress here), every CACHE_RELOAD_OTHER
CACHE_RELOAD_EVERY = (2, 10, 30)
CACHE_RELOAD_OTHER = 15


def cache_state_text(state) -> str:
    """The progress of an address in the cache queue (follow_cache_build), for a status: the coins
    first (seconds), then their details (parents, hints, children), then their memos"""
    if state is None:
        return ''
    stage, done, total = state
    what = ("building cache", "adding details", "reading memos")[stage]
    return f"{what}..." if total is None else f"{what}... {done:,} / {total:,} coins"


def follow_cache_build(screenState: ScreenState, main_scope: Scope, address_loaders) -> tuple:
    """The address viewer, each time it draws: its address is on screen (the queue does its chunks
    first), its progress in the queue (WDB.CacheUpdater.job_state: stage, done, total, or None), and
    its tables reloaded in a thread at its first coins, then when the progress moved, at most every
    CACHE_RELOAD_EVERY of the stage; once more when it is done, with the PUZZLE tab"""
    updater = screenState.cache_updater
    puzzle_hash = address_loaders.puzzle_hash
    updater.focus_on(puzzle_hash)
    state = updater.job_state(puzzle_hash)
    data = main_scope.data
    now = time.time()
    previous = data.get('cache_state')
    running = data.get('cache_reload_thread')
    if running is not None and running.is_alive():
        return state
    uncurry = False
    if state is not None:
        # the first coins at once: the first chunk is small for this
        first = state[0] == 0 and state[1] > 0 and (previous is None or previous[:2] == (0, 0))
        due = first or (state != previous and now - data.get('cache_reload_at', 0) >= CACHE_RELOAD_EVERY[state[0]])
    elif previous is not None:
        due, uncurry = True, True  # it is done
    else:
        due = not updater.owner and now - data.get('cache_reload_at', 0) >= CACHE_RELOAD_OTHER
    if due:
        data['cache_state'], data['cache_reload_at'] = state, now
        thread = _start_screen_thread(screenState, "reload address tables", load_the_loaders, screenState,
                                      address_loaders, kwargs={'uncurry_puzzle': uncurry}, track=False)
        data['cache_reload_thread'] = thread
    return state


def load_the_loaders_cache_mode(screenState: ScreenState, address_loaders: AddressLoaders, inbound: bool = True,
                                outbound: bool = True, uncurry_puzzle: bool = True, update_cache: bool = False,
                                follow: bool = True):
    """follow: with update_cache, the cache updater follows the address after its build. False for
    a puzzle hash opened from a hinted row: it is built again (it is small) each time it is opened"""
    # TODO: make a class from the address_loaders
    logging(debug_logger, "DEBUG", "LOAD the loader init")
    table_name = 'coin_record'
    chunk_size = 200  # 120  # height * 2  # to be sure to have at least 2 full screen of data
    offset = 0
    sorting_column = 'confirmed_index'
    filters = None  # {'in_main_chain': 1}

    timo = UTILS.Timer()
    timo.start()
    timo.clocking('start')

    with address_loaders.lock:
        search_value = address_loaders.puzzle_hash
        start_height = address_loaders.start_height
        start_height = address_loaders.start_height
        end_height = address_loaders.end_height
        remove_spent_coins = address_loaders.remove_spent_coins
        remove_self_transactions = address_loaders.remove_self_transactions
        show_phantom_coin_outputs = address_loaders.show_phantom_coin_outputs
        logging(debug_logger, "DEBUG", f"LOAD remove SPENT: {remove_spent_coins}")
        logging(debug_logger, "DEBUG", f"LOAD remove SELF: {remove_self_transactions}")


    if update_cache:
        # basic address stats
        def main_info_puzzle():
            # a followed address: the cache keeps its balance and counts at every block (WDB.CacheUpdater.
            # apply_deltas); from the node they take 18 s for millions of coins. Only the hinted ones here
            cache_conn = WDB.get_connection(CONF.DB_CACHED_BLOCKCHAIN)
            try:
                kept = WDB.followed_height(cache_conn, bytes(search_value)) is not None \
                    and WDB.retrive_cache_address_info(cache_conn, search_value) is not None
                if kept:
                    unspent, total = WDB.FetchMaker.get_hinted_amount_and_type_count_from_puzzle_hash(DB_BLOCKCHAIN_RO, search_value)
                    with address_loaders.lock:
                        address_loaders.unspent_hinted_coin_count = unspent
                        address_loaders.total_hinted_coin_count = total
                    with cache_conn:
                        cache_conn.execute("UPDATE cached_address_info SET total_hinted_count = ?, "
                                           "unspent_hinted_count = ? WHERE puzzle_hash = ?", (total, unspent, search_value))
                    return
            finally:
                cache_conn.close()
            balance, unspent_coin_count, total_coin_count, peak_height = WDB.FetchMaker.get_total_amount_and_count_from_puzzle_hash(DB_BLOCKCHAIN_RO, search_value)
            with address_loaders.lock:
                address_loaders.balance = balance
                address_loaders.unspent_coin_count = unspent_coin_count
                address_loaders.total_coin_count = total_coin_count
            unspent_hinted_coin_count, total_hinted_coin_count = WDB.FetchMaker.get_hinted_amount_and_type_count_from_puzzle_hash(DB_BLOCKCHAIN_RO, search_value)
            with address_loaders.lock:
                address_loaders.unspent_hinted_coin_count = unspent_hinted_coin_count
                address_loaders.total_hinted_coin_count = total_hinted_coin_count

            cache_conn = WDB.get_connection(CONF.DB_CACHED_BLOCKCHAIN)
            try:
                WDB.insert_cache_address_info(cache_conn, search_value, peak_height, balance, total_coin_count, unspent_coin_count, total_hinted_coin_count, unspent_hinted_coin_count)
                logging(debug_logger, "DEBUG", f"LOAD INFOO INDDDDDDERST")
            except Exception as e:
                logging(debug_logger, "DEBUG", f"LOAD INFOO exc {e}")
                logging(debug_logger, "DEBUG", f"LOAD INFOOO edarbello")
                text = traceback.format_exc()
                text = text.replace("\n", "")
                logging(debug_logger, "DEBUG", f"LOAD irogram exc {text}")
                import time
                time.sleep(2)
            finally:
                cache_conn.close()

        timo.clocking('init lock')
        _start_screen_thread(screenState, 'puzzle info', main_info_puzzle)

        logging(debug_logger, "DEBUG", "LOAD the loader param")
        # start a thread the build the cache or update if alredy there
        timo.clocking('init amount type count')


        # the cache queue builds it (WDB.CacheUpdater, one chunk of each address in turn); the viewer
        # reads its progress when it draws (job_state) and reloads its tables when it moves
        screenState.cache_updater.request(search_value, follow=follow)

    timo.clocking('cache update')
    logging(debug_logger, "DEBUG", "LOAD updated the cache")

    # coin_info
    cache_conn = WDB.get_connection(CONF.DB_CACHED_BLOCKCHAIN)
    try:
        add_info = WDB.retrive_cache_address_info(cache_conn, search_value)
        if add_info:
            with address_loaders.lock:
                address_loaders.balance = add_info[1]
                address_loaders.unspent_coin_count = add_info[3]
                address_loaders.total_coin_count = add_info[2]
                address_loaders.unspent_hinted_coin_count = add_info[5]
                address_loaders.total_hinted_coin_count = add_info[4]
    except Exception as e:
        logging(debug_logger, "DEBUG", f"LOAD INFO ERROR{e}")
        UTILS.logging_traceback("LOAD INFO")
    finally:
        cache_conn.close()

    # the first time the coins show before they are counted (count_later: the count of millions takes a
    # second); a reload counts first, the table keeps the loader before it meanwhile
    with address_loaders.lock:
        first_time = address_loaders.address_loader is None

    # Inbound from cache
    def inbound_call():
        fetcher = WDB.FetchMaker.CACHE_puzzle_hash_fetcher(search_value, sorting_column, start_height, end_height, remove_spent_coins, remove_self_transactions)
        fetcher_first_last = WDB.FetchMaker.CACHE_puzzle_hash_fetcher(search_value, sorting_column, start_height, end_height,
                                                                      remove_spent_coins, remove_self_transactions, first_last_count=True)

        logging(debug_logger, "DEBUG", "LOAD fetcher DONE")

        timo.clocking('fetch_maker')
        try:
            add_loader = WDB.DataChunkLoader(
                CONF.DB_CACHED_BLOCKCHAIN, table_name, chunk_size, fetcher, fetcher_first_last, offset,
                filters=filters, sorting_column=sorting_column, data_struct=TYPES.CoinRecordRoto.to_list_inbound,
                count_later=first_time)
            with address_loaders.lock:
                address_loaders.address_loader = add_loader
        except Exception as e:
            logging(debug_logger, "DEBUG", f"LOAD OUT exc {e}")
            logging(debug_logger, "DEBUG", f"LOAD edarbello")
            text = traceback.format_exc()
            text = text.replace("\n", "")
            logging(debug_logger, "DEBUG", f"LOAD irogram exc {text}")
            import time
            time.sleep(2)

        timo.clocking('inbound')
        logging(debug_logger, "DEBUG", "LOAD the loader INbound")
        logging(debug_logger, "DEBUG", "LOAD eeeeeeeeeeeeeeeeeenddhe loader INbound")

    # Outbound
    def outbound_call():
        fetcher = WDB.FetchMaker.CACHE_puzzle_hash_outbound_fetcher(search_value, sorting_column, start_height, end_height, remove_spent_coins, remove_self_transactions, show_phantom_coin_outputs)
        fetcher_first_last = WDB.FetchMaker.CACHE_puzzle_hash_outbound_fetcher(search_value, sorting_column, start_height, end_height, remove_spent_coins,
                                                                               remove_self_transactions, show_phantom_coin_outputs, first_last_count=True)

        timo.clocking('fetch_maker out')
        try:
            add_loader_out: WDB.DataChunkLoader = WDB.DataChunkLoader(
                CONF.DB_CACHED_BLOCKCHAIN, table_name, chunk_size, fetcher, fetcher_first_last, offset,
                filters=filters, sorting_column=sorting_column, data_struct=TYPES.CoinRecordRoto.to_list_outbound,
                count_later=first_time)
            with address_loaders.lock:
                address_loaders.address_loader_outbound = add_loader_out
        except Exception as e:
            logging(debug_logger, "DEBUG", f"LOAD OUT exc {e}")
            logging(debug_logger, "DEBUG", f"LOAD edarbello")
            text = traceback.format_exc()
            text = text.replace("\n", "")
            logging(debug_logger, "DEBUG", f"LOAD irogram exc {text}")
            import time
            time.sleep(2)

        timo.clocking('outbound')

        logging(debug_logger, "DEBUG", "LOAD the loader OUT OUT OUT")

    if inbound:
        inbound_call()
        outbound_call()
    else:
        outbound_call()
        inbound_call()

    if first_time:
        with address_loaders.lock:
            loaders = [address_loaders.address_loader, address_loaders.address_loader_outbound]
        for loader in loaders if inbound else loaders[::-1]:
            if loader is not None:
                loader.count()

    logging(debug_logger, "DEBUG", "LOAD the loader PUTPUTPUTPUTPUTPUTPTU")

    # Uncurry puzzle
    logging(debug_logger, "DEBUG", f"LOAD the bool {uncurry_puzzle}")
    with address_loaders.lock:
        add_loader_out = address_loaders.address_loader_outbound
        puzzle_unknown = address_loaders.puzzle_and_sol_rpc is None
    logging(debug_logger, "DEBUG", f"LOAD row count {add_loader_out.total_row_count}")
    # also when the first spent coin appears after the first load (spent in a new block). Any
    # spent coin: not the outbound rows, a spend that only pays the address itself has none
    if uncurry_puzzle or puzzle_unknown:
        with sqlite3.connect(CONF.DB_CACHED_BLOCKCHAIN, uri=True) as conn:
            spent_coin: TYPES.CoinRecordRoto = WDB.FetchMaker.CACHE_one_spent_coin(conn, search_value)
        conn.close()
        if spent_coin is not None:
            try:
                parent = None
                puzzle = None
                amount = None
                coin_id = None
                spent_height = None
                logging(debug_logger, "DEBUG", f"LOAD pre coin: {search_value}")

                # any spent coin has the puzzle reveal of the puzzle hash (read above)
                logging(debug_logger, "DEBUG", f"LOAD i fetcher a check THIS: {spent_coin}")
                #spent_height = int(spent_coin[1])
                spent_height = spent_coin.spent_block_index
                #parent = spent_coin[4]
                parent = spent_coin.coin.parent_coin_info.hex()
                #puzzle = decode_puzzle_hash(spent_coin[3]).hex()
                puzzle = spent_coin.coin.puzzle_hash.hex()
                #amount = int(spent_coin[5] * XCH_MOJO)
                amount = spent_coin.coin.amount

                logging(debug_logger, "DEBUG", f"LOAD i fetcher parenty: {parent}")
                logging(debug_logger, "DEBUG", f"LOAD i fetcher puzz: {puzzle}")
                logging(debug_logger, "DEBUG", f"LOAD i fetcher amo: {amount}")
                coin_name = UTILS.calc_coin_id(parent, puzzle, amount)  # we already have the coin_name
                logging(debug_logger, "DEBUG", f"LOAD i fetcher coin NAME: {coin_name}")

                logging(debug_logger, "DEBUG", f"LOAD i here the COIN NAMEEEEE: {coin_name}")
                logging(debug_logger, "DEBUG", f"LOAD i SPENRT NAMEEEEE: {spent_coin.coin_name}")
                logging(debug_logger, "DEBUG", f"LOAD i SPENRT NAMEEEEE: {spent_coin.coin_name.hex()}")
                logging(debug_logger, "DEBUG", f"LOAD i SPENRT height: {spent_height}")
                out = RPC.call_rpc_node('get_puzzle_and_solution', coin_id=spent_coin.coin_name.hex(), height=spent_height)
                program = PyProgram.fromhex(out['puzzle_reveal'])
                puzzle_disassembled = disassemble(program)
                logging(debug_logger, "DEBUG", f"LOAD i fetcher program: {program}")
                unroll_puzzles = PUZ.unroll_puzzle_to_nodes(program)
                puz_names, puz_hashes = PUZ.puzzle_layers(program)
                layered_puzzle_type, layered_puzzle_name = PUZ.compare_unrolled_puzzle_to_known_layered_puzzles(puz_hashes, program)
                logging(debug_logger, "DEBUG", f"LOAD puz_hashes: {puz_hashes}")

                with address_loaders.lock:
                    address_loaders.puzzle_and_sol_rpc = out
                    address_loaders.puzzle_disassembled = puzzle_disassembled
                    address_loaders.unrolled_puzzles = unroll_puzzles
                    address_loaders.layered_puzzle_type = layered_puzzle_type
                    address_loaders.layered_puzzle_name = layered_puzzle_name
                    address_loaders.layered_puzzle_fingerprint = '|'.join(puz_hashes)

                logging(debug_logger, "DEBUG", f"LOAD loaders ENDED")

            except Exception as e:
                logging(debug_logger, "DEBUG", f"LOAD program exc {e}")
                logging(debug_logger, "DEBUG", f"LOAD program exc erbello")
                text = traceback.format_exc()
                s_text = text.split('\n')
                text = text.replace("\n", "")
                logging(debug_logger, "DEBUG", f"LOAD irogram exc {text}")
                for n, i in enumerate(s_text):
                    logging(debug_logger, "DEBUG", f"LOAD i{n}-{i}")


        else:
            with address_loaders.lock:
                address_loaders.unrolled_puzzles = None  # no spent coins
            logging(debug_logger, "DEBUG", f"LOAD NOOOOO SPENT COIN")

        logging(debug_logger, "DEBUG", f"LOAD NOOOOO UNVURRY")
        logging(debug_logger, "DEBUG", f"LOAD NOOOOO UNVURRY")
        logging(debug_logger, "DEBUG", f"LOAD NOOOOO UNVURRY")

    logging(debug_logger, "DEBUG", "DB TIMO LOAD fetch: ")
    timo.clocking('end')
    timo.end()
    timo_s = f"{timo}"
    timo_ss = timo_s.split('\n')
    logging(debug_logger, "DEBUG", "DB TIMO LOAD fetch: ")
    for n, i in enumerate(timo_ss):
        logging(debug_logger, "DEBUG", f"DB TIMO LOAD i{n}-{i}")


    logging(debug_logger, "DEBUG", "LOAD TIMO the loader ENNNNNNNNNDDDDDDDDDD")
    logging(debug_logger, "DEBUG", "LOAD TIMO the loader ENNNNNNNNNDDDDDDDDDD")
    logging(debug_logger, "DEBUG", "LOAD TIMO the loader ENNNNNNNNNDDDDDDDDDD")


load_the_loaders = load_the_loaders_cache_mode


def scopeAction_address_loader(scope: Scope, screenState: ScreenState, search_value: str, follow: bool = True):
    """The address viewer of an address or puzzle hash (the watchlist, a link): its cache is built
    if it is not there yet, then followed (follow False: built, not followed, for a link)"""
    if search_value is None:
        return scope

    new_name = f"{scope.parent_scope.name}_{search_value}"
    search_value = UTILS.string_to_bytes32(search_value)

    logging(debug_logger, "DEBUG", f'LOAD type {type(search_value)}')
    address_loaders: AddressLoaders = AddressLoaders()
    address_loaders.puzzle_hash = search_value

    # load_the_loaders(address_loaders)  # DEBUG
    _start_screen_thread(screenState, "loading address", load_the_loaders, screenState, address_loaders,
                         kwargs={'update_cache': True, 'follow': follow})
    return open_child_screen(scope, screenState, new_name, screen_address_viewer, address_loaders=address_loaders)


HINTED_TAB_TYPES = {'CAT': PUZ.TOKEN_ASSETS, 'NFT': ('NFT',)}  # the rest goes in OTHER


def load_hinted_groups(address_loaders: AddressLoaders):
    """The puzzle hashes of the coins hinted to the address, then the puzzle of the ones not
    read yet, one RPC call each (WDB.classify_hinted_group), saved in the cache DB: also the ones
    read from a coin's parent once a coin of theirs is spent (their own puzzle now). Only the ones
    the tabs show (hinted_shown): a DataLayer store has a puzzle hash per update, thousands, all
    spent but one. Run it in a thread; a second call while one reads only reloads the groups"""
    with address_loaders.lock:
        hint = address_loaders.puzzle_hash
    try:
        groups = WDB.FetchMaker.get_hinted_groups(DB_BLOCKCHAIN_RO, hint)
    except Exception:
        UTILS.logging_traceback("HINTED GROUPS")
        return
    cache_conn = WDB.get_connection(CONF.DB_CACHED_BLOCKCHAIN)
    try:
        known = WDB.load_hinted_puzzle_types(cache_conn)
        types = {g['puzzle_hash']: known[g['puzzle_hash']] for g in groups if g['puzzle_hash'] in known}
        with address_loaders.lock:
            show_spent = address_loaders.hinted_show_spent
        shown = hinted_shown(groups, show_spent)
        todo = hinted_to_read(shown, types)
        for g in shown:  # their labels here, not while drawing (ui-rules 6)
            if g['puzzle_hash'] in types:
                hinted_class(address_loaders, g['puzzle_hash'], types[g['puzzle_hash']])
        with address_loaders.lock:
            address_loaders.hinted_groups = groups
            address_loaders.hinted_types = types
            if not todo or address_loaders.hinted_progress is not None:
                return  # nothing to classify, or another thread is classifying
            address_loaders.hinted_progress = (0, len(todo))
        try:
            for n, g in enumerate(todo):
                with address_loaders.lock:
                    if show_spent and not address_loaders.hinted_show_spent:
                        break  # s again: the rest is not shown
                try:
                    result = WDB.classify_hinted_group(hint, g)
                except Exception:
                    # not saved: tried again the next time the address is opened
                    UTILS.logging_traceback("HINTED CLASSIFY")
                else:
                    WDB.save_hinted_puzzle_type(cache_conn, g['puzzle_hash'], result)
                    hinted_class(address_loaders, g['puzzle_hash'], result)
                    with address_loaders.lock:
                        address_loaders.hinted_types[g['puzzle_hash']] = result
                with address_loaders.lock:
                    address_loaders.hinted_progress = (n + 1, len(todo))
        finally:
            with address_loaders.lock:
                address_loaders.hinted_progress = None
    finally:
        cache_conn.close()


def hinted_shown(groups: list, show_spent: bool) -> list:
    """The hinted groups the tabs show: the ones with unspent coins, with show_spent all of them"""
    return [g for g in groups if show_spent or g['unspent'] > 0]


def hinted_to_read(groups: list, types: dict) -> list:
    """The hinted groups to read from the node: the ones never read, and the ones read from a
    coin's parent that now have a spent coin (their own puzzle is on chain)"""
    return [g for g in groups if g['puzzle_hash'] not in types
            or (types[g['puzzle_hash']].of_parent and g['spent_coin'] is not None)]


HINTED_LABELS_FRAME_BUDGET = 0.02  # s a frame may spend on the hinted labels a catalog change made stale


def hinted_class(address_loaders: AddressLoaders, puzzle_hash: bytes, hinted) -> dict:
    """{puzzle_type, label} of a hinted puzzle hash with the catalog of now
    (WDB.classify_hinted_reveal, about 3 ms), kept in address_loaders.hinted_classes: computed again
    only when the catalog or the puzzle read changed. Thousands of them at every block kept the
    interpreter busy, and the cache queue waits for it at each row it writes"""
    generation = PUZ.catalog_generation()
    with address_loaders.lock:
        cached = address_loaders.hinted_classes.get(puzzle_hash)
    if cached is not None and cached[0] == generation and cached[1] == hinted:
        return cached[2]
    try:
        c = WDB.classify_hinted_reveal(hinted)
    except Exception:
        UTILS.logging_traceback("HINTED LABEL")
        c = {'puzzle_type': None, 'label': None}
    with address_loaders.lock:
        address_loaders.hinted_classes[puzzle_hash] = (generation, hinted, c)
    return c


def start_hinted_groups_load(screenState: ScreenState, address_loaders: AddressLoaders):
    _start_screen_thread(screenState, "hinted groups", load_hinted_groups, address_loaders)


def short_hex(value: bytes, side: int = 6) -> str:
    h = bytes(value).hex()
    return h if len(h) <= 2 * side + 1 else f"{h[:side]}…{h[-4:]}"


def scopeAction_hinted_address(scope: Scope, screenState: ScreenState, key):
    """enter on a hinted row: the address viewer of its puzzle hash, with a banner that says to
    which address it is hinted. Its cache is built but not followed (WDB.CacheUpdater)"""
    if key is None:
        return scope
    row = scope.main_scope.data.get('hinted_rows', {}).get(key)

    address_loaders = AddressLoaders()
    address_loaders.puzzle_hash = UTILS.string_to_bytes32(key)
    if row is not None and row['puzzle_type'] is not None:
        # its PUZZLE tab knows the puzzle only from a spent coin: an NFT held now has none
        with address_loaders.lock:
            address_loaders.layered_puzzle_type = PUZ.value_label('puzzle_type', row['puzzle_type'])

    _start_screen_thread(screenState, "loading hinted address", load_the_loaders, screenState, address_loaders,
                         kwargs={'update_cache': True, 'follow': False})
    return open_child_screen(scope, screenState, f"{scope.parent_scope.name}_{key}", screen_address_viewer,
                             address_loaders=address_loaders, hinted_from=row)


def watchlist_names() -> dict:
    """address -> name of the address watchlist"""
    path = CONF.USER_ADDX_WATCHLIST
    if not path.exists():
        return {}
    return {entry[0]: entry[1] for entry in WDB.load_csv_no_comments(path) if len(entry) > 1}


def short_address(puzzle_hash: bytes, names: dict) -> str:
    """The watchlist name of a puzzle hash, else its address shortened"""
    address = encode_puzzle_hash(bytes32(puzzle_hash), CONF.ADD_PREFIX)
    return names.get(address) or f"{address[:10]}…{address[-5:]}"


def singleton_holder(coin: dict, n: int, names: dict) -> str:
    """Who holds a coin of a lineage: the hint of the coin (an NFT, a DID), the launcher, the eve
    coin (often not hinted)"""
    if n == 0:
        return 'launcher'
    if coin.get('hint') is None:
        return 'eve' if n == 1 else '?'
    return short_address(coin['hint'], names)


def details_rows(address_loaders: AddressLoaders) -> tuple:
    """(labels, values, links) of the DETAILS tab of the address viewer: a singleton (its id, its
    lineage in short, what its puzzle keeps: an NFT's metadata and royalty, a DID's recovery) or
    a CAT (its asset id, name, who holds it). Links: rule 17"""
    with address_loaders.lock:
        facts = address_loaders.facts or {}
        lineage = address_loaders.lineage
        this_ph = bytes(address_loaders.puzzle_hash)
    names = facts.get('names', {})
    rows = []

    def address(puzzle_hash):
        a = encode_puzzle_hash(bytes32(puzzle_hash), CONF.ADD_PREFIX)
        return (names.get(a) + f" ({a[:10]}…{a[-5:]})" if names.get(a) else a), ('address', a)

    if facts.get('family') == 'CAT':
        rows.append(('asset id', facts['asset_id'], None))
        rows.append(('name', facts.get('cat_name') or 'not in the known CATs', None))
        if facts.get('held_by'):
            rows.append(('held by', *address(facts['held_by'])))

    elif facts.get('family') == 'SINGLETON':
        state = facts.get('state') or {}
        puzzle_type = state.get('puzzle_type')
        launcher_id = facts['launcher_id']
        label = 'store id' if puzzle_type == 'DATALAYER' else f"{puzzle_type} id" if puzzle_type else 'launcher id'
        rows.append((label, UTILS.launcher_to_singleton_id(launcher_id, puzzle_type), None))
        if lineage is None:
            rows.append(('lineage', facts.get('error') or 'reading...', None))
        else:
            launcher, current = lineage[0], lineage[-1]
            launcher_hex = f"0x{launcher['coin_name'].hex()}"
            rows.append(('launcher', launcher_hex, ('coin', launcher_hex)))
            rows.append(('created', f"{launcher['confirmed_index']:,} · {UTILS.timestamp_to_date(launcher['timestamp'])}",
                         ('block', launcher['confirmed_index'], 'block_coins_added', launcher_hex)))
            if facts.get('creator'):
                rows.append(('created by', *address(facts['creator'])))
            current_hex = f"0x{current['coin_name'].hex()}"
            if len(lineage) == 1:
                rows.append(('current coin', 'none: the launcher is not spent', None))
            elif current['spent_index'] > 0:
                rows.append(('current coin', f"none: melted at {current['spent_index']:,}",
                             ('block', current['spent_index'], 'block_coins_removed', current_hex)))
            else:
                rows.append(('current coin', current_hex, ('coin', current_hex)))
                if current.get('hint') and puzzle_type != 'DATALAYER':  # a store's hint is its own id
                    rows.append(('held by', *address(current['hint'])))
            spends = sum(1 for c in lineage[1:] if c['spent_index'] > 0)
            rows.append(('spends', f"{spends:,}", None))
            here = [c for c in lineage if c['puzzle_hash'] == this_ph]
            if current['puzzle_hash'] == this_ph and current['spent_index'] <= 0:
                rows.append(('this puzzle hash', 'holds the current coin', None))
            elif here:
                left = here[-1]['spent_index']
                rows.append(('this puzzle hash', f"held it from {here[0]['confirmed_index']:,}"
                             + (f" to {left:,}" if left > 0 else ''), None))

        if puzzle_type == 'NFT':
            did = state.get('owner_did')
            if did:
                rows.append(('owner DID', UTILS.launcher_to_singleton_id(did, 'DID'), ('singleton', did, 'DID')))
            else:
                rows.append(('owner DID', 'none', None))
            if state.get('royalty_address') is not None:
                text, link = address(state['royalty_address'])
                rows.append(('royalty', f"{(state.get('royalty_bps') or 0) / 100:g}% to {text}", link))
            metadata = state.get('metadata', {})
            if 'edition_number' in metadata:
                rows.append(('edition', f"{metadata['edition_number']} of {metadata.get('edition_total', '?')}", None))
            for key, name in (('data_uris', 'data uris'), ('data_hash', 'data hash'),
                              ('meta_uris', 'metadata uris'), ('meta_hash', 'metadata hash'),
                              ('license_uris', 'license uris'), ('license_hash', 'license hash')):
                value = metadata.get(key)
                if value:
                    rows.append((name, ' '.join(value) if isinstance(value, list) else value, None))
        elif puzzle_type == 'DID':
            rows.append(('owner puzzle', *address(state['owner'])))
            recovery = state.get('recovery')
            if isinstance(recovery, list):
                text = ', '.join(UTILS.launcher_to_singleton_id(r, 'DID') for r in recovery) or 'none'
            elif recovery and recovery != EMPTY_LIST_HASH:
                text = f"list hash 0x{recovery.hex()}"
            else:
                text = 'none'
            rows.append(('recovery list', text, None))
            rows.append(('verifications needed', str(state.get('verifications', '?')), None))
            metadata = state.get('metadata')
            if isinstance(metadata, dict):
                metadata = ', '.join(f"{k}: {v}" for k, v in metadata.items())
            rows.append(('metadata', metadata or 'none', None))
        if state:
            coin_hex = f"0x{facts['state_of'].hex()}"
            rows.append(('read from', f"the spend at {facts['state_height']:,}",
                         ('block', facts['state_height'], 'block_coins_removed', coin_hex)))
        elif lineage is not None and len(lineage) > 1:
            rows.append(('puzzle', 'not known: no coin of it is spent yet', None))
        if state.get('state_error'):
            rows.append(('error', state['state_error'], None))

    if facts.get('error') and not (facts.get('family') == 'SINGLETON' and lineage is None):
        rows.append(('error', facts['error'], None))
    if not rows:
        rows.append(('details', 'loading...', None))
    return [r[0] for r in rows], [r[1] for r in rows], [r[2] for r in rows]


LINEAGE_LEGEND = ['#', 'confirmed', 'spent', 'held by', 'puzzle hash', 'coin id']
LINEAGE_WIDTHS = [None, None, None, 24, None, None]  # the ids whole: the table cuts them (ui rule 16)


def lineage_rows(main_scope: Scope, address_loaders: AddressLoaders) -> tuple:
    """(rows, keys, marked) of the LINEAGE tab: the coins of the singleton from its launcher to its
    current coin, who held each; marked: the rows of this puzzle hash. Kept while the lineage is
    the same (a DID can have thousands of coins)"""
    with address_loaders.lock:
        lineage = address_loaders.lineage
        names = (address_loaders.facts or {}).get('names', {})
        this_ph = bytes(address_loaders.puzzle_hash)
    if lineage is None:
        return [], [], set()
    cached = main_scope.data.get('lineage_rows')
    if cached is not None and cached[0] is lineage:
        return cached[1]
    rows, keys = [], []
    for n, c in enumerate(lineage):
        spent = f"{c['spent_index']:,}" if c['spent_index'] > 0 else 'unspent'
        rows.append([str(n), f"{c['confirmed_index']:,}", spent, singleton_holder(c, n, names),
                     '0x' + bytes(c['puzzle_hash']).hex(), '0x' + bytes(c['coin_name']).hex()])
        keys.append('0x' + c['coin_name'].hex())
    marked = {i for i, c in enumerate(lineage) if c['puzzle_hash'] == this_ph}
    main_scope.data['lineage_rows'] = (lineage, (rows, keys, marked))
    return rows, keys, marked


def screen_address_watchlist(stdscr, keyboardState: KeyboardState, screenState: ScreenState, fullNodeState: FullNodeState, figlet=False):

    path = CONF.USER_ADDX_WATCHLIST

    if path.exists():
        addx = WDB.load_csv_no_comments(path)
    else:
        # write and empty file
        empty_line = [('#address', 'name', 'some notes')]
        WDB.save_csv(path, empty_line)
        addx = []

    new_addx = [[] for _ in range(3)]
    swap_col = [1,0,2]
    for u, add in enumerate(addx):
        for i in range(3):
            new_addx[i].append('')
        for n, a in enumerate(add):
            new_addx[swap_col[n]][u] = a

    C_background = screenState.colors["background"]
    P_text = screenState.colorPairs["body"]
    P_error = screenState.colorPairs["error_white"]
    P_title = screenState.colorPairs["title"]
    P_title_selected = screenState.colorPairs["xch"]
    P_tab_soft = screenState.colorPairs["tab_soft"]

    # init color table
    data_table_colors = [[None] * len(new_addx[0]) for _ in range(3)]

    # parse for watchlist error
    for n, add in enumerate(new_addx[1]):
        add_value = UTILS.string_to_bytes32(add)
        try:
            encode_puzzle_hash(add_value, CONF.ADD_PREFIX)
        except:
            new_addx[2][n] = 'ERROR: DECODING ADDRESS - ' + new_addx[2][n]
            logging(debug_logger, "DEBUG", f"exception decoding watchlist address: {add}")
            new_addx[1][n] = None
            for i in range(3):
                data_table_colors[i][n] = P_error


    height = screenState.screen_size.y
    width = screenState.screen_size.x

    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    #main_scope.update_2d()
    main_scope.update()

    # sub win
    win = createFullSubWin(stdscr, screenState, height, width)
    win.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))

    main_win_size = win.getmaxyx()
    main_win_size = UIgraph.Point(main_win_size[1], main_win_size[0])
    pos = UIgraph.Point(1,1)
    pos_orig = pos
    max_y = main_win_size.y - pos.y - 3

    text = 'address watchlist'
    ELEMENTS.create_text_double_space(win, screenState, pos, text, P_title_selected, C_background,
                                      3, True, inv_color=False)


    pos += UIgraph.Point(0,3)

    tab_legend = ['name', 'address', 'notes']

    max_y = main_win_size.y - pos.y - 3
    min_y = max(15, len(new_addx[0]) + 1)
    tab_size = UIgraph.Point(80, min_y)
    tab_size = UIgraph.Point(80, max_y)



    ### custom init scope and add to parent
    tab_name = "address_watchlist"
    scope_name = f"{main_scope.id}_{tab_name}"
    if scope_name not in screenState.scopes:
        tab_scope = Scope(scope_name, main_scope.screen, screenState)
        tab_scope.parent_scope = main_scope
        tab_scope.main_scope = main_scope
        tab_scope.exec = ScopeActions.activate_scope
        tab_scope.exec_esc = TYPES.ScopeActions.exit_scope_N(2)
        main_scope.sub_scopes[tab_name] = tab_scope
        tab_scope.visible = True

        tab_scope.exec_own = scopeAction_address_loader
    else:
        tab_scope = screenState.scopes[scope_name]

    # make the tab active (not when the rename banner has the keys)
    if screenState.activeScope is main_scope:
        screenState.activeScope = tab_scope
    tab_scope = ELEMENTS.create_tab(win,
                                    screenState,
                                    main_scope,
                                    tab_name,
                                    new_addx,
                                    new_addx[1],
                                    data_table_colors,
                                    True,
                                    pos,
                                    tab_size,
                                    keyboardState,
                                    scopeAction_address_loader,  # TODO? already defined in tab_scope
                                    False,
                                    False,
                                    tab_legend,
                                    prepped_scope=tab_scope)

    # r: rename the selected entry, in a banner with its name (the banner of w in the address viewer)
    banner_name = 'rename_address_banner'
    rename_scope = screenState.scopes.get(banner_name)
    prefill = None
    if screenState.activeScope is tab_scope and addx:
        screenState.footer_text += "| rename=r "
        if 'r' in keyboardState.keys:
            row = addx[tab_scope.cursor % len(addx)]
            main_scope.data['rename_value'] = row[0]
            prefill = row[1] if len(row) > 1 else ''
            main_scope.data['rename_old_name'] = prefill
            main_scope.data['rename_note'] = row[2] if len(row) > 2 else ''
            screenState.activeScope = rename_scope  # None the first time: the banner makes its scope
        # d (or delete): remove the selected entry, after a confirmation (rule 5)
        screenState.footer_text += "| delete=d "
        if keyboardState.delete:
            row = addx[tab_scope.cursor % len(addx)]
            main_scope.data['entry_to_delete'] = (row[0], row[1] if len(row) > 1 else '')
            banner_scope = ELEMENTS.confirm_banner_scope(screenState, tab_scope, 'delete_entry_banner')
            banner_scope.cursor_x = 1  # cancel is selected when the banner opens
            screenState.activeScope = banner_scope
    if prefill is not None or (rename_scope is not None and (screenState.activeScope is rename_scope or
                                                             screenState.activeScope.name in rename_scope.sub_scopes)):
        ELEMENTS.create_save_address_banner(win, screenState, tab_scope, main_scope.data['rename_value'],
                                            'address', ScopeActions.rename_in_watchlist(path, 'address renamed...',
                                                                                     main_scope.data['rename_old_name']),
                                            kind='rename', prefill=prefill, notes=True,
                                            prefill_note=main_scope.data['rename_note'] if prefill is not None else None)
    entry = main_scope.data.get('entry_to_delete')
    if entry is not None:
        lines = ["Delete this entry from the watchlist?", f"{entry[1] or '(no name)'}  {entry[0]}",
                 "Only its line of the watchlist: the coins of the address saved in the cache DB stay."]
        if ELEMENTS.create_confirm_banner(win, screenState, tab_scope, 'delete_entry_banner', lines, 'delete entry'):
            remove_watchlist_entry(path, *entry)
            main_scope.data['entry_to_delete'] = None
            screenState.footer_message = 'entry deleted...'



def remove_watchlist_entry(path, value: str, name: str):
    """d in the watchlist: remove the line of value named name from the CSV at path (an address
    can be in it twice, with two names: only that one), the comment lines stay"""
    lines = WDB.load_csv(path)
    for n, line in enumerate(lines):
        if line and not line[0].startswith('#') and line[0] == value and (line[1] if len(line) > 1 else '') == name:
            WDB.save_csv(path, lines[:n] + lines[n + 1:])
            return


def coin_watchlist_rows(path) -> tuple:
    """(rows, keys, colors) of the coin watchlist CSV: name, coin id, notes; key: the coin id with
    0x (None for a line that is not a coin id, shown in the error color)"""
    if not path.exists():
        WDB.save_csv(path, [('#coin id', 'name', 'some notes')])
    rows, keys, colors = [], [], []
    for line in WDB.load_csv_no_comments(path):
        if not line:
            continue
        coin_id, name, notes = (list(line) + ['', ''])[:3]
        coin_hex = coin_id.strip().removeprefix('0x')
        valid = len(coin_hex) == 64 and all(c in '0123456789abcdefABCDEF' for c in coin_hex)
        rows.append([name, f"0x{coin_hex.lower()}" if valid else f"ERROR: not a coin id - {coin_id}", notes])
        keys.append(f"0x{coin_hex.lower()}" if valid else None)
        colors.append([None, None, None] if valid else ['error_white'] * 3)
    return rows, keys, colors


def open_watchlist_coin(scope: Scope, screenState: ScreenState, coin_id: str):
    """Enter on a row of the coin watchlist: its coin record (nothing on a line in error)"""
    if coin_id is None:
        return scope
    return ScopeActions.open_coin_record(scope, screenState, coin_id)


def screen_coin_watchlist(stdscr, keyboardState: KeyboardState, screenState: ScreenState, fullNodeState: FullNodeState, figlet=False):
    """The coins saved in db/user/coin_watchlist.csv (w in a coin record): enter opens one"""
    height = screenState.screen_size.y
    width = screenState.screen_size.x

    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()

    win = createFullSubWin(stdscr, screenState, height, width)
    win.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))

    pos = UIgraph.Point(1, 1)
    ELEMENTS.create_text_double_space(win, screenState, pos, 'coin watchlist', screenState.colorPairs["xch"],
                                      screenState.colors["background"], 3, True, inv_color=False)
    pos += UIgraph.Point(0, 3)

    rows, keys, colors = coin_watchlist_rows(CONF.USER_COIN_WATCHLIST)
    colors = [[screenState.colorPairs[c] if c else None for c in row] for row in colors]

    # the table takes the keys when the screen opens; esc leaves the screen
    tab_name = "coin_watchlist"
    scope_name = f"{main_scope.id}_{tab_name}"
    if scope_name not in screenState.scopes:
        tab_scope = Scope(scope_name, main_scope.screen, screenState)
        tab_scope.parent_scope = main_scope
        tab_scope.main_scope = main_scope
        tab_scope.exec = ScopeActions.activate_scope
        tab_scope.exec_esc = TYPES.ScopeActions.exit_scope_N(2)
        tab_scope.exec_own = open_watchlist_coin
        main_scope.sub_scopes[tab_name] = tab_scope
        tab_scope.visible = True
    tab_scope = screenState.scopes[scope_name]
    if screenState.activeScope is main_scope:
        screenState.activeScope = tab_scope

    screenState.help_notes.append(f"the coins of {CONF.USER_COIN_WATCHLIST}: w in a coin record adds one, the "
                                  f"file can be edited too (coin id, name, notes)")
    ELEMENTS.create_table(win, screenState, main_scope, tab_name,
                          ELEMENTS.TableSource(rows, keys, colors),
                          ELEMENTS.TableLook(['name', 'coin id', 'notes']),
                          pos, UIgraph.Point(width - 2, height - pos.y - 3), keyboardState,
                          open_watchlist_coin, prepped_scope=tab_scope)


def _cache_storage_load(show):
    cache_conn = WDB.get_connection(CONF.DB_CACHED_BLOCKCHAIN)
    try:
        stats = WDB.retrive_cache_db_stats(cache_conn, CONF.DB_CACHED_BLOCKCHAIN)
    finally:
        cache_conn.close()
    watchlist = WDB.watchlist_address_hashes()
    for a in stats['addresses']:
        a['in_watchlist'] = a['puzzle_hash'] in watchlist
    stats['watchlist_count'] = sum(1 for a in stats['addresses'] if a['in_watchlist'])
    stats['except_watchlist'] = len(stats['addresses']) - stats['watchlist_count']
    days = WDB.cache_keep_days()
    now = time.time()
    limit = now - days * 86400
    stats['deletes'] = {
        'watchlist': stats['except_watchlist'],
        'unused': sum(1 for a in stats['addresses']
                      if not a['in_watchlist'] and (a.get('last_opened') or 0) < limit),
    }
    return _storage_with_space(stats, CONF.DB_CACHED_BLOCKCHAIN, show)


def screen_cache_db(stdscr, keyboardState: KeyboardState, screenState: ScreenState, fullNodeState: FullNodeState, figlet=False):
    """Addresses saved in the cache DB, their keep policy (daily maintenance), manual clear
    buttons (except watchlist / whole DB), and per-address table (d deletes one)"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update_2d()
    data = main_scope.data
    title = 'cache blockchain DB'
    win, main_win_size, pos = screen_win(stdscr, screenState, title)
    # path tag beside title (rule 1)
    path_x = 1 + len(title) + 4
    path_room = main_win_size.x - path_x - 4
    if path_room > 5:
        path = str(CONF.DB_CACHED_BLOCKCHAIN)
        if len(path) > path_room:
            path = '...' + path[-(path_room - 3):]
        ELEMENTS.create_tag(win, screenState, path_x, 1, path, 'value')
    screenState.help_notes.append("keep: what the daily maintenance of the service removes from the cache DB; "
                                  "watchlist addresses are protected from policy deletes")
    screenState.help_notes.append("last opened: when an address was last opened in the viewer; unused addresses "
                                  "older than the selected time are removed by policy")

    _storage_load(screenState, data, "loading cache stats", _cache_storage_load, every=30)
    stats = data.get('storage')
    state = []
    if data.get('storage_error'):
        state.append(['error', data['storage_error']])
    elif stats is None:
        state.append(['cache stats', 'loading...'])
    else:
        n_add = len(stats['addresses'])
        state += [['addresses', f"{n_add:,}" if n_add else "0"],
                  ['watchlist', f"{stats.get('watchlist_count', 0):,}"],
                  ['coin rows', UTILS.human_int(stats['total_rows'])]]
        if 'space' in stats:
            state += _space_state(stats['space'])
        else:
            state.append(['file', UTILS.human_bytes(stats['file_size'])])
    pos = state_row(win, screenState, keyboardState, main_scope, "cache_db_state",
                    _storage_state(data, state), pos, main_win_size)
    if stats is None or data.get('storage_error'):
        return

    keep, days, pos, draw_menus = _storage_policy_panel(
        win, screenState, main_scope, data, pos, main_win_size, WDB.CACHE_KEEPS,
        WDB.cache_keep(), CONF.CACHE_KEEP, WDB.cache_keep_days(), CONF.CACHE_KEEP_AFTER,
        lambda k, d: f"delete now: {stats.get('deletes', {}).get(k, 0):,} addresses" if k != 'everything' else None,
        clear_except_label='clear except watchlist')
    policy_text = WDB.keep_label(WDB.CACHE_KEEPS, keep, days)
    pos = _service_note(
        win, screenState, pos, main_win_size,
        f"policy: {policy_text} (daily maintenance) | watchlist addresses are kept by policy & clear except "
        "watchlist; clear the whole DB wipes all (watchlist rebuilds on next start).")

    # per-address table below the clear row
    if stats['addresses']:
        table_rows, table_keys, sort_keys = [], [], []
        for add in stats['addresses']:
            addr_str = encode_puzzle_hash(add['puzzle_hash'], CONF.ADD_PREFIX)
            wl_label = 'yes' if add.get('in_watchlist') else '-'
            lo = add.get('last_opened')
            lo_text = datetime.fromtimestamp(lo).strftime('%Y-%m-%d %H:%M') if lo else '-'
            table_rows.append([addr_str, wl_label, UTILS.human_int(add['coins']),
                               UTILS.human_int(add['created']), UTILS.human_bytes(add['size']),
                               str(add['last_height']), lo_text])
            table_keys.append(add)
            sort_keys.append((addr_str, wl_label, add['coins'], add['created'],
                              add['size'], add['last_height'], lo))
        legend = ['address', 'watchlist', 'coins', 'created coins', '~ size', 'last height', 'last opened']
        tab_size = UIgraph.Point(min(150, main_win_size.x - 4), max(5, main_win_size.y - pos.y - 2))
        if tab_size.y >= 5:
            tab_scope = ELEMENTS.create_table(
                win, screenState, main_scope, "cache_db",
                ELEMENTS.TableSource(table_rows, table_keys, None, sort_keys=sort_keys),
                ELEMENTS.TableLook(legend, [None, 9, None, None, None, None, None]),
                pos, tab_size, keyboardState, ScopeActions.exit_scope)
            if tab_scope is screenState.activeScope and not data.get('storage_job'):
                screenState.footer_text += "| delete address=d "
                if keyboardState.delete:
                    data['address_to_delete'] = tab_scope.data.get('selected_key') or stats['addresses'][tab_scope.cursor % len(stats['addresses'])]
                    banner_scope = ELEMENTS.confirm_banner_scope(screenState, tab_scope, 'delete_address_banner')
                    banner_scope.cursor_x = 1
                    screenState.activeScope = banner_scope

    draw_menus()  # last: an open list goes over the rest

    add = data.get('address_to_delete')
    if add is not None:
        tab_scope = screenState.scopes.get('cache_db') or main_scope
        lines = ["Delete this address from the cache DB?",
                 encode_puzzle_hash(add['puzzle_hash'], CONF.ADD_PREFIX),
                 f"{UTILS.human_int(add['coins'])} coins and {UTILS.human_int(add['created'])} created coins, "
                 f"~ {UTILS.human_bytes(add['size'])}. It is not followed anymore: open it to build it again."]
        if ELEMENTS.create_confirm_banner(win, screenState, tab_scope, 'delete_address_banner',
                                          lines, 'delete address'):
            address = encode_puzzle_hash(add['puzzle_hash'], CONF.ADD_PREFIX)
            data['address_to_delete'] = None
            _storage_job(screenState, data, f"deleting {address}",
                         lambda ph: (screenState.cache_updater.remove(ph), f"deleted {address}")[1],
                         add['puzzle_hash'])

    banner = data.get('storage_banner')
    if banner == 'delete_now' and keep != 'everything':
        what = WDB.keep_label(WDB.CACHE_KEEPS, keep, days)
        count = stats.get('deletes', {}).get(keep, 0)
        lines = [f"Delete {count:,} cached addresses ({what})?",
                 f"Watchlist addresses ({stats.get('watchlist_count', 0):,}) are kept. Then the file is compacted."]
        if ELEMENTS.create_confirm_banner(win, screenState, main_scope, banner, lines, 'delete them'):
            data['storage_banner'] = None
            def _do_cache_policy():
                conn = WDB.get_connection(CONF.DB_CACHED_BLOCKCHAIN)
                try:
                    targets = WDB.cache_addresses_to_delete(conn, keep, days=days)
                finally:
                    conn.close()
                n = screenState.cache_updater.remove_many(targets, compact=True)
                return f"{n:,} cached addresses deleted ({what})"
            _storage_job(screenState, data, f"deleting cached addresses: {what}", _do_cache_policy)
    elif banner == 'clear_except':
        count = stats.get('except_watchlist', 0)
        lines = [f"Delete {count:,} non-watchlist cached addresses?",
                 f"Watchlist addresses ({stats.get('watchlist_count', 0):,}) are kept. Then the file is compacted."]
        if ELEMENTS.create_confirm_banner(win, screenState, main_scope, banner, lines, 'delete them'):
            data['storage_banner'] = None
            def _do_cache_except():
                conn = WDB.get_connection(CONF.DB_CACHED_BLOCKCHAIN)
                try:
                    targets = WDB.cache_addresses_to_delete(conn, 'except_watchlist')
                finally:
                    conn.close()
                n = screenState.cache_updater.remove_many(targets, compact=True)
                return f"{n:,} non-watchlist addresses deleted"
            _storage_job(screenState, data, "clearing non-watchlist cached addresses", _do_cache_except)
    elif banner == 'clear':
        lines = ["Clear the whole cache DB?",
                 f"{len(stats['addresses'])} addresses and {UTILS.human_int(stats['total_rows'])} coin rows "
                 f"are deleted, the file ({UTILS.human_bytes(stats['file_size'])}) shrinks.",
                 "No address is followed anymore: open an address to build it again, "
                 "the watchlist addresses are built again at the next start."]
        if ELEMENTS.create_confirm_banner(win, screenState, main_scope, banner, lines, 'clear the whole DB'):
            data['storage_banner'] = None
            _storage_job(screenState, data, "clearing the cache",
                         lambda: (screenState.cache_updater.clear(), "cache cleared")[1])


def start_cache_job(screenState: ScreenState, data: dict, job: str, done_message: str, fn, *args):
    """Run a change of the cache DB (clear, delete an address) in a thread, one at a time.
    The cacheDB screen shows the job while it runs, then reloads the stats"""
    def run():
        fn(*args)
        return done_message
    _start_data_job(screenState, data, job, run, ('cache_job', 'cache_job_message', 'cache_stats_time'), "CACHE JOB")


def storage_menu_items() -> list:
    return [
        ('disk use overview', screen_disk_use, ScopeActions.activate_scope, None),
        ('cache blockchain DB', screen_cache_db, ScopeActions.activate_scope, None),
        ('spend bundles DB', screen_storage_spend_bundles, ScopeActions.activate_scope, None),
        ('Splash offers DB', screen_storage_splash_offers, ScopeActions.activate_scope, None),
    ]


def screen_storage(stdscr, keyboardState, screenState: ScreenState, fullNodeState: FullNodeState, figlet=False):
    """The storage menu: the disk use overview of every DB and folder, the cache blockchain DB,
    the spend bundles DB, the Splash offers DB"""
    submenu(stdscr, keyboardState, screenState, fullNodeState, storage_menu_items())


def _maintenance_parts() -> tuple:
    """(when, result) of the last daily maintenance of the service, from CONF.MAINTENANCE_FILE"""
    data = WDB.load_maintenance()
    if not data.get('last_run'):
        return "not run yet", "-"
    at = datetime.fromtimestamp(data['last_run']).strftime('%Y-%m-%d %H:%M')
    return at, data.get('last_result') or '-'


def _maintenance_line() -> str:
    """The last daily maintenance of the service, as a line of text"""
    at, result = _maintenance_parts()
    return f"daily maintenance (by the service): {at}, {result}"


def _storage_job(screenState: ScreenState, data: dict, job: str, fn, *args):
    """A slow change of the storage screens (a delete, a compacting) in a thread, one at a time
    (rule 6): data['storage_job'] while it runs, then data['storage_message'] (what fn returns) and a reload"""
    _start_data_job(screenState, data, job, lambda: fn(*args), ('storage_job', 'storage_message', 'storage_loaded_at'),
                    "STORAGE", error="{job}: error: {e}")


def _storage_load(screenState: ScreenState, data: dict, name: str, fn, every: float = 60):
    """Load data['storage'] with fn in a thread, again after a job or every few seconds. fn(show):
    what it gives to show(value) is on the screen while it goes on"""
    def show(value):
        data['storage'] = value
    if not data.get('storage_job'):
        reload_in_thread(screenState, data, name, lambda: {'storage': fn(show)}, every,
                         ('storage_loading', 'storage_loaded_at', 'storage_error'), error=name + ": error: {e}")


def _compact(path):
    before, after = WDB.compact_db(path)
    return f"{Path(path).name} compacted: {UTILS.human_bytes(before)} -> {UTILS.human_bytes(after)}"


STORAGE_TAG_STEPS = 7


def storage_group_step(value, max_value, steps: int = STORAGE_TAG_STEPS):
    """Color ramp step (0..steps-1) for value relative to its group's maximum, or None when empty."""
    if value is None or value <= 0 or not max_value or max_value <= 0:
        return None
    ratio = min(1.0, max(0.0, value / max_value))
    return round((ratio ** 0.5) * (steps - 1))


def storage_ramp_colors(screenState, steps: int = STORAGE_TAG_STEPS) -> list:
    """(fg, bg) color pairs from white to azure_up for disk use overview tags."""
    fg = screenState.colors['background']
    return [(fg, UIgraph.addCustomColor(tuple(rgb), screenState.cursesColors))
            for rgb in HEAT.make_ramp([COLORS.RGB['white'], COLORS.RGB['azure_up']], steps)]


def screen_disk_use(stdscr, keyboardState, screenState: ScreenState, fullNodeState: FullNodeState, figlet=False):
    """The space of every DB (with what compacting gives back: free pages and empty space inside the pages),
    the folders roto writes (logs, catalog), Chia's own DBs and logs, system free space, and 7-day growth;
    c compacts the selected DB, s/S sort the table"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update_2d()
    title = "disk use overview"
    win, main_win_size, pos = screen_win(stdscr, screenState, title)
    data = main_scope.data
    screenState.help_notes.append("reclaimable: the space of a DB file that holds no data (free pages and the empty "
                                  "space inside the pages); compacting (c) gives it back to the disk")
    screenState.help_notes.append("7d growth: measured from daily snapshots once at least 1 day old, otherwise "
                                  "estimated from file/DB timestamps")
    screenState.help_notes.append("size, 7d growth tags: shaded white to azure within each group (azure = largest "
                                  "in its group)")
    screenState.help_notes.append("free space: red below 10 GB, yellow 10-50 GB, green above 50 GB")
    screenState.help_notes.append("name sort: groups db/*.db together first, then db/ subfolders, logs/, "
                                  "resources/, and chia/ by folder")
    screenState.help_notes.append("last maintenance, maintenance result: the daily maintenance, run by the service: "
                                  "the delete by age of the spend bundles (when it is on), the Splash offers by their "
                                  "keep policy, the compacting of the DBs with enough reclaimable space, the trim of "
                                  "the Splash log")

    _storage_load(screenState, data, "measuring the disk use",
                  lambda show: WDB.storage_rows(fresh=data.pop('measure_again', False), show=show))
    rows = data.get('storage')

    free_bytes = WDB.disk_free_bytes()
    if free_bytes is None:
        free_text, free_tag_kind, free_cell_color = '-', 'not known', None
    elif free_bytes < WDB.FREE_SPACE_RED:
        free_text = UTILS.human_bytes(free_bytes)
        free_tag_kind, free_cell_color = 'danger', screenState.colors['red']
    elif free_bytes <= WDB.FREE_SPACE_YELLOW:
        free_text = UTILS.human_bytes(free_bytes)
        free_tag_kind, free_cell_color = 'flag', screenState.colors['yellow_bee']
    else:
        free_text = UTILS.human_bytes(free_bytes)
        free_tag_kind, free_cell_color = 'ok', screenState.colors['chia_green']

    # title tags (rule 1): space used and system free space
    tags = []
    if rows is not None and not data.get('storage_error'):
        roto_total = sum(r['size'] for r in rows if r['group'] != 'chia')
        chia_total = sum(r['size'] for r in rows if r['group'] == 'chia')
        tags.append((f"roto {UTILS.human_bytes(roto_total)}", 'value'))
        if chia_total > 0:
            tags.append((f"chia {UTILS.human_bytes(chia_total)}", 'value'))
    if free_bytes is not None:
        tags.append((f"free {free_text}", free_tag_kind))
    tag_x = 1 + len(title) + 4
    for text, kind in tags:
        if tag_x + len(text) + 4 >= main_win_size.x - 1:
            break
        tag_x = ELEMENTS.create_tag(win, screenState, tag_x, 1, text, kind)

    # the state, a table of one row (rule 20)
    state = [['free space', free_text]]
    state_colors = [free_cell_color]
    if data.get('storage_error'):
        state.append(['error', data['storage_error']])
        state_colors.append(None)
    elif rows is None:
        state.append(['disk use', 'loading...'])
        state_colors.append(None)
    else:
        totals = {}
        for r in rows:
            totals[r['group']] = totals.get(r['group'], 0) + r['size']
        roto_total = sum(n for g, n in totals.items() if g != 'chia')
        state.append(['roto', UTILS.human_bytes(roto_total)])
        state_colors.append(None)
        for g, n in totals.items():
            state.append([g, UTILS.human_bytes(n)])
            state_colors.append(None)
    if data.get('storage_job'):
        state.append(['job', f"{data['storage_job']}..."])
        state_colors.append(None)
    elif data.get('storage_message'):
        state.append(['last action', data['storage_message']])
        state_colors.append(None)
    # the date never cut; the result last, to the end of the row (it can be long)
    at, result = _maintenance_parts()
    state += [['last maintenance', at], ['maintenance result', result]]
    state_colors += [None, None]
    pos = state_row(win, screenState, keyboardState, main_scope, "disk_use_state", state, pos, main_win_size,
                    colors=state_colors)
    if rows is None or data.get('storage_error'):
        return

    def when(t):
        return datetime.fromtimestamp(t).strftime('%Y-%m-%d %H:%M') if t else '-'

    max_size = {}
    max_growth = {}
    for r in rows:
        g_name = r['group']
        if r['size'] > max_size.get(g_name, 0):
            max_size[g_name] = r['size']
        gv = r.get('growth_7d')
        if gv is not None and gv > max_growth.get(g_name, 0):
            max_growth[g_name] = gv

    size_texts = [UTILS.human_bytes(r['size']) for r in rows]
    growth_texts = [WDB.format_growth(r.get('growth_7d'), r.get('growth_estimated', True)) for r in rows]
    size_w = max((len(t) for t in size_texts), default=0)
    growth_w = max((len(t) for t in growth_texts), default=0)
    ramp = storage_ramp_colors(screenState)

    table, colors, cell_attrs = [], [], {}
    for i, (r, size_text, growth_text) in enumerate(zip(rows, size_texts, growth_texts)):
        size_step = storage_group_step(r['size'], max_size.get(r['group'], 0))
        size_color = ramp[size_step] if size_step is not None else None
        gv = r.get('growth_7d')
        if gv is not None and gv > 0:
            g_step = storage_group_step(gv, max_growth.get(r['group'], 0))
            growth_color = ramp[g_step] if g_step is not None else None
        elif gv is not None and gv < 0:
            growth_color = screenState.colors['chia_green']
        else:
            growth_color = None
        table.append([r['group'], r['name'], f" {size_text:>{size_w}} ", f" {growth_text:>{growth_w}} ",
                      f"{UTILS.human_bytes(r['waste'])} ({r['waste_share']:.0%})" if 'waste' in r
                      else 'measuring...' if r.get('measuring') else '-',
                      when(r.get('compacted_at')) if r['is_db'] else '-', r['path']])
        colors.append([None, None, size_color, growth_color, None, None, None])
        cell_attrs[(i, 2)] = curses.A_BOLD
        cell_attrs[(i, 3)] = curses.A_BOLD

    sort_keys = [(r['group'], WDB.storage_name_sort_key(r), r['size'],
                  r.get('growth_7d'), r.get('waste'),
                  r.get('compacted_at') if r['is_db'] else None, r['path']) for r in rows]
    legend = ['group', 'name', 'size', '7d growth', 'reclaimable', 'last compacted', 'path']
    tab_size = UIgraph.Point(min(160, main_win_size.x - 4), max(5, main_win_size.y - pos.y - 2))
    tab_scope = ELEMENTS.create_table(
        win, screenState, main_scope, "disk_use",
        ELEMENTS.TableSource(table, rows, colors, sort_keys=sort_keys),
        ELEMENTS.TableLook(legend, [8, 30, None, None, None, None, None], cell_attrs=cell_attrs),
        pos, tab_size, keyboardState, ScopeActions.exit_scope)
    if tab_scope is screenState.activeScope and not data.get('storage_job'):
        selected = tab_scope.data.get('selected_key') or rows[tab_scope.cursor % len(rows)]
        screenState.footer_text += "| measure again=r "
        if selected['is_db']:
            screenState.footer_text += "| compact=c "
            if 'c' in keyboardState.keys:
                _storage_job(screenState, data, f"compacting {selected['name']}", _compact, selected['path'])
        if 'r' in keyboardState.keys:
            data['measure_again'] = True
            data['storage_loaded_at'] = 0


def flow_places(widths: list, pos: UIgraph.Point, max_x: int, gap: int = 2, row_height: int = 3) -> list:
    """The places of elements side by side (ui-rules 22): each on the right of the one before when
    it fits before max_x, else at the start of the next row. Returns a point per width"""
    places, x, y = [], pos.x, pos.y
    for w in widths:
        if x > pos.x and x + w > max_x:
            x, y = pos.x, y + row_height
        places.append(UIgraph.Point(x, y))
        x += w + gap
    return places


def _button_colors(screenState: ScreenState, tone: str, bg_name: str = 'background') -> dict:
    """Semantic button colors: 'ok' (green), 'warning' (yellow), 'danger' (red)."""
    bg = screenState.colors[bg_name]
    sel = screenState.colors['gray']
    if tone == 'danger':
        return dict(C_background=bg, C_button=screenState.colors['red'],
                    C_text=screenState.colors['white'], C_selection=sel)
    if tone == 'warning':
        return dict(C_background=bg, C_button=screenState.colors['yellow_bee'],
                    C_text=screenState.colors['background'], C_selection=sel)
    return dict(C_background=bg, C_button=screenState.colors['chia_green'],
                C_text=screenState.colors['white'], C_selection=sel)


def _button_tone(label: str) -> str:
    """Classify a button label into 'danger' (red), 'warning' (yellow), or 'ok' (green)."""
    low = (label or '').strip().lower()
    if low.startswith(('stop', 'uninstall', 'delete', 'clear')):
        return 'danger'
    if low.startswith(('restart', 'rescan')):
        return 'warning'
    return 'ok'


def _storage_policy_panel(win, screenState: ScreenState, main_scope: Scope, data: dict, pos: UIgraph.Point,
                          main_win_size: UIgraph.Point, keeps: dict, keep: str, keep_setting: str, days: int,
                          days_setting: str, delete_now_label, clear_except_label: str = None):
    """The keep policy of a storage screen, one group on a panel (ui-rules 22): 'keep' (a list
    button), 'after' for a policy by age (WDB.KEEPS_BY_AGE: 1 week, 1 month, 1 year) and 'delete now'
    (delete_now_label(keep, days) gives its label, None: the policy deletes nothing); side by side, the
    next row when the window is too narrow. Under the panel, outside it (another subject), optional
    clear_except_label ('clear_except' banner) and 'clear the whole DB' ('clear' banner) side by side.
    A choice is saved in its setting once the list is closed. Returns (keep, days, place under the
    clear row, draw): call draw() at the end of the screen, so an open list goes over the rest"""
    C_panel = screenState.colors["dark_green"]
    panel_delete_colors = _button_colors(screenState, 'danger', 'dark_green')
    clear_colors = _button_colors(screenState, 'danger', 'background')
    menu_colors = dict(C_button=screenState.colors['yellow_bee'], C_text=screenState.colors['background'])
    pos = pos + UIgraph.Point(0, 1)  # an empty line between the block above and the panel (rule 7)
    names, afters = list(keeps), list(WDB.KEEP_AFTERS)
    labels = [keeps[k] for k in names]
    after_labels = [WDB.KEEP_AFTERS[d] for d in afters]
    keep_w, after_w = max(map(len, labels)), max(map(len, after_labels))
    inner = pos + UIgraph.Point(2, 0)  # the buttons start 2 columns into the panel
    max_x = pos.x + main_win_size.x - 2 - 2

    # the choices first: they decide which buttons the panel has
    keep_menu = lambda only_init, p: ELEMENTS.create_button_menu(win, screenState, main_scope, 'keep', labels, p,
                                                                 only_init, value_width=keep_w, C_background=C_panel,
                                                                 **menu_colors)
    after_menu = lambda only_init, p: ELEMENTS.create_button_menu(win, screenState, main_scope, 'after', after_labels,
                                                                  p, only_init, value_width=after_w,
                                                                  C_background=C_panel, **menu_colors)
    keep_scope = keep_menu(True, inner)
    if not keep_scope.data.get('loaded'):  # the saved value, once
        keep_scope.data['loaded'] = True
        keep_scope.cursor = names.index(keep) if keep in names else 0
    chosen = names[keep_scope.cursor % len(names)]
    if keep_scope is not screenState.activeScope and chosen != keep:
        CONF.save_setting(keep_setting, chosen)
        data['storage_loaded_at'] = 0  # the count to delete changes
        keep = chosen
    by_age = keep in WDB.KEEPS_BY_AGE
    if by_age:  # the after list only for a policy by age: made, it can be selected
        after_scope = after_menu(True, inner)
        if not after_scope.data.get('loaded'):
            after_scope.data['loaded'] = True
            after_scope.cursor = afters.index(days) if days in afters else 0
        chosen_days = afters[after_scope.cursor % len(afters)]
        if after_scope is not screenState.activeScope and chosen_days != days:
            CONF.save_setting(days_setting, chosen_days)
            data['storage_loaded_at'] = 0
            days = chosen_days

    # the elements in their order, side by side
    items = [('keep', len('keep') + 2 + keep_w + 7)]
    if by_age:
        items.append(('after', len('after') + 2 + after_w + 7))
    buttons = []
    if not data.get('storage_job'):
        delete_now = delete_now_label(keep, days)
        if delete_now:
            buttons.append((delete_now, 'delete_now', panel_delete_colors))
    items += [(label, len(label) + 7 + 3) for label, _, _ in buttons]
    places = flow_places([w for _, w in items], inner, max_x)
    rows = (places[-1].y - pos.y) // 3 + 1

    # the panel as wide as its widest row of buttons, 2 columns on each side
    panel_width = max(p.x + w for p, (_, w) in zip(places, items)) + 2 - pos.x
    P_panel = UIgraph.addCustomColorTuple((screenState.colors["chia_green"], C_panel), screenState.cursesColors)
    for i in range(rows * 3):
        put_text(win, pos + UIgraph.Point(0, i), ' ' * panel_width, P_panel)
    place = dict(zip([name for name, _ in items], places))
    under = pos + UIgraph.Point(0, rows * 3 + 1)  # an empty line under the panel (rule 7)
    if not data.get('storage_job'):  # manual clears: outside the policy panel, side by side
        clear_btns = []
        if clear_except_label:
            clear_btns.append((clear_except_label, 'clear_except'))
        clear_btns.append(('clear the whole DB', 'clear'))
        c_places = flow_places([len(lbl) + 7 + 3 for lbl, _ in clear_btns], under, pos.x + main_win_size.x - 2)
        for (lbl, banner_name), cp in zip(clear_btns, c_places):
            buttons.append((lbl, banner_name, clear_colors))
            place[lbl] = cp
        under = UIgraph.Point(pos.x, c_places[-1].y + 4)
    for label, banner, colors in buttons:
        button = ELEMENTS.create_button(win, screenState, main_scope, label, place[label],
                                        custom_scope_function=ScopeActions.press_enter, button_type='execution',
                                        **colors)
        if button.data.get('pressed_enter'):
            button.data['pressed_enter'] = False
            data['storage_banner'] = banner
            banner_scope = ELEMENTS.confirm_banner_scope(screenState, main_scope, banner)
            banner_scope.cursor_x = 1  # cancel is selected when the banner opens
            screenState.activeScope = banner_scope

    def draw():
        if by_age:
            after_menu(False, place['after'])
        keep_menu(False, place['keep'])
    return keep, days, under, draw


def _storage_state(data: dict, state: list) -> list:
    """The job or the last action, at the end of the state of a storage screen"""
    if data.get('storage_job'):
        state.append(['job', f"{data['storage_job']}..."])
    elif data.get('storage_message'):
        state.append(['last action', data['storage_message']])
    return state


def _space_state(space: dict) -> list:
    return [['file', UTILS.human_bytes(space['file_size'] + space.get('wal_size', 0))],
            ['reclaimable', f"{UTILS.human_bytes(space['waste'])} ({space['waste_share']:.0%})"
             if 'waste' in space else 'measuring...']]


def _storage_with_space(stats: dict, path, show) -> dict:
    """The stats of a storage screen with the space of its DB: shown before the reclaimable part is measured"""
    space = WDB.db_space(path, deep=False)
    space = {'file_size': space['file_size'], 'wal_size': space['wal_size']}
    if WDB.db_waste(path, measure=False) is None:
        show(dict(stats, space=space))
    waste, share = WDB.db_waste(path)
    return dict(stats, space=dict(space, waste=waste, waste_share=share))


def _sb_storage_load(show):
    conn = sqlite3.connect(DB_SB, timeout=SQL_TIMEOUT)
    try:
        stats = WDB.sb_storage_stats(conn, WDB.sb_keep_days())
    finally:
        conn.close()
    return _storage_with_space(stats, DB_SB, show)


def _sb_delete(kind, days):
    conn = sqlite3.connect(DB_SB, timeout=SQL_TIMEOUT)
    try:
        n = WDB.delete_spend_bundles(conn, kind, keep_days=days)
    finally:
        conn.close()
    before, after = WDB.compact_db(DB_SB)
    what = "the whole DB" if kind == 'all' else WDB.keep_label(WDB.SB_KEEPS, kind, days)
    return (f"{n:,} spend bundles deleted ({what}), the file "
            f"{UTILS.human_bytes(before)} -> {UTILS.human_bytes(after)}")


def screen_storage_spend_bundles(stdscr, keyboardState, screenState: ScreenState,
                                 fullNodeState: FullNodeState, figlet=False):
    """The spend bundle DB, like the Splash offers DB: the bundles by status, its keep policy (a
    setting, applied by the daily maintenance) and the delete by that policy now; at the bottom the
    clear of the whole DB. A watched bundle is never deleted: only taking it out of watch later does"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update_2d()
    win, main_win_size, pos = screen_win(stdscr, screenState, "spend bundles DB")
    data = main_scope.data
    screenState.help_notes.append("the mempool recorder saves every bundle it sees: pending, then confirmed, or never "
                                  "confirmed (conflict, replaced, expired); trimmed: only what the views need is kept")
    screenState.help_notes.append("keep: what the daily maintenance of the service deletes, by first seen; a watched "
                                  "bundle (watch later) is never deleted")

    _storage_load(screenState, data, "reading the spend bundle DB", _sb_storage_load, every=30)
    stats = data.get('storage')
    state = []  # a table of one row (rule 20)
    if data.get('storage_error'):
        state.append(['error', data['storage_error']])
    elif stats is None:
        state.append(['spend bundles DB', 'loading...'])
    else:
        state.append(['bundles', f"{stats['full'] + stats['trimmed']:,}"])
        state += [[s, f"{stats['by_status'].get(s, 0):,}"] for s in WDB.SB_STATUSES]
        state += [['full', f"{stats['full']:,}"], ['trimmed', f"{stats['trimmed']:,}"],
                  ['watched', f"{stats['watched']:,}"]]
        state += _space_state(stats['space'])
    pos = state_row(win, screenState, keyboardState, main_scope, "sb_storage_state", _storage_state(data, state),
                    pos, main_win_size)
    if stats is None or data.get('storage_error'):
        return

    keep, days, pos, draw_menus = _storage_policy_panel(
        win, screenState, main_scope, data, pos, main_win_size, WDB.SB_KEEPS, WDB.sb_keep(), CONF.SB_KEEP,
        WDB.sb_keep_days(), CONF.SB_KEEP_AFTER,
        lambda k, d: f"delete now: {stats['deletes'][k]['bundles']:,} bundles" if k in stats['deletes'] else None,
        clear_except_label='clear except watch later')
    policy_text = WDB.keep_label(WDB.SB_KEEPS, keep, days)
    pos = _service_note(
        win, screenState, pos, main_win_size,
        f"policy: {policy_text} (daily maintenance) | watch later bundles are kept by policy & clear except "
        "watch later; clear the whole DB deletes them too.")
    draw_menus()  # last: an open list goes over the rest

    banner = data.get('storage_banner')
    kind = keep if banner == 'delete_now' else ('except_watchlist' if banner == 'clear_except' else 'all')
    if banner in ('delete_now', 'clear_except', 'clear') and kind in stats['deletes']:
        count = stats['deletes'][kind]
        if kind == 'all':
            lines = [f"Delete ALL {count['bundles']:,} spend bundles (including {stats['watched']:,} watched)?",
                     f"Their {count['spends']:,} spends go too, then the file is compacted.",
                     "WARNING: watch later bundles are also deleted."]
            what = "clear the whole DB"
        elif kind == 'except_watchlist':
            lines = [f"Delete {count['bundles']:,} spend bundles (clear except watch later)?",
                     f"Their {count['spends']:,} spends go too, then the file is compacted.",
                     f"The watched bundles ({stats['watched']:,}) are kept."]
            what = "clear except watch later"
        else:
            what = WDB.keep_label(WDB.SB_KEEPS, kind, days)
            lines = [f"Delete {count['bundles']:,} spend bundles ({what})?",
                     f"Their {count['spends']:,} spends go too, then the file is compacted.",
                     f"The watched bundles ({stats['watched']:,}) are kept."]
        if ELEMENTS.create_confirm_banner(win, screenState, main_scope, banner, lines, 'delete them'):
            data['storage_banner'] = None
            _storage_job(screenState, data, f"deleting the spend bundles: {what}", _sb_delete, kind, days)


def _splash_storage_load(show):
    keep = CONF.load_setting(CONF.SPLASH_OFFERS_KEEP, 'everything')
    conn = WDB.splash_connection()
    try:
        stats = WDB.splash_storage_stats(conn, keep, WDB.splash_keep_days())
    finally:
        conn.close()
    return _storage_with_space(stats, CONF.DB_SPLASH, show)


def _splash_delete(keep, days):
    conn = WDB.splash_connection()
    try:
        n = WDB.delete_splash_offers(conn, keep, days=days)
    finally:
        conn.close()
    before, after = WDB.compact_db(CONF.DB_SPLASH)
    what = "the whole DB" if keep == 'all' else WDB.keep_label(WDB.SPLASH_KEEPS, keep, days)
    return (f"{n:,} offers deleted ({what}), the file "
            f"{UTILS.human_bytes(before)} -> {UTILS.human_bytes(after)}")


def screen_storage_splash_offers(stdscr, keyboardState, screenState: ScreenState,
                                 fullNodeState: FullNodeState, figlet=False):
    """The Splash offers DB: the offers by status (the service checks them at each block), its
    keep policy (a setting, applied by the daily maintenance) and the delete by that policy now"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update_2d()
    win, main_win_size, pos = screen_win(stdscr, screenState, "Splash offers DB")
    data = main_scope.data
    screenState.help_notes.append(f"the service reads every new offer and checks it at each block: {SPLASH_STATUS_NOTE}")
    screenState.help_notes.append("keep: what the daily maintenance of the service deletes; delete the ended offers: "
                                  "taken, cancelled, closed, expired by when they ended, unreadable by when they were "
                                  "last seen; after: 1 week, 1 month or 1 year")

    _storage_load(screenState, data, "reading the Splash offers DB", _splash_storage_load, every=10)
    stats = data.get('storage')
    state = []  # a table of one row (rule 20)
    if data.get('storage_error'):
        state.append(['error', data['storage_error']])
    elif stats is None:
        state.append(['Splash offers DB', 'loading...'])
    else:
        state.append(['offers', f"{stats['total']:,}"])
        state.append(['watched', f"{stats.get('watched', 0):,}"])
        state += [[s, f"{stats['by_status'].get(s, 0):,}"] for s in WDB.SPLASH_STATUSES + ('unchecked',)]
        state += _space_state(stats['space'])
    pos = state_row(win, screenState, keyboardState, main_scope, "splash_offers_state", _storage_state(data, state),
                    pos, main_win_size)
    if stats is None or data.get('storage_error'):
        return

    keep, days, pos, draw_menus = _storage_policy_panel(
        win, screenState, main_scope, data, pos, main_win_size, WDB.SPLASH_KEEPS,
        CONF.load_setting(CONF.SPLASH_OFFERS_KEEP, 'everything'), CONF.SPLASH_OFFERS_KEEP,
        WDB.splash_keep_days(), CONF.SPLASH_OFFERS_KEEP_AFTER,
        lambda k, d: f"delete now: {stats['to_delete']:,} offers" if k != 'everything' else None,
        clear_except_label='clear except watchlist')
    policy_text = WDB.keep_label(WDB.SPLASH_KEEPS, keep, days)
    pos = _service_note(
        win, screenState, pos, main_win_size,
        f"policy: {policy_text} (daily maintenance) | active & watched offers are kept by policy; "
        "clear except watchlist keeps watched only; clear the whole DB deletes all.")
    draw_menus()  # last: an open list goes over the rest

    banner = data.get('storage_banner')
    if banner == 'delete_now' and keep != 'everything':
        what = WDB.keep_label(WDB.SPLASH_KEEPS, keep, days)
        lines = [f"Delete {stats['to_delete']:,} Splash offers?",
                 f"The policy: {what}. Watched offers ({stats.get('watched', 0):,}) are kept. Then the file is compacted."]
        if ELEMENTS.create_confirm_banner(win, screenState, main_scope, banner, lines, 'delete them'):
            data['storage_banner'] = None
            _storage_job(screenState, data, f"deleting the Splash offers: {what}", _splash_delete, keep, days)
    elif banner == 'clear_except':
        lines = [f"Delete {stats.get('except_watchlist', 0):,} Splash offers (clear except watchlist)?",
                 f"Watched offers ({stats.get('watched', 0):,}) are kept. Then the file is compacted."]
        if ELEMENTS.create_confirm_banner(win, screenState, main_scope, banner, lines, 'delete them'):
            data['storage_banner'] = None
            _storage_job(screenState, data, "clearing non-watched Splash offers", _splash_delete, 'except_watchlist', days)
    elif banner == 'clear':
        lines = [f"Delete all the {stats['total']:,} Splash offers?",
                 "The active and watched ones too. Then the file is compacted."]
        if ELEMENTS.create_confirm_banner(win, screenState, main_scope, banner, lines, 'delete them'):
            data['storage_banner'] = None
            _storage_job(screenState, data, "clearing the Splash offers DB", _splash_delete, 'all', days)


def hinted_tab_of(puzzle_type) -> str:
    """The hinted tab of a catalog type id: CAT, NFT, else OTHER (also not classified yet)"""
    return next((tab for tab, types in HINTED_TAB_TYPES.items() if puzzle_type in types), 'OTHER')


def hinted_rows_by_tab(address_loaders: AddressLoaders) -> dict:
    """{'CAT': [...], 'NFT': [...], 'OTHER': [...]}: a dict per hinted puzzle hash, with what the
    tables and the redirect banner show. Without hinted_show_spent, only the ones with unspent
    coins (what the address holds now)"""
    with address_loaders.lock:
        groups = address_loaders.hinted_groups or []
        types = dict(address_loaders.hinted_types)
        show_spent = address_loaders.hinted_show_spent
        classes = dict(address_loaders.hinted_classes)
    rows = {'CAT': [], 'NFT': [], 'OTHER': []}
    generation, deadline = PUZ.catalog_generation(), time.perf_counter() + HINTED_LABELS_FRAME_BUDGET
    for g in hinted_shown(groups, show_spent):
        hinted = types.get(g['puzzle_hash'])
        c = {'puzzle_type': None, 'label': None}
        if hinted is not None:
            # the type and label with the catalog of now (the loader computed them): the ones a
            # catalog change made stale again here, a few a frame; till then the old one
            cached = classes.get(g['puzzle_hash'])
            if (cached is None or cached[0] != generation or cached[1] != hinted) and time.perf_counter() < deadline:
                c = hinted_class(address_loaders, g['puzzle_hash'], hinted)
            elif cached is not None:
                c = cached[2]
        puzzle_type = c['puzzle_type']
        metadata, verified = (hinted.metadata, hinted.verified) if hinted else (None, False)
        tab = hinted_tab_of(puzzle_type)
        if tab == 'OTHER':
            label = c['label'] or '?'
        else:
            label = f"{PUZ.value_label('puzzle_type', puzzle_type)} {short_hex(metadata) if metadata else '?'}"
        rows[tab].append(dict(g, puzzle_type=puzzle_type, metadata=metadata, classified=hinted is not None,
                              of_parent=bool(hinted and hinted.of_parent), verified=verified, label=label))
    return rows


def hinted_table(win, screenState: ScreenState, keyboardState: KeyboardState, main_scope: Scope,
                 address_loaders: AddressLoaders, address: str, name, tab: str,
                 pos: UIgraph.Point, size: UIgraph.Point):
    """A hinted tab of the address viewer: CAT (one row per tail), NFT (one row per NFT), OTHER.
    Enter opens the address viewer of the row's puzzle hash (scopeAction_hinted_address)"""
    with address_loaders.lock:
        loading = address_loaders.hinted_groups is None
    if loading:
        put_text(win, pos + UIgraph.Point(1, 1), "reading the hinted coins...", screenState.colorPairs["body"], True)
        return

    rows = hinted_rows_by_tab(address_loaders)[tab]
    # what the redirect needs, by the row key
    main_scope.data['hinted_rows'] = {
        r['puzzle_hash'].hex(): {'address': address, 'name': name, 'puzzle_type': r['puzzle_type'],
                                 'label': r['label']}
        for tab_rows in hinted_rows_by_tab(address_loaders).values() for r in tab_rows}

    def last(r):
        return f"{r['last_height']:,}"

    match tab:
        case 'CAT':
            # the names from CATNAME (read once: a few thousand rows of the wallet DB)
            if 'cat_names' not in main_scope.data:
                main_scope.data['cat_names'] = CATNAME.load_cat_names()
            cat_names = main_scope.data['cat_names']

            def known(r):
                return cat_names.get(bytes(r['metadata']).hex()) if r['metadata'] else None

            # 1 CAT = 1000 mojos
            legend = ['ticker', 'name', 'amount', 'asset id', 'coins', 'unspent', 'hint', 'name check',
                      'last height']
            table = []
            for r in rows:
                c = known(r)
                table.append([
                    (c['ticker'] or '-') if c else '?', (c['name'] or '-') if c else 'unknown CAT',
                    f"{r['unspent_amount'] / 1000:,.3f}",
                    bytes(r['metadata']).hex() if r['metadata'] else '?', f"{r['coins']:,}", f"{r['unspent']:,}",
                    'checked' if r['verified'] else 'not checked',
                    ('checked' if c['checked'] else 'not checked') + (', shared ticker' if c['shared_ticker'] else '')
                    if c else 'no source', last(r)])
            # the asset id: the table cuts it, whole when all the columns fit (ui rule 16)
            column_widths = [10, 20, None, None, None, None, None, None, None]
        case 'NFT':
            legend = ['launcher', 'held', 'coins', 'last height']
            table = [['0x' + bytes(r['metadata']).hex() if r['metadata'] else '?', 'yes' if r['unspent'] else 'no',
                      f"{r['coins']:,}", last(r)] for r in rows]
            column_widths = None  # the launcher id whole: the table cuts it (ui rule 16)
        case _:
            legend = ['label', 'coins', 'unspent', 'mojos', 'last height']
            table = [[r['label'] if r['classified'] else '?', f"{r['coins']:,}", f"{r['unspent']:,}",
                      f"{r['unspent_amount']:,}", last(r)] for r in rows]
            column_widths = [25, None, None, None, None]
    keys = [r['puzzle_hash'].hex() for r in rows]

    # a CAT whose hint was not checked (or not true) in gray: anyone can hint a coin to any address
    colors = fresh_table_colors(table)
    for i, r in enumerate(rows):
        if tab == 'CAT' and not r['verified']:
            colors[i] = [screenState.colors["gray"]] * len(legend)

    tab_name = f"hinted_{tab.lower()}"
    full_name = f"{main_scope.id}_{tab_name}"
    if full_name in screenState.scopes:
        # the columns are sized on the rows: again when they change
        tab_scope = screenState.scopes[full_name]
        shape = (len(table), tuple(tuple(row) for row in table))
        if tab_scope.data.get('rows_shape') != shape:
            tab_scope.data['rows_shape'] = shape
            tab_scope.data['column_sizes'] = tab_scope.data['cached_data_table'] = None
    ELEMENTS.create_tab(win, screenState, main_scope, tab_name, table, keys, colors, False, pos, size,
                        keyboardState, scopeAction_hinted_address, False, False, legend, column_widths,
                        no_cache=True)


COIN_TABS = ('INBOUND', 'OUTBOUND', 'PUZZLE')  # s and t hide coins
HINTED_TABS = ('CAT', 'NFT', 'OTHER')


def address_viewer_tabs(address_loaders: AddressLoaders) -> list:
    """The tabs of the address viewer: DETAILS for a singleton or a CAT, LINEAGE for a singleton"""
    with address_loaders.lock:
        family = (address_loaders.facts or {}).get('family')
    extra = {'SINGLETON': ['DETAILS', 'LINEAGE'], 'CAT': ['DETAILS']}.get(family, [])
    return list(COIN_TABS) + extra + list(HINTED_TABS)


def screen_address_viewer(stdscr, keyboardState: KeyboardState, screenState: ScreenState, fullNodeState: FullNodeState, figlet=False):

    height = screenState.screen_size.y
    width = screenState.screen_size.x

    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    #main_scope.update_2d()
    cursor = main_scope.cursor
    main_scope.update()
    if len(main_scope.sub_scopes) < 2:  # a tab with no table yet (PUZZLE not read): only the state
        main_scope.cursor = cursor      # table, the selection goes back to the tab's table after it

    # sub win
    add_viewer = createFullSubWin(stdscr, screenState, height, width)
    add_viewer.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))

    # add loaders
    address_loaders: AddressLoaders = main_scope.data['address_loaders']


    # subscribe once 
    def update_address_loaders():
        # update only the current address_loader without triggering the cache update
        logging(debug_logger, "DEBUG", f"reoloading the chunk for {address_loaders.puzzle_hash}")
        _start_screen_thread(screenState, "re-loading loaders", load_the_loaders, screenState,
                             address_loaders, kwargs={'uncurry_puzzle': False})

    #logging(debug_logger, "DEBUG", f"FUN ID {id(update_address_loaders)}")

    # after the cache updater wrote the new blocks, so the reload sees them
    screenState.cache_updater.after_sync[f'update_loaders_{address_loaders.puzzle_hash}'] = update_address_loaders

    # the hinted puzzle hashes: read from the node DB when the screen opens, then on every new block
    if 'hinted_loaded' not in main_scope.data:
        main_scope.data['hinted_loaded'] = True
        start_hinted_groups_load(screenState, address_loaders)
    screenState.cache_updater.after_sync[f'update_hinted_{address_loaders.puzzle_hash}'] = \
        lambda: start_hinted_groups_load(screenState, address_loaders)

    # a singleton or a CAT: read when the screen opens, then on every new block (a singleton goes on)
    if 'facts_loaded' not in main_scope.data:
        main_scope.data['facts_loaded'] = True
        start_facts_load(screenState, address_loaders, main_scope.data.get('launcher_id'))
    screenState.cache_updater.after_sync[f'update_facts_{address_loaders.puzzle_hash}'] = \
        lambda: start_facts_load(screenState, address_loaders)

    # the addresses its coins are hinted to: read when the screen opens, then on every new block
    if 'hints' not in main_scope.data:
        main_scope.data['hints'] = None
        start_hint_addresses_load(screenState, main_scope, address_loaders.puzzle_hash)
    screenState.cache_updater.after_sync[f'update_hint_addresses_{address_loaders.puzzle_hash}'] = \
        lambda: start_hint_addresses_load(screenState, main_scope, address_loaders.puzzle_hash)

    # the tabs: the coins, the puzzle, DETAILS for a singleton or a CAT, LINEAGE for a singleton,
    # then the coins hinted to the address. A tab that comes when the details are read keeps the
    # selected one where it is
    tab_ids = address_viewer_tabs(address_loaders)
    previous = main_scope.data.get('tab_ids')
    if previous is not None and previous != tab_ids:
        selected = previous[main_scope.cursor_x % len(previous)]
        main_scope.cursor_x = tab_ids.index(selected) if selected in tab_ids else 0
    main_scope.data['tab_ids'] = tab_ids
    if main_scope.data.get('open_tab') in tab_ids:  # an NFT or DID id searched: on its DETAILS
        main_scope.cursor_x = tab_ids.index(main_scope.data.pop('open_tab'))
    tab = tab_ids[main_scope.cursor_x % len(tab_ids)]

    # footer
    screenState.footer_text += "| save_to_watchlist=w "
    if tab in HINTED_TABS:
        screenState.footer_text += f"| show spent=s ({str(address_loaders.hinted_show_spent).upper()}) "
    elif tab in COIN_TABS:
        screenState.footer_text += f"| remove_spent_coins=s ({str(address_loaders.remove_spent_coins).upper()}), remove_self_txs=t ({str(address_loaders.remove_self_transactions).upper()})"
    if tab == 'OUTBOUND':
        screenState.footer_text += f" | show_sibling_coins ({str(address_loaders.show_phantom_coin_outputs).upper()})"

    ### keyboard
    ### create a virtual fun and the add it to this and to the tab scope

    toggle_coin_keys = 'toggle_keys'
    #if toggle_coin_keys not in main_scope.custom_keyboard_exec:

    def toggle_coin_visibility(address_loaders: AddressLoaders, tab_sel: str):
        def custom_keyboard_execution(screenState: TYPES.ScreenState, keyboardState: TYPES.KeyboardState,
                                      active_scope: TYPES.Scope):

            if tab_sel in HINTED_TABS:
                # the hinted tabs: s shows also the puzzle hashes with no unspent coin
                if 's' in keyboardState.keys:
                    with address_loaders.lock:
                        address_loaders.hinted_show_spent = not address_loaders.hinted_show_spent
                    start_hinted_groups_load(screenState, address_loaders)  # the ones shown now, not read yet
                return
            if tab_sel not in COIN_TABS:
                return

            inbound_first = tab_sel != 'OUTBOUND'

            # TODO: add update order according to inbound outbound
            if 's' in keyboardState.keys:
                with address_loaders.lock:
                    address_loaders.remove_spent_coins = not address_loaders.remove_spent_coins
                _start_screen_thread(screenState, "re-loading address", load_the_loaders,
                                     screenState, address_loaders, inbound_first, True, False)

            if 't' in keyboardState.keys:
                with address_loaders.lock:
                    address_loaders.remove_self_transactions = not address_loaders.remove_self_transactions
                _start_screen_thread(screenState, "re-loading address", load_the_loaders,
                                     screenState, address_loaders, inbound_first, True, False)

            if 'i' in keyboardState.keys and tab_sel == 'OUTBOUND':
                with address_loaders.lock:
                    address_loaders.show_phantom_coin_outputs = not address_loaders.show_phantom_coin_outputs
                _start_screen_thread(screenState, "re-loading address", load_the_loaders, screenState,
                                     address_loaders, inbound_first, True, False)


        return custom_keyboard_execution

    # TODO: find a way to pass tab_selected without redefining every time the toggle?
    toggle_coin_keyboard = toggle_coin_visibility(address_loaders, tab)
    main_scope.custom_keyboard_exec[toggle_coin_keys] = toggle_coin_keyboard

    toggle_coin_keyboard = main_scope.custom_keyboard_exec[toggle_coin_keys]

    # colors
    C_background = screenState.colors["background"]
    P_text = screenState.colorPairs["body"]
    P_error = screenState.colorPairs["error_white"]
    P_title = screenState.colorPairs["title"]
    P_title_selected = screenState.colorPairs["xch"]
    P_tab_soft = screenState.colorPairs["tab_soft"]

    main_win_size = add_viewer.getmaxyx()
    main_win_size = UIgraph.Point(main_win_size[1], main_win_size[0])
    pos_orig = UIgraph.Point(1, 1)
    max_x = main_win_size.x - 2

    address = encode_puzzle_hash(address_loaders.puzzle_hash, CONF.ADD_PREFIX)
    name = None
    path = CONF.USER_ADDX_WATCHLIST
    if path.exists():
        for entry in WDB.load_csv_no_comments(path):
            if len(entry) > 1 and (str(address_loaders.puzzle_hash) == entry[0] or address == entry[0]):
                name = entry[1]
                break

    ##### title (rule 1): the watchlist name or "address", then the address and the puzzle type in
    # boxes like the title's, on its row when they fit: the type from a spent coin of the address
    # (or the hinted group it was opened from); none spent yet, it cannot be known
    title = name or "address"
    with address_loaders.lock:
        puzzle_type = address_loaders.layered_puzzle_type
        total_coins = address_loaders.total_coin_count
        unspent_coins = address_loaders.unspent_coin_count
        singleton_type = ((address_loaders.facts or {}).get('state') or {}).get('puzzle_type')
        fingerprint = address_loaders.layered_puzzle_fingerprint
        puzzle_rpc = address_loaders.puzzle_and_sol_rpc
    if puzzle_type == 'No data' and singleton_type:  # a singleton not spent here: from its last spend
        puzzle_type = PUZ.value_label('puzzle_type', singleton_type)
    if puzzle_type == 'No data':  # '...' while the counts or the puzzle of a spent coin load
        puzzle_type = 'no spent coin' if 0 <= total_coins == unspent_coins else '...'
    type_tag = f"type {puzzle_type}"
    # held by (glossary): a box after the type, 'in vault' or 'pool contract'; custody: what a spend needs.
    # Both from the puzzle of the spent coin (custody walks it), read once per fingerprint
    if fingerprint is not None and main_scope.data.get('held_by_of') != fingerprint:
        main_scope.data['held_by_of'] = fingerprint
        try:
            program = PyProgram.fromhex(puzzle_rpc['puzzle_reveal']) if puzzle_rpc else None
            c = PUZ.classify_fingerprint(fingerprint, program)
            main_scope.data['held_by'] = c['held_by'][0]
            main_scope.data['custody'] = PUZ.value_label('custody', c['custody'][0]) or 'not known'
        except Exception as e:
            logging(debug_logger, "DEBUG", f"address viewer: custody of {fingerprint}: {e}")
            main_scope.data['held_by'] = None
            main_scope.data['custody'] = 'not known'
    if fingerprint is not None:
        custody = main_scope.data.get('custody')
    else:  # no spent coin: no puzzle to read it from
        custody = 'no spent coin' if puzzle_type == 'no spent coin' else '...'
    held_by = main_scope.data.get('held_by') if fingerprint is not None else None
    held_tag = {'VAULT': 'in vault', 'POOL': 'pool contract'}.get(held_by)

    def title_box(x, y, text, kind=None):
        """The title (kind None), or a box beside it in the color of its kind (ELEMENTS.create_tag);
        returns where the next one goes"""
        if kind is not None:
            return ELEMENTS.create_tag(add_viewer, screenState, x, y, text, kind)
        ELEMENTS.create_text_double_space(add_viewer, screenState, UIgraph.Point(x, y), text,
                                          P_title_selected, C_background, 3, True)
        return x + len(text) + 2 + 2

    # hinted: a coin of it is hinted to another address (or it was opened from a hinted group)
    with screenState.lock:
        hints = main_scope.data.get('hints') or {'addresses': [], 'done': False}
    hint_addresses = hints['addresses'] or ([main_scope.data['hinted_from']['address']]
                                            if main_scope.data.get('hinted_from') is not None else [])

    def tag_boxes(x, y):
        """the type (gray while not known), who holds it (in vault, pool contract), the hinted flag"""
        x = title_box(x, y, type_tag, 'not known' if puzzle_type in ('no spent coin', '...') else 'type')
        if held_tag:
            x = title_box(x, y, held_tag, 'held by')
        if hint_addresses:
            title_box(x, y, 'hinted', 'flag')

    tags_len = len(type_tag) + 2 + (len(held_tag) + 4 if held_tag else 0) + (len('hinted') + 4 if hint_addresses else 0)
    pos = pos_orig + UIgraph.Point(0, 4)
    address_x = title_box(pos_orig.x, pos_orig.y, title)
    if address_x + len(address) + 4 + tags_len <= max_x:
        tag_boxes(title_box(address_x, pos_orig.y, address, 'value'), pos_orig.y)
    else:  # the address in its box on its own row, the type and the flag after the title
        tag_boxes(address_x, pos_orig.y)
        title_box(pos_orig.x, pos.y, address, 'value')
        pos += UIgraph.Point(0, 4)

    ##### state (rule 20): the balance, the coins and the hinted coins (unspent, total), the custody, the puzzle
    # hash and the address, the addresses it is hinted to; the columns spread on the width
    def count(value):
        return '...' if value is None or value < 0 else f"{value:,}"
    hinted_from = main_scope.data.get('hinted_from')
    if address_loaders.balance < 0:
        balance = '...'
    elif hinted_from is not None and hinted_tab_of(hinted_from['puzzle_type']) == 'CAT':
        balance = f"{address_loaders.balance / 1000:,.3f} CAT"  # 1 CAT = 1000 mojos
    else:
        balance = UTILS.human_amount(address_loaders.balance).strip()  # rule 18
    # the hinted counts from the hinted groups, so they match the tabs (the cached ones are
    # from the cache build, and count also the coins the address hints to itself)
    with address_loaders.lock:
        groups = address_loaders.hinted_groups
    hinted_unspent = None if groups is None else sum(g['unspent'] for g in groups)
    hinted_total = None if groups is None else sum(g['coins'] for g in groups)

    state = [['balance', balance],
             ['unspent coins', count(address_loaders.unspent_coin_count)],
             ['total coins', count(address_loaders.total_coin_count)],
             ['unspent hinted', count(hinted_unspent)],
             ['total hinted', count(hinted_total)],
             ['custody', custody],
             ['puzzle hash', f"0x{bytes(address_loaders.puzzle_hash).hex()}"],
             ['address', address]]
    if hint_addresses:  # all of them, '...' while the others are read
        text = ', '.join(hint_addresses) + ('' if hints['done'] else ' ...')
        state.append([f"hinted to ({len(hint_addresses)})" if len(hint_addresses) > 1 else 'hinted to', text])
    # the values that do not fit are cut (the ids in the middle): the cell copies them whole
    pos = state_row(add_viewer, screenState, keyboardState, main_scope, 'address_state', state, pos, main_win_size,
                    spread=True)
    if not main_scope.data.get('opened') and len(main_scope.sub_scopes) > 1:
        main_scope.data['opened'] = True  # it opens on the tab, under the state
        main_scope.cursor = 1

    # copy the address while no element is entered (the tables copy their cell with y)
    if screenState.activeScope is main_scope:
        screenState.footer_text += "| copy address=y "
        if keyboardState.yank:
            PLAT.write_clipboard(address)
            screenState.roto_clipboard.appendleft(address)

    pos_tab_title = pos
    pos += UIgraph.Point(0, 2)
    max_y = main_win_size.y - pos.y - 2

    def coin_record_key_parser(dataTable):
        # coin_id is at index 4 in both inbound/outbound formats
        keys = [row[4] for row in dataTable]
        return dataTable, keys

    match tab:
        ### INBOUND coins ###
        case 'INBOUND':
            tab_size = UIgraph.Point(80, max_y)

            data_loader: WDB.DataChunkLoader = main_scope.data['address_loaders'].address_loader
            #loader_legend = ["confirmed_index", "spent_index", "from_add", "coin_parent", "amount", "timestamp", "parent add"]
            # TODO: coin_id is in reality the coin_parent_id -> change when createing the cache db
            loader_legend = ["confirmed_index", "spent_index", "from", "amount", "coin_id", "coin_parent_id", "timestamp"]
            column_widths = None  # the ids whole: the table cuts them (ui rule 16)
            formatters = [None, None, None, UTILS.human_amount, None, None, None]
            inbound_scope = ELEMENTS.create_tab(add_viewer,
                                                screenState,
                                                main_scope,
                                                "puzzle_hash_viewer",
                                                None,
                                                None,
                                                None,
                                                False,
                                                pos,
                                                tab_size,
                                                keyboardState,
                                                ScopeActions.open_coin_record,
                                                False,
                                                False,
                                                loader_legend,
                                                column_widths,
                                                formatters,
                                                data_loader,
                                                chunk_data_parser=coin_record_key_parser)

            if toggle_coin_keys not in inbound_scope.custom_keyboard_exec:
                inbound_scope.custom_keyboard_exec[toggle_coin_keys] = toggle_coin_keyboard

        ### OUTBOUND coins ###
        case 'OUTBOUND':
            tab_size = UIgraph.Point(80, max_y)

            data_loader: WDB.DataChunkLoader = main_scope.data['address_loaders'].address_loader_outbound
                           #["confirmed_index", "spent_index",  "puzzle_hash", "coin_parent", "amount", "timestamp"]
            loader_legend = ["confirmed_index", "spent_index", "to", "amount", "coin_id", "coin_parent_id", "timestamp"]
            column_widths = None  # the ids whole: the table cuts them (ui rule 16)
            formatters = [None, None, None, UTILS.human_amount, None, None, None]
            outbound_scope = ELEMENTS.create_tab(add_viewer,
                                                  screenState,
                                                  main_scope,
                                                  "puzzle_hash_outbound_viewer",
                                                  None,
                                                  None,
                                                  None,
                                                  False,
                                                  pos,
                                                  tab_size,
                                                  keyboardState,
                                                  ScopeActions.open_coin_record,
                                                  False,
                                                  False,
                                                  loader_legend,
                                                  column_widths,
                                                  formatters,
                                                  data_loader,
                                                  chunk_data_parser=coin_record_key_parser)

            if toggle_coin_keys not in outbound_scope.custom_keyboard_exec:
                outbound_scope.custom_keyboard_exec[toggle_coin_keys] = toggle_coin_keyboard

    ### puzzle ###
        case 'PUZZLE':
            #text = "puzzle composition: "
            #pos += UIgraph.Point(0,2)
            #ELEMENTS.create_text(add_viewer, pos, text, P_text, True)
            #pos += UIgraph.Point(0,2)


            address_loaders: AddressLoaders = main_scope.data['address_loaders']
            with address_loaders.lock:
                puz_and_sol = address_loaders.puzzle_and_sol_rpc
                puzzle_disassembled = address_loaders.puzzle_disassembled
                unrolled_puzzles = address_loaders.unrolled_puzzles
                layered_puzzle_type = address_loaders.layered_puzzle_type
                layered_puzzle_name = address_loaders.layered_puzzle_name
                layered_puzzle_fingerprint = address_loaders.layered_puzzle_fingerprint

            if unrolled_puzzles is None:
                # no spent coins
                pos += UIgraph.Point(0,2)
                text = "no spent coins founded"
                ELEMENTS.create_text(add_viewer, pos, text, P_text, True)

            else:
                labels = []
                data = []

                labels.append('LAYERED_PUZZLE')
                data.append('')

                labels.append('-puzzle_type')
                data.append(layered_puzzle_type)
                labels.append('-puzzle_name')
                data.append(layered_puzzle_name)


                labels.append('-sub_puzzle_list')
                data.append('')
                for n, puz in enumerate(unrolled_puzzles):
                    value = f"({n}) {puz['puzz_name']}"
                    if n == 0:
                        data[-1] = value
                    else:
                        labels.append('')
                        data.append(value)

                labels.append('-clvm')
                if puz_and_sol:
                    data.append(puz_and_sol['puzzle_reveal'])
                else:
                    data.append(None)
                labels.append('-disassembled_clvm')
                data.append(puzzle_disassembled)

                lev = 0
                labels.append('')
                data.append('')
                labels.append('UNCURRIED_PUZZLEs')
                data.append('')

                # formattin unrolled puzzles
                for puz in unrolled_puzzles:
                    labels.append('-sub_puzzle_name')
                    data.append(puz['puzz_name'])

                    labels.append('--path:')
                    data.append(puz['path'])

                    labels.append('--puzzle_disassembled')
                    data.append(puz['disassembly'])

                    labels.append('--args:')
                    data.append('')
                    # args
                    for n, arg in enumerate(puz['args']):
                        value = f"<...>(R, {n}) | {arg} "
                        if n == 0:
                            data[-1] = value
                        else:
                            labels.append('')
                            data.append(value)

                    labels.append('')
                    data.append('')



                # the type and the name open the puzzle view, when the puzzle is in the catalog (rule 17)
                puzzle_link = None
                if layered_puzzle_fingerprint and SCAN.CATALOG.get(layered_puzzle_fingerprint) is not None:
                    puzzle_link = ('puzzle', layered_puzzle_fingerprint)
                links = [puzzle_link if label in ('-puzzle_type', '-puzzle_name') else None for label in labels]

                max_y = main_win_size.y - pos.y - 3
                tab_size = UIgraph.Point(80, max_y)

                link_footer(screenState, f"{main_scope.id}_puzzle_data", links)
                ELEMENTS.create_table(add_viewer, screenState, main_scope, "puzzle_data",
                                      ELEMENTS.TableSource([labels, data], links, transpose=True),
                                      ELEMENTS.TableLook(['property', 'value'], cell_attrs=link_cell_attrs(links)),
                                      pos, tab_size, keyboardState, open_link)

        ### a singleton or a CAT: what its puzzle and its lineage say ###
        case 'DETAILS':
            labels, values, links = details_rows(address_loaders)
            link_footer(screenState, f"{main_scope.id}_details", links)
            ELEMENTS.create_table(add_viewer, screenState, main_scope, "details",
                                  ELEMENTS.TableSource([labels, values], links, transpose=True),
                                  ELEMENTS.TableLook(['property', 'value'],
                                                     widths=[TAB_PROPERTY_WIDTH,
                                                             last_column_width(main_win_size, [TAB_PROPERTY_WIDTH])],
                                                     cell_attrs=link_cell_attrs(links)),
                                  pos, UIgraph.Point(main_win_size.x - 2, max_y), keyboardState, open_link)
            if address_loaders.facts and address_loaders.facts.get('state'):
                screenState.help_notes.append("the puzzle of the current coin shows only when it is spent: the "
                                              "details are read from the last spend, with what it changed")

        ### a singleton: its coins from the launcher to the current one ###
        case 'LINEAGE':
            rows, keys, marked = lineage_rows(main_scope, address_loaders)
            if rows:
                screenState.help_notes.append("the coins of this puzzle hash are dark on white; held by: the hint "
                                              "of the coin")
            ELEMENTS.create_table(add_viewer, screenState, main_scope, "lineage",
                                  ELEMENTS.TableSource(rows, keys, None),
                                  ELEMENTS.TableLook(list(LINEAGE_LEGEND), widths=list(LINEAGE_WIDTHS),
                                                     marked_rows=marked),
                                  pos, UIgraph.Point(main_win_size.x - 2, max_y), keyboardState,
                                  ScopeActions.open_coin_record)
            if not rows:  # why, in the first row of the empty table (ui rule 20)
                error = (address_loaders.facts or {}).get('error')
                put_text(add_viewer, pos + UIgraph.Point(1, 3),
                         fit_text(error or "reading the lineage...", main_win_size.x - 6), P_text, bold=True)

        ### the coins hinted to the address: one row per puzzle hash they use ###
        case 'CAT' | 'NFT' | 'OTHER':
            hinted_table(add_viewer, screenState, keyboardState, main_scope, address_loaders, address, name,
                         tab, pos, UIgraph.Point(main_win_size.x - 2, max_y))

    # run copy/paste action or other pending stuffs
    if len(screenState.pending_action) > 0:
        for i, fn in screenState.pending_action:
            fn()
        screenState.pending_action = []


    pos = pos_tab_title
    with address_loaders.lock:
        hinted_progress = address_loaders.hinted_progress
        hinted_loading = address_loaders.hinted_groups is None
    hinted_rows = hinted_rows_by_tab(address_loaders)

    def hinted_count(tab):
        return '...' if hinted_loading else f"{len(hinted_rows[tab]):,}"

    with address_loaders.lock:
        lineage = address_loaders.lineage
    titles = {'INBOUND': " INBOUND coins ", 'OUTBOUND': " OUTBOUND coins ", 'PUZZLE': " PUZZLE ",
              'DETAILS': " DETAILS ", 'LINEAGE': f" LINEAGE ({'...' if lineage is None else f'{len(lineage):,}'}) ",
              'CAT': f" CAT ({hinted_count('CAT')}) ", 'NFT': f" NFT ({hinted_count('NFT')}) ",
              'OTHER': f" OTHER ({hinted_count('OTHER')}) "}
    x_end = ELEMENTS.create_tab_titles(add_viewer, screenState, main_scope, pos, [titles[t] for t in tab_ids],
                                       tab_ids.index(tab), max_x - pos.x)

    # what is still loading, next to the tabs
    texts = []
    cache_text = cache_state_text(follow_cache_build(screenState, main_scope, address_loaders))
    if cache_text:
        texts.append(cache_text)
    if hinted_progress is not None:
        texts.append(f"classifying {hinted_progress[0]:,} of {hinted_progress[1]:,}")
    if texts:
        put_text(add_viewer, UIgraph.Point(x_end + 2, pos.y + 1), ' | '.join(texts), P_text, True)

    pos = UIgraph.Point(pos_orig.x, pos.y + 2)

    # save address
    banner_name = 'save_address_banner'
    save_scope: TYPES.Scope = None
    if banner_name in screenState.scopes:
        save_scope = screenState.scopes[banner_name]
    # TODO:
    # change the way the banner is drawn, checking if it is the main scope is not optimal if there are subscope inside
    if 'w' in keyboardState.keys and screenState.activeScope.mode != TYPES.ScopeMode.INSERT:
        screenState.activeScope = save_scope  # None the first time: the banner makes its scope

    if screenState.activeScope == save_scope or save_scope is not None and screenState.activeScope.name in save_scope.sub_scopes:
        ELEMENTS.create_save_address_banner(add_viewer, screenState, main_scope, address, notes=True)



# links (docs/ui-rules.md rule 17): a row of a table that opens something. Its key is the link:
# ('block', height, tab, coin id), ('coin', coin id), ('address', address or puzzle hash),
# ('puzzle', layered puzzle fingerprint), ('puzzle_coins', name, height, coins),
# ('singleton', launcher id, puzzle type) or None
LINK_ACTIONS = {'block': 'open block', 'coin': 'open coin', 'address': 'open address', 'puzzle': 'open puzzle',
                'puzzle_coins': 'choose puzzle', 'singleton': 'open'}


def link_cell_attrs(links: list, column: int = 1) -> dict:
    """TableLook.cell_attrs of a table with links: the value of a link row underlined"""
    return {(i, column): curses.A_UNDERLINE for i, link in enumerate(links) if link}


def link_footer(screenState: ScreenState, table_name: str, links: list):
    """The footer names what enter opens, while the selected row of the active table is a link"""
    table_scope = screenState.scopes.get(table_name)
    if table_scope is not None and table_scope is screenState.activeScope and 0 <= table_scope.cursor < len(links):
        link = links[table_scope.cursor]
        if link:
            action = f"open {link[2]}" if link[0] == 'singleton' else LINK_ACTIONS[link[0]]
            screenState.footer_text += f"| {action}=enter "


def open_link(scope: Scope, screenState: ScreenState, link):
    """Enter on a row of a table with links: open it; a row without a link does nothing"""
    if not link:
        return scope
    kind = link[0]
    if kind == 'coin':
        return ScopeActions.open_coin_record(scope, screenState, link[1])
    if kind == 'address':
        return scopeAction_address_loader(scope, screenState, link[1], follow=False)
    if kind == 'block':
        return open_block(scope, screenState, *link[1:])
    if kind == 'puzzle':
        return scopeAction_open_puzzle(scope, screenState, link[1])
    if kind == 'puzzle_coins':
        return open_block_puzzle_coins(scope, screenState, *link[1:])
    if kind == 'singleton':
        return open_singleton(scope, screenState, link[1]) or scope
    return scope


def open_block(scope: Scope, screenState: ScreenState, height: int, tab: str = None, coin_id: str = None):
    """A block at its height, on a tab (BLOCK_TABS) with a coin selected in it: in the blocks
    screen the band moves there; from another screen a blocks screen opens on it (esc comes back)"""
    main_scope = scope.main_scope
    if main_scope.screen is screen_blocks:
        target = main_scope
    else:
        target = Scope(f"{scope.parent_scope.name}_block_{height}", screen_blocks, screenState)
        target.parent_scope = scope
        target.exec = None
        target.keyboard_exec = KEYBOARD.block_band_execution
    target.data['go_to_height'] = height
    if tab:
        target.data['block_tab'] = tab
    if coin_id:
        target.data['select_coin'] = coin_id
    screenState.activeScope = target
    return target


def coin_record_links(rows: list, coin_record) -> list:
    """The link of each row of the COIN tab (rule 17): the heights the block (on the tab of the
    coin, the coin selected), the parent its coin, the puzzle hashes and addresses the address
    viewer. Nothing to open, no link: an unspent coin's spent height, a reward coin's parent"""
    coin_id = f"0x{bytes(coin_record[0]).hex()}"
    puzzle_hash = f"0x{bytes(coin_record[4]).hex()}"
    parent_hash = f"0x{bytes(coin_record[9]).hex()}" if coin_record[9] else None
    by_label = {'Confirmed Index': ('block', coin_record[1], 'block_coins_added', coin_id),
                'Puzzle Hash': ('address', puzzle_hash), 'Address': ('address', puzzle_hash)}
    if coin_record[2] is not None and coin_record[2] > 0:
        by_label['Spent Index'] = ('block', coin_record[2], 'block_coins_removed', coin_id)
    if not coin_record[3]:  # a reward coin: its parent is not a coin
        by_label['Parent Coin Info / Coin_id'] = ('coin', f"0x{bytes(coin_record[5]).hex()}")
    if parent_hash:
        by_label.update({'Parent Puzzle Hash': ('address', parent_hash), 'Parent Address': ('address', parent_hash)})
    links = []
    for row in rows:
        label = row[0] if isinstance(row[0], str) else None
        if label in by_label:
            links.append(by_label[label])
        elif label in ('Hint', 'owner') and str(row[1]).startswith(CONF.ADD_PREFIX):
            links.append(('address', str(row[1])))
        else:
            links.append(None)
    return links


def block_details_links(block_data: list) -> list:
    """The link of each row of DETAILS (block_data: [labels, values]): the farmer and pool puzzle
    hashes the address viewer, the previous transaction block the band"""
    links = []
    for label, value in zip(*block_data) if len(block_data) == 2 else []:
        if label in ('farmer_puzzle_hash', 'pool_puzzle_hash') and value:
            links.append(('address', str(value) if str(value).startswith('0x') else f"0x{value}"))
        elif label == 'prev_transaction_block_height' and isinstance(value, int) and value > 0:
            links.append(('block', value, 'current_bloc'))
        else:
            links.append(None)
    return links


def memo_texts(memos: list, is_list: bool = True) -> tuple:
    """(the memos interpreted, the memos raw) of a coin, for the coin record. A memo is free:
    the first one of 32 bytes is the hint (an address), a text is shown in quotes, the rest in
    hex, a memo that is a list in brackets. Raw: each memo in hex. is_list False: the memos are
    an atom, not a list (chia reads no hint from it)"""
    if not memos:
        return "none", "none"

    def text(memo):
        if isinstance(memo, list):
            return f"[{', '.join(text(m) for m in memo)}]"
        if not isinstance(memo, bytes):
            return str(memo)
        try:
            decoded = memo.decode('utf-8')
        except UnicodeDecodeError:
            decoded = None
        if decoded and decoded.isprintable() and len(memo) != 32:
            return f'"{decoded}"'
        return f"0x{memo.hex()}"

    def raw(memo):
        if isinstance(memo, list):
            return f"[{' '.join(raw(m) for m in memo)}]"
        return f"0x{memo.hex()}" if isinstance(memo, bytes) else str(memo)

    texts = []
    for n, memo in enumerate(memos):
        if is_list and n == 0 and isinstance(memo, bytes) and len(memo) == 32:
            texts.append(f"hint {encode_puzzle_hash(bytes32(memo), CONF.ADD_PREFIX)}")
        else:
            texts.append(text(memo))
    if not is_list:
        return f"not a list, no hint: {texts[0]}", raw(memos[0])
    return ", ".join(texts), " ".join(raw(m) for m in memos)


# the keys banner (?) of the coin view: the notes of the tab shown (ui rule 3)
CLASSIFICATION_FIELDS = TYPES.HelpTable('the fields', [
    ('family', 'the outer layer'),
    ('puzzle type', 'what the coin is for'),
    ('custody', 'what a spend needs'),
    ('asset', 'the token it carries'),
    ('held by', 'who owns it, when the custody does not say'),
    ('project', 'who wrote the layers')])
CLASSIFICATION_ORIGINS = TYPES.HelpTable('in brackets: from where', [
    ('set', 'saved by a person'),
    ('layer N', 'the catalog puzzle of layer N'),
    ('layers', 'all the layers'),
    ('walk', 'the innermost puzzle'),
    ('inferred', 'guess, from unknown code'),
    ('guessed', 'guess, through an unknown layer'),
    ('held', 'no purpose: the asset'),
    ('... rule', 'a known case written in the code'),
    ('not known', 'nothing says it')])


def coin_record_help(screenState: ScreenState, tab_name: str, spent: bool):
    if tab_name == 'coin_data_tab':
        notes = ["memo: written by the parent, bytes or a list",
                 "hint: the first memo of 32 bytes",
                 "\"text\": a guess, raw memo has the bytes",
                 "hint owner check: is the hint a layer of the coin? (0 the outer one)"]
        if not spent:
            notes.append("unspent: no puzzle yet, the check is partial")
    elif tab_name == 'coin_class_tab':
        notes = [CLASSIFICATION_FIELDS, CLASSIFICATION_ORIGINS]
    elif tab_name == 'coin_puzzle_tab':
        notes = ["layers: (0) the outer one", "auto name: from the layers only"]
    else:
        notes = ["solution: the data given to the puzzle"]
    screenState.help_notes += notes


def screen_coin_record(stdscr, keyboardState, screenState: ScreenState, fullNodeState: FullNodeState, figlet=False):

    width = screenState.screen_size.x
    height = screenState.screen_size.y

    coin_win = createFullSubWin(stdscr, screenState, height, width)
    coin_win.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))

    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    tab = tab_from_arrows(main_scope, main_scope.data, 4)  # COIN, CLASSIFICATION, PUZZLE, SOLUTION
    main_scope.update_2d()  # the tabs: ←→ (rule 4)
    main_scope.data['cursor_x'] = main_scope.cursor_x

    coin_name_hex = main_scope.data['coin_name']
    coin_name_bytes = bytes32.fromhex(coin_name_hex[2:])

    # --- load from cache db ---
    def query_db():
        with screenState.lock:
            main_scope.data['coin_loading'] = True
            main_scope.data['coin_error'] = None
        cache_conn, db_conn = None, None
        try:
            cache_conn = WDB.get_connection(CONF.DB_CACHED_BLOCKCHAIN)
            db_conn = WDB.get_connection(CONF.DB_BLOCKCHAIN_RO)
            cache_cursor = cache_conn.cursor()
            row = WDB.FetchMaker.get_cached_coin_record(cache_cursor, coin_name_bytes)
            if row is None:
                db_cursor = db_conn.cursor()
                coin_row = WDB.FetchMaker.get_coin_record_by_name(db_cursor, coin_name_bytes)
                if coin_row is not None:
                    WDB.FetchMaker.cache_coin_record(db_cursor, cache_cursor, coin_row, coin_row[4])
                    cache_conn.commit()
                    row = WDB.FetchMaker.get_cached_coin_record(cache_cursor, coin_name_bytes)

            with screenState.lock:
                main_scope.data['coin_cache'] = row

            # --- check memo in cache, fetch if missing ---
            # row[13]=full_memo
            if row and row[13] is None:
                try:
                    WDB.FetchMaker.fetch_and_cache_coin_memo(cache_conn, coin_name_hex, row)
                except Exception as e:
                    logging(debug_logger, "DEBUG", f"memo cache fetch failed: {e}")
                    UTILS.logging_traceback("fetching coin memo")

                row = WDB.FetchMaker.get_cached_coin_record(cache_cursor, coin_name_bytes)

                with screenState.lock:
                    main_scope.data['coin_cache'] = row

            # a CHILD row (cached with its parent, for another address) has no hint: from the node
            if row is not None and row[14] is None:
                hint_row = db_conn.execute("SELECT hint FROM hints WHERE coin_id = ? LIMIT 1",
                                           (bytes(coin_name_bytes),)).fetchone()
                if hint_row is not None:
                    row = tuple(row[:14]) + (bytes(hint_row[0]),) + tuple(row[15:])
                    with screenState.lock:
                        main_scope.data['coin_cache'] = row

            # hint owner and puzzle data: they call the node, so they are read here
            if row is not None:
                try:
                    raw_hint = row[14]
                    hint = bytes32(raw_hint) if UTILS.is_bytes32(raw_hint) else None
                    puzzle_info = PUZ.coin_puzzle_data(TYPES.CoinRecordRoto(row[:10]), hint)
                    asset_id = dict(puzzle_info[1]).get('asset_id')
                    if asset_id:  # a CAT: its TAIL, from the TAIL scan (EXPLORING: TAILs)
                        puzzle_info = (puzzle_info[0], puzzle_info[1] + SCAN.cat_tail_data(asset_id), puzzle_info[2])
                except Exception as e:
                    logging(debug_logger, "DEBUG", f"coin puzzle data failed: {e}")
                    UTILS.logging_traceback("coin puzzle data")
                    puzzle_info = (f"error: {e}", [], None)
                with screenState.lock:
                    main_scope.data['coin_puzzle_data'] = puzzle_info

            # the layers of the puzzle and of the solution of a spent coin: they call the node,
            # once per coin and new block (not on every frame, it made roto slow)
            if row is not None:
                puzzle_record, unrolled_solution = None, None
                try:
                    coin_record_roto = TYPES.CoinRecordRoto(row[:10])
                    # None for an unspent coin: no puzzle and no solution on chain yet
                    puzzle_record = PUZ.unroll_puzzle_from_coin_id(coin_record_roto)
                    if puzzle_record is not None and puzzle_record.puzzle_and_sol_rpc:
                        # not unroll_puzzle_to_nodes: a solution is not a puzzle (it saved the
                        # solutions as unknown puzzles)
                        # text only: a Program can not go to another thread (chia_rs panics)
                        solution = PyProgram.fromhex(puzzle_record.puzzle_and_sol_rpc['solution'])

                        def texts(pairs):
                            return [(label, PUZ.rs_disassemble(bytes(item))) for label, item in pairs]

                        # the split by layer (PUZ.solution_by_layer) is not shown: it can be wrong
                        # without saying so (PLAN: the solution split by layer)
                        unrolled_solution = (f"0x{bytes(solution).hex()}", PUZ.rs_disassemble(bytes(solution)),
                                             texts(PUZ.solution_items(solution)))
                        del solution
                except Exception as e:
                    logging(debug_logger, "DEBUG", f"unroll puzzle failed: {e}")
                    UTILS.logging_traceback("unroll puzzle")
                with screenState.lock:
                    main_scope.data['coin_puzzle_record'] = (puzzle_record, unrolled_solution)

        except Exception as e:
            logging(debug_logger, "DEBUG", f"coin cache load failed: {e}")
            UTILS.logging_traceback("COIN_CACHE")
            with screenState.lock:
                main_scope.data['coin_cache'] = None
                main_scope.data['coin_error'] = str(e)
        finally:
            with screenState.lock:
                main_scope.data['coin_loading'] = False
            for conn in (cache_conn, db_conn):
                if conn is not None:
                    conn.close()

    # --- cache logic ---
    def load_coin_cache():
        _start_screen_thread(screenState, None, query_db, track=False)

    # invalidate cache if coin changed
    if main_scope.data.get('coin_cache_name') != coin_name_hex:
        with screenState.lock:
            main_scope.data['coin_loading'] = True
            main_scope.data['coin_cache_name'] = coin_name_hex
            main_scope.data['coin_puzzle_data'] = None
            main_scope.data['coin_puzzle_record'] = None
        load_coin_cache()
        cache_conn = WDB.get_connection(CONF.DB_CACHED_BLOCKCHAIN)
        cache_cursor = cache_conn.cursor()
        coin_record = WDB.FetchMaker.get_cached_coin_record(cache_cursor, coin_name_bytes)
        cache_conn.close()
        main_scope.data['coin_cache'] = coin_record

    # subscribe once to refresh cache on new block
    def refresh_coin_cache(data):
        load_coin_cache()

    screenState.daemon_socket_dispatcher.subscribe_once(
        f'update_coin_{coin_name_hex}',
        TYPES.DaemonEvent.NEW_BLOCK,
        refresh_coin_cache
    )

    # --- end cache logic ---
    pos = UIgraph.Point(1, 1)

    C_background = screenState.colors["background"]
    P_title_selected = screenState.colorPairs["xch"]

    with screenState.lock:
        coin_record = main_scope.data.get('coin_cache')

    # the title (rule 1): "coin", then its tags (ELEMENTS.create_tag): the coin id, the name of its
    # puzzle (a spent coin: its puzzle is on chain; read by query_db), who holds it (in vault, pool
    # contract), each while it fits
    with screenState.lock:
        puzzle_read = main_scope.data.get('coin_puzzle_record') is not None  # read, also when it failed
        puzzle_record, unrolled = main_scope.data.get('coin_puzzle_record') or (None, None)
    ELEMENTS.create_text_double_space(coin_win, screenState, pos, "coin", P_title_selected, C_background,
                                      3, True, inv_color=False)
    tags = [(coin_name_hex, 'value')]
    if puzzle_record is not None and puzzle_record.layered_puzzle_name:
        tags.append((puzzle_record.layered_puzzle_name, 'type'))
    held_by = ((puzzle_record.classification or {}).get('held_by') or (None,))[0] if puzzle_record is not None else None
    if held_by in ('VAULT', 'POOL'):
        tags.append(({'VAULT': 'in vault', 'POOL': 'pool contract'}[held_by], 'held by'))
    x = pos.x + len("coin") + 4
    for text, kind in tags:
        if x + len(text) + 2 > width:
            break
        x = ELEMENTS.create_tag(coin_win, screenState, x, pos.y, text, kind)
    pos += UIgraph.Point(0, 4)

    if coin_record is None:
        if main_scope.data.get('coin_loading', False):
            state = ['coin', "loading..."]
        elif main_scope.data.get('coin_error'):
            state = ['error', f"coin not read: {main_scope.data['coin_error']}"]
        else:
            state = ['coin', "not found in the node DB"]
        state_row(coin_win, screenState, keyboardState, main_scope, "coin_record_state", [state], pos,
                  UIgraph.Point(width, coin_win.getmaxyx()[0]))
        return

    # --- the COIN tab: the coin, its memo and hint, the data of its puzzle ---
    memos, memos_is_list = WDB.full_memo_items(coin_record[13])
    memo_text, memo_raw = memo_texts(memos, memos_is_list) if coin_record[13] is not None else ("None", "None")
    raw_hint = coin_record[14]
    hint = encode_puzzle_hash(bytes32(raw_hint), CONF.ADD_PREFIX) if UTILS.is_bytes32(raw_hint) else None
    amount = int.from_bytes(coin_record[6], 'big') if isinstance(coin_record[6], bytes) else coin_record[6]
    with screenState.lock:
        puzzle_info = main_scope.data.get('coin_puzzle_data')

    coin_rows = [
        ["Coin_id / coin_name", str(bytes32(coin_record[0]).hex())],
        ["Confirmed Index", str(coin_record[1])],
        ["Spent Index", str(coin_record[2])],
        ["Coinbase", str(bool(coin_record[3]))],
        ["Puzzle Hash", f"0x{bytes32(coin_record[4])}"],
        ["Address", encode_puzzle_hash(bytes32(coin_record[4]), CONF.ADD_PREFIX)],
        ["Parent Coin Info / Coin_id", f"0x{bytes32(coin_record[5])}"],
        # None: a reward coin, its parent is not a coin
        ["Parent Puzzle Hash", f"0x{bytes32(coin_record[9])}" if coin_record[9] else "None"],
        ["Parent Address", encode_puzzle_hash(bytes32(coin_record[9]), CONF.ADD_PREFIX) if coin_record[9] else "None"],
        ["Amount XCH", UTILS.xch_amount(amount)],
        ["Amount mojo", amount],
        ["Timestamp", str(coin_record[7])],
        ["Record Type", TYPES.CacheCoinRecordType(coin_record[8]).name if coin_record[8] is not None else "None"],
        ["Child Count", str(coin_record[10])],
        ["Coin Type", str(coin_record[11])],
        ["Memo", memo_text],
        ["Raw Memo", memo_raw],
        ["Hint", hint],
        ["Raw Hint", f"0x{bytes(raw_hint).hex()}" if raw_hint is not None else "None"],
        ["Hint owner check", "loading..." if puzzle_info is None else puzzle_info[0]],
    ]
    if puzzle_info is not None and puzzle_info[1]:
        _, pairs, source = puzzle_info
        # an unspent coin is read from its parent's puzzle: the data are the parent's
        coin_rows.append([TYPES.TableSection(), ''])
        coin_rows.append([TYPES.TableSection('puzzle data' if source == 'coin' else 'puzzle data (parent coin)',
                                             tree=True), ''])
        coin_rows += [[key, value] for key, value in pairs]

    # --- the PUZZLE and SOLUTION tabs: their layers, one section each ---
    def layer_rows(nodes: list) -> list:
        rows = []
        for n, node in enumerate(nodes):
            rows.append([TYPES.TableSection()] + [''])
            rows.append([TYPES.TableSection(f"({n}) {node['puzz_name']}", tree=True), ''])
            rows.append(['path', node['path']])
            rows.append(['puzzle', node['disassembly']])
            rows += [[f"arg {i}", arg] for i, arg in enumerate(node['args'])]
        return rows

    # CLASSIFICATION: what the layers of its puzzle make of the coin (PUZ.classify_fingerprint),
    # each value with where it comes from: a layer, the walk, set by a person (an override)...
    def classification_rows(c: dict, fingerprint: str) -> list:
        def shown(field):
            value, origin = c.get(field) or (None, '')
            if field == 'project_dependencies':
                text = ', '.join(value) if value else '-'
            else:
                text = PUZ.value_label(field, value) or '-'
            return f"{text}  ({origin})" if origin else text
        return [["label", puzzle_record.layered_puzzle_name],
                ["status", puzzle_record.layered_puzzle_status],
                [TYPES.TableSection(), ''], [TYPES.TableSection('classification', tree=True), ''],
                ["family", shown('family')],
                ["puzzle type", shown('puzzle_type')],
                ["custody", shown('custody')],
                ["asset", shown('asset')],
                ["held by", shown('held_by')],
                ["project", shown('project')],
                ["dependencies", shown('project_dependencies')],
                [TYPES.TableSection(), ''],
                ["fingerprint", fingerprint]]

    spent = coin_record[2] is not None and coin_record[2] > 0
    if not spent:
        not_yet = [["not on chain yet", "the coin is unspent: its puzzle and solution come when it is spent"]]
        puzzle_rows = solution_rows = class_rows = not_yet
    elif puzzle_record is None or puzzle_record.unrolled_puzzles is None:
        state = ["error", "the puzzle is not read (logs/debug.log says why)"] if puzzle_read else ["loading...", ""]
        puzzle_rows = solution_rows = class_rows = [state]
    else:
        class_rows = classification_rows(puzzle_record.classification or {}, puzzle_record.layered_puzzle_fingerprint)
        reveal = puzzle_record.puzzle_and_sol_rpc['puzzle_reveal'] if puzzle_record.puzzle_and_sol_rpc else None
        puzzle_rows = [["puzzle type", puzzle_record.layered_puzzle_type],
                       ["puzzle name", puzzle_record.layered_puzzle_name],
                       ["auto name", puzzle_record.layered_puzzle_auto_name],
                       ["puzzle status", puzzle_record.layered_puzzle_status],
                       ["layers", ', '.join(f"({n}) {p['puzz_name']}" for n, p in enumerate(puzzle_record.unrolled_puzzles))],
                       ["clvm", reveal],
                       ["disassembled clvm", puzzle_record.puzzle_disassembled]]
        puzzle_rows += layer_rows(puzzle_record.unrolled_puzzles)
        solution_rows = [["solution", "not read"]]
        if unrolled is not None:
            solution_hex, solution_text, items = unrolled
            # SOLUTION: its items as they are (arg 0, arg 1...)
            solution_rows = [["clvm", solution_hex], ["disassembled clvm", solution_text],
                             [TYPES.TableSection(), ''], [TYPES.TableSection('items', tree=True), '']]
            solution_rows += [[label, text] for label, text in items]


    # the tabs (ui rule 2): the table 2 lines under the titles, the titles drawn after it
    tabs = [(" COIN ", "coin_data_tab", coin_rows),
            (" CLASSIFICATION ", "coin_class_tab", class_rows),
            (" PUZZLE ", "coin_puzzle_tab", puzzle_rows),
            (" SOLUTION ", "coin_solution_tab", solution_rows)]
    if screenState.activeScope is main_scope:
        screenState.footer_text += "| tab=←→ "
    pos_tabs = pos
    pos += UIgraph.Point(0, 2)
    _, tab_name, rows = tabs[tab]
    coin_record_help(screenState, tab_name, spent)

    # the rows that open something (rule 17): underlined, enter opens them
    links = coin_record_links(rows, coin_record) if tab == 0 else [None] * len(rows)
    link_footer(screenState, f"{main_scope.id}_{tab_name}", links)
    ELEMENTS.create_table(coin_win, screenState, main_scope, tab_name,
                          ELEMENTS.TableSource(rows, links),
                          ELEMENTS.TableLook(['property', 'value'], cell_attrs=link_cell_attrs(links)),
                          pos, UIgraph.Point(width - pos.x - 1, height - pos.y - 3), keyboardState,
                          open_link, no_cache=True)
    ELEMENTS.create_tab_titles(coin_win, screenState, main_scope, pos_tabs, [t for t, _, _ in tabs], tab,
                               width - pos_tabs.x - 1)

    # w: save the coin to the coin watchlist (the banner of the address viewer, for a coin)
    banner_name = 'save_coin_banner'
    save_scope = screenState.scopes[banner_name] if banner_name in screenState.scopes else None
    screenState.footer_text += "| save_to_watchlist=w "
    if 'w' in keyboardState.keys and screenState.activeScope.mode != TYPES.ScopeMode.INSERT:
        screenState.activeScope = save_scope  # None the first time: the banner makes its scope
    if screenState.activeScope == save_scope or (save_scope is not None and
                                                 screenState.activeScope.name in save_scope.sub_scopes):
        ELEMENTS.create_save_address_banner(coin_win, screenState, main_scope, coin_name_hex, 'coin',
                                            ScopeActions.save_coin, notes=True)


def screen_full_node_search(stdscr, keyboardState: KeyboardState, screenState: ScreenState, fullNodeState: FullNodeState, figlet=False):

    # search for anything.
    # At the moment only puzzle are supported

    # warm US: xch12pc7qk46t8aktdsd7ss96pctdp0236sexakfsdvsqefuqyyll3hqzhnldc
    # ACH: xch1lv34uumcyg892zrv35rhrx87hu5nx87em7zcag5nc2vjecupkdzspc9xn6

    height = screenState.screen_size.y
    width = screenState.screen_size.x

    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update_2d()

    if 'lapper' not in main_scope.data:
        main_scope.data["lapper"] = UTILS.Timer('block_band')
    lapper = main_scope.data["lapper"]
    lapper.start()
    lapper.clocking("begin")

    # sub win
    node_data = createFullSubWin(stdscr, screenState, height, width)
    node_data.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))

    # colors
    P_text = screenState.colorPairs["body"]
    P_error = screenState.colorPairs["error"]

    # address loaders init

    if 'address_loaders' not in main_scope.data:
        address_loaders = AddressLoaders()
        main_scope.data['address_loaders'] = address_loaders

    #### prompts
    pos = UIgraph.Point(2,1)
    pos_original_x = pos.x
    pre_text = "Search: "
    prompt_lenght = min(80, width - 4)
    scope_search = ELEMENTS.create_prompt(node_data, screenState, keyboardState, main_scope, 'search', pos,
                                          pre_text, prompt_lenght, P_text, True, False, custom_scope_function=ScopeActions.press_enter,
                                          hint="address, puzzle hash, coin id, launcher id, NFT id, DID id")

    new_prompt_lenght = 30
    if pos.x + prompt_lenght + 3 + new_prompt_lenght < width:
        pos += UIgraph.Point(prompt_lenght + 3,0)
    else:
        pos = UIgraph.Point(pos_original_x, pos.y + 3)

    prompt_lenght = new_prompt_lenght
    pre_text = "Start height: "
    scope_start_height = ELEMENTS.create_prompt(node_data, screenState, keyboardState, main_scope, 'start_height', pos,
                                                pre_text, new_prompt_lenght, P_text, True, False, custom_scope_function=ScopeActions.press_enter)

    new_prompt_lenght = 30
    if pos.x + prompt_lenght + 3 + new_prompt_lenght < width:
        pos += UIgraph.Point(prompt_lenght + 3,0)
    else:
        pos = UIgraph.Point(pos_original_x, pos.y + 3)

    prompt_lenght = new_prompt_lenght
    pre_text = "End height: "
    scope_end_height = ELEMENTS.create_prompt(node_data, screenState, keyboardState, main_scope, 'end_height', pos,
                                              pre_text, prompt_lenght, P_text, True, False, custom_scope_function=ScopeActions.press_enter)

    button_name = u'remove_spent_coins'
    button_lenght = len(button_name) + 6
    pos += UIgraph.Point(0,-1)  # move buttons up
    if pos.x + prompt_lenght + 3 + button_lenght < width:
        pos += UIgraph.Point(prompt_lenght + 3,0)
    else:
        pos = UIgraph.Point(pos_original_x, pos.y + 3)

    scope_remove_spent_coins: Scope = ELEMENTS.create_button(node_data, screenState, main_scope, button_name, pos, custom_scope_function=ScopeActions.change_button_bool, button_type='boolean')
    address_loaders: AddressLoaders = main_scope.data['address_loaders']

    button_name = u'remove_self_transactions'
    old_button_length = button_lenght
    button_lenght = len(button_name) + 6
    if pos.x + prompt_lenght + 3 + button_lenght < width:
        pos += UIgraph.Point(old_button_length + 5,0)
    else:
        pos = UIgraph.Point(pos_original_x, pos.y + 3)

    scope_remove_self_transactions: Scope = ELEMENTS.create_button(node_data, screenState, main_scope, button_name, pos, custom_scope_function=ScopeActions.change_button_bool, button_type='boolean')

    pos = UIgraph.Point(pos_original_x, pos.y + 3)

    button_name = 'search_button'
    button_lenght = len(button_name) + 6
    scope_search_button: Scope = ELEMENTS.create_button(node_data, screenState, main_scope, button_name, pos, custom_scope_function=ScopeActions.press_enter, button_type='execution')
    pos_search_err = pos.deepcopy() + UIgraph.Point(button_lenght + 3, 1)
    pos += UIgraph.Point(0,4)


    # the prompt shuuld avtivate the sql query, that create the list.
    # i will not go with chunks, i will try to handle them in a list. or not?
    # prompot > hash, spent coin, min and max height on the advanced

    # we need chunks, the chunks loader have to update.

    ########################

    lapper.clocking("pre_init")

    # parse data
    # parse halways start, end and bool and check the data on esc and enter
    # save on scope.data and check for change
    # if change start counter for one sec, before updating or waiting for enter???????????


    #if 'parameters' not in main_scope.data:
    #    main_scope.data['parameters'] = [None, uint32(0), uint32((2**32) - 1), False, False]
    #    # search_value, start, end, remove_spent_coins

    run_loader = False
    if 'is_address' not in main_scope.data:
        main_scope.data['is_address'] = False
    is_address = main_scope.data['is_address']

    if 'invalid_data_err' not in main_scope.data:
        main_scope.data['invalid_data_err'] = {}
    invalid_data_err = main_scope.data['invalid_data_err']

    if 'pressed_enter' in scope_start_height.data and scope_start_height.data['pressed_enter']:
        scope_start_height.data['pressed_enter'] = False
        prompt = scope_start_height.data['prompt']
        input_type = UTILS.classify_number(prompt)
        if len(prompt) == 0:
            invalid_data_err.pop('start', None)
            address_loaders.start_height = uint32(0)
            if is_address:
                run_loader = True
        elif input_type != 'int':
            invalid_data_err['start'] = "start_height must be a valid int | "
            scope_start_height.data['valid_data'] = False
        else:
            invalid_data_err.pop('start', None)
            height = int(prompt)
            address_loaders.start_height = height
            if is_address:
                run_loader = True

    if 'pressed_enter' in scope_end_height.data and scope_end_height.data['pressed_enter']:
        scope_end_height.data['pressed_enter'] = False
        prompt = scope_end_height.data['prompt']
        input_type = UTILS.classify_number(prompt)
        if len(prompt) == 0:
            invalid_data_err.pop('end', None)
            address_loaders.end_height = uint32(2**32 - 1)
            if is_address:
                run_loader = True
        elif input_type != 'int':
            invalid_data_err['end'] = "end_height must be a valid int | "
            scope_end_height.data['valid_data'] = False
        else:
            invalid_data_err.pop('end', None)
            height = int(prompt)
            address_loaders.end_height = height
            if is_address:
                run_loader = True

    # the search button reads the Search prompt as enter in it does, when its text is not the one
    # already searched: the address viewer opens only on a valid address (a coin id or an NFT/DID
    # id opens what it is at once)
    open_viewer = bool(scope_search_button.data.get('pressed_enter'))
    if open_viewer:
        scope_search_button.data['pressed_enter'] = False
        if scope_search.data.get('prompt', '') != main_scope.data.get('searched_prompt') \
                or address_loaders.puzzle_hash is None:
            scope_search.data['pressed_enter'] = True

    if 'pressed_enter' in scope_search.data and scope_search.data['pressed_enter']:

        scope_search.data['pressed_enter'] = False
        prompt = scope_search.data['prompt']
        main_scope.data.pop('searched_prompt', None)

        # check if it an hex value, an check the length
        # what could be? coin_id or address
        # if it is not an hex value it could be an address?
        # if it is 

        # an NFT or DID id: the address viewer of the singleton's current coin, on its DETAILS
        singleton = UTILS.singleton_id_to_launcher(prompt)
        search_value: bytes32 = None if singleton else UTILS.string_to_bytes32(prompt)
        if singleton is not None:
            if open_singleton(main_scope, screenState, singleton[1]) is not None:
                invalid_data_err.pop('add', None)
                return
            invalid_data_err['add'] = f"no {singleton[0]} with this id in the node DB | "
            scope_search.data['valid_data'] = False
        elif search_value is not None:
            # Check if it's a coin_id
            is_coin_id = False
            is_launcher = False
            db_conn = WDB.get_connection(CONF.DB_BLOCKCHAIN_RO)
            try:
                cursor = db_conn.cursor()
                cursor.execute("SELECT puzzle_hash FROM coin_record WHERE coin_name = ?", (search_value,))
                coin_record = cursor.fetchone()
                if coin_record:
                    is_coin_id = True
                    is_launcher = bytes(coin_record[0]) == bytes(WDB.SINGLETON_LAUNCHER_PUZZLE_HASH)
                    main_scope.data['is_address'] = False
            except Exception as e:
                logging(debug_logger, "ERROR", f"Coin ID check failed: {e}")
            finally:
                db_conn.close()

            # a launcher id: its singleton, like its NFT or DID id (not spent yet: the coin record)
            if is_launcher and open_singleton(main_scope, screenState, bytes(search_value)) is not None:
                invalid_data_err.pop('add', None)
                return
            if is_coin_id:
                coin_name = f"0x{bytes(search_value).hex()}"
                open_child_screen(main_scope, screenState, f"coin_{coin_name}", screen_coin_record,
                                  coin_name=coin_name)
                return
            else:
                invalid_data_err.pop('add', None)
                # new loaders for a new address: the puzzle, its type and the facts of the one
                # searched before must not stay (an address with no spent coin kept them);
                # only the heights and the switches go on
                old_loaders = address_loaders
                address_loaders = AddressLoaders()
                address_loaders.start_height = old_loaders.start_height
                address_loaders.end_height = old_loaders.end_height
                address_loaders.remove_spent_coins = old_loaders.remove_spent_coins
                address_loaders.remove_self_transactions = old_loaders.remove_self_transactions
                address_loaders.show_phantom_coin_outputs = old_loaders.show_phantom_coin_outputs
                address_loaders.puzzle_hash = search_value
                main_scope.data['address_loaders'] = address_loaders
                main_scope.data['searched_prompt'] = prompt
                run_loader = True
                main_scope.data['is_address'] = True
                main_scope.select_sub_scope_2d(scope_search_button)
 
        else:
            invalid_data_err['add'] = "not an address, a hex value, an NFT id or a DID id | "
            scope_search.data['valid_data'] = False


    if scope_remove_spent_coins.changed:
        scope_remove_spent_coins.changed = False
        address_loaders.remove_spent_coins = scope_remove_spent_coins.bool
        run_loader = True
    else:
        if scope_remove_spent_coins.bool != address_loaders.remove_spent_coins:
            scope_remove_spent_coins.bool = not scope_remove_spent_coins


    if scope_remove_self_transactions.changed:
        scope_remove_self_transactions.changed = False
        address_loaders.remove_self_transactions = scope_remove_self_transactions.bool
        run_loader = True
    else:
        if scope_remove_self_transactions.bool != address_loaders.remove_self_transactions:
            scope_remove_self_transactions.bool = not scope_remove_self_transactions


    # pharsing errors message
    err_msg = ''
    for lab, text in invalid_data_err.items():
        err_msg += text
    ELEMENTS.create_text(node_data, pos_search_err, err_msg, P_error, bold=True)
    main_scope.data['invalid_data_err'] = invalid_data_err

    ###########################
    # implemnt chunk support

    #if 'address_loader' not in main_scope.data:
    if run_loader:

        address_loaders = main_scope.data['address_loaders']

        main_scope.data['address_loaders'] = address_loaders

        #load_the_loaders(address_loaders)  # DEBUG
        _start_screen_thread(screenState, "loading address", load_the_loaders, screenState, address_loaders,
                             kwargs={'update_cache': True})


        # load the preview in background, it can be slow for big puzzle hashes
        # TODO: the preview should be light, simplify it (see WDB.FetchMaker.puzzle_hash_preview)
        # each search has its own id, an old preview thread stops when a new search starts
        preview_id = main_scope.data.get('preview_id', 0) + 1
        main_scope.data['preview_id'] = preview_id
        main_scope.data['tab_preview'] = None
        main_scope.data['preview_status'] = "loading preview..."

        def load_preview(puzzle_hash, start_height, end_height, remove_spent_coins, remove_self_transactions):
            def is_old():
                return main_scope.data.get('preview_id') != preview_id

            def progress(height):
                if not is_old():
                    main_scope.data['preview_status'] = f"loading preview... scanning height {height:,}"

            db_conn = WDB.get_connection(CONF.DB_BLOCKCHAIN_RO)
            try:
                preview = WDB.FetchMaker.puzzle_hash_preview(
                    db_conn, puzzle_hash, 100,
                    start_height=start_height,
                    end_height=end_height,
                    remove_spent_coins=remove_spent_coins,
                    remove_self_transactions=remove_self_transactions,
                    progress=progress,
                    stop=is_old)
                if preview is not None and not is_old():
                    main_scope.data['tab_preview'] = preview
                    main_scope.data['preview_status'] = None
            except Exception as e:
                logging(debug_logger, "DEBUG", f"preview ERROR{e}")
                UTILS.logging_traceback("TAB_PREV")
                if not is_old():
                    main_scope.data['preview_status'] = f"preview error: {e}"
            finally:
                db_conn.close()

        with address_loaders.lock:
            preview_args = (address_loaders.puzzle_hash, address_loaders.start_height, address_loaders.end_height,
                            address_loaders.remove_spent_coins, address_loaders.remove_self_transactions)
        _start_screen_thread(screenState, "loading preview", load_preview, *preview_args)



    lapper.clocking("pressed enter")
    # the address searched: its cache fills in the queue, the table follows it (follow_cache_build)
    status = main_scope.data.get('preview_status') or ''
    searched = main_scope.data.get('address_loaders')
    if searched is not None and searched.puzzle_hash is not None and searched.address_loader is not None:
        cache_text = cache_state_text(follow_cache_build(screenState, main_scope, searched))
        status = ' | '.join(t for t in (status, cache_text) if t)
    if status:
        ELEMENTS.create_text(node_data, pos, status, P_text, bold=True)
        pos += UIgraph.Point(0, 2)

    if 'tab_preview' in main_scope.data and main_scope.data['tab_preview'] is not None:

        ELEMENTS.create_text(node_data, pos, 'preview', P_text, bold=True, underline=True)
        pos += UIgraph.Point(0, 2)

        tab_size = UIgraph.Point(80, 15)

        preview_coin_record = main_scope.data['tab_preview']
        preview_data = []
        for i in preview_coin_record:
            coin_data = i.to_list_inbound()
            del coin_data[2]  # remove 'from' data,
            preview_data.append(coin_data)

        loader_legend = ["confirmed_index", "spent_index", "amount", "coin_id", "coin_parent_id", "timestamp"]
        column_widths = None  # the ids whole: the table cuts them (ui rule 16)
        formatters = [None, None, UTILS.human_amount, None, None, None]

        ELEMENTS.create_tab(node_data,
                            screenState,
                            main_scope,
                            "preview",
                            preview_data,
                            None,
                            None,
                            False,
                            pos,
                            tab_size,
                            keyboardState,
                            ScopeActions.exit_scope,
                            False,
                            False,
                            loader_legend,
                            column_widths,
                            formatters)
        pos += UIgraph.Point(0, tab_size.y + 2)


    #block_legend = ['height', 'header hash', 'block type']
    main_win_size = node_data.getmaxyx()
    main_win_size = UIgraph.Point(main_win_size[1], main_win_size[0])

    #preview
    pos += UIgraph.Point(0, 2)

    max_y = main_win_size.y - pos.y - 3
    tab_size = UIgraph.Point(100, max_y)



    if 'address_loaders' in main_scope.data and main_scope.data['address_loaders'].address_loader is not None:
        lapper.clocking("init tab")
        tab_size = UIgraph.Point(80, max_y)

        lapper.clocking("into coin rec")
        data_loader: WDB.DataChunkLoader = main_scope.data['address_loaders'].address_loader
        lapper.clocking("coin rec loaded")

        loader_legend = ["confirmed_index", "spent_index", "from", "amount", "coin_id", "coin_parent_id", "timestamp"]
        column_widths = [None, None, 15, None, 15, 15, None]
        formatters = [None, None, None, UTILS.human_amount, None, None, None]

        #ELEMENTS.create_tab(node_data,
        #                    screenState,
        #                    main_scope,
        #                    "puzzle_hash_viewer",
        #                    None,
        #                    None,
        #                    None,
        #                    False,
        #                    pos,
        #                    tab_size,
        #                    keyboardState,
        #                    ScopeActions.exit_scope,
        #                    False,
        #                    False,
        #                    loader_legend,
        #                    column_widths,
        #                    formatters,
        #                    data_loader)
        lapper.clocking("iend tab")

    lapper.clocking('end tab')
    #records = RPC.call_rpc_node('get_coin_records_by_puzzle_hash')

    # run copy/paste action or other pending stuffs
    if len(screenState.pending_action) > 0:
        for i, fn in screenState.pending_action:
            fn()
        screenState.pending_action = []
    lapper.clocking('end end')
    lapper.end()

    if open_viewer and address_loaders.puzzle_hash is not None and 'searched_prompt' in main_scope.data:
        # open a new win

        scope_add_viewer: Scope = Scope("add_viewer", screen_address_viewer, screenState)
        scope_add_viewer.parent_scope = main_scope
        scope_add_viewer.data['address_loaders'] = main_scope.data['address_loaders']
        scope_add_viewer.exec = None
        screenState.activeScope = scope_add_viewer


# tabs of a selected block: title, name of the table
BLOCK_TABS = [('DETAILS', 'current_bloc'),
              ('COINS ADDED', 'block_coins_added'),
              ('COINS REMOVED', 'block_coins_removed'),
              ('PUZZLE TYPES', 'block_puzzle_types'),
              ('SPEND BUNDLES', 'block_spend_bundles')]
BLOCK_TABS_WITH_COUNT = ('block_coins_added', 'block_coins_removed', 'block_spend_bundles')
BLOCK_COINS_LEGEND = {'block_coins_added': ['coin id', 'amount [mojo]', 'origin', 'spent at', 'puzzle hash'],
                      'block_coins_removed': ['coin id', 'amount [mojo]', 'puzzle type', 'created at', 'puzzle hash']}
BLOCK_BUNDLES_LEGEND = ['bundle hash/tx_id', 'pattern', 'coins', 'cost', 'fee', 'seen in']
BLOCK_PUZZLE_TYPES_LEGEND = ['puzzle type', 'coins', 'execution cost', 'condition cost', 'byte cost (estimate)', 'total cost', 'of the block']
MEMPOOL_BLOCK_TXS_TAB = 'mempool_block_txs'
# the columns of a mempool block (MEMPOOL_TX_LEGEND with % of block after the cost): the pattern
# is the only long one; narrow at 80 columns so the cost and % of block show beside it (←→
# scroll to the others), wide from MEMPOOL_BLOCK_WIDE_FROM, where all the columns fit
MEMPOOL_BLOCK_WIDTHS = [None, 15, None, None, None, None, None, None, None]
MEMPOOL_BLOCK_WIDTHS_WIDE = [None, 45, None, None, None, None, None, None, None]
MEMPOOL_BLOCK_WIDE_FROM = 160


def mempool_block_widths(width: int) -> list:
    """The column widths of the mempool block table at this screen width, from the 80 columns
    ones to the wide ones"""
    t = min(max((width - 80) / (MEMPOOL_BLOCK_WIDE_FROM - 80), 0), 1)
    return [None if a is None else round(a + (b - a) * t)
            for a, b in zip(MEMPOOL_BLOCK_WIDTHS, MEMPOOL_BLOCK_WIDTHS_WIDE)]
BLOCK_DATA_CACHE_SIZE = 200  # blocks kept in memory: the loaded chunks of the band (3 of 50) and some more
BLOCK_DATA_MAX_AGE = 60  # s, a coin added to a block can be spent later: the selected block is read again
BLOCK_PREFETCH_PAUSE = 0.005  # s between two prefetched blocks: the UI thread gets the GIL
BLOCK_DATA_ERROR_MAX_AGE = 5  # s, try again after an error


def tab_count_text(count: int = None) -> str:
    """Count for a tab title, always 4 characters aligned on the right: 10k from 10,000.
    Blank if the count is not known yet."""
    if count is None:
        return ' ' * 4
    return f"{count if count < 10_000 else f'{count // 1000}k':>4}"


def block_tab_rows(block: WDB.BlockState) -> dict:
    """Rows of the coin tabs of a block. Slow: the node DB and the node RPC"""
    added, removed = WDB.block_coins(DB_BLOCKCHAIN_RO, block.height)
    kinds, coin_puzzles, bundles, coin_solutions = [], {}, [], {}
    if block.is_transaction_block and removed:
        kinds, coin_puzzles, coin_solutions = SCAN.block_spends_by_puzzle(SCAN.CATALOG, block.header_hash,
                                                                          block.height, block.cost)
        bundles = SCAN.block_spend_bundles(SCAN.MEMPOOL_SCANNER, coin_solutions)

    added.sort(key=lambda coin: -coin[1])
    removed.sort(key=lambda coin: -coin[1])

    def height_text(height):
        return f"{height:,}" if height > 0 else 'unspent'

    added_rows = [[f"0x{c[0]}", f"{c[1]:,}", 'reward' if c[3] else 'spend', height_text(c[5]), f"0x{c[2]}"]
                  for c in added]
    removed_rows = [[f"0x{c[0]}", f"{c[1]:,}", coin_puzzles.get(c[0], ''), height_text(c[4]), f"0x{c[2]}"]
                    for c in removed]

    def total_cost(kind):
        return sum(kind[2:5]) if kind[2] is not None else 0

    amounts = {c[0]: c[1] for c in removed}

    def puzzle_link(kind):
        # rule 17: one puzzle of the catalog opens the puzzle view; several puzzles under one
        # name open the list of their coins, to choose the puzzle (screen_block_puzzle_coins)
        coins_by_puzzle = kind[5]
        if len(coins_by_puzzle) == 1:
            fingerprint = next(iter(coins_by_puzzle))
            if fingerprint and SCAN.CATALOG.get(fingerprint) is not None:
                return ('puzzle', fingerprint)
            return None
        coins = tuple((coin_id, amounts.get(coin_id), fingerprint)
                      for fingerprint, coin_ids in coins_by_puzzle.items() for coin_id in coin_ids)
        return ('puzzle_coins', kind[0], block.height, coins)

    def number(value):
        return f"{value:,}" if value is not None else '-'

    def share(cost):
        return f"{cost / block.cost * 100:.1f}%" if block.cost else '-'

    kinds = sorted(kinds, key=lambda k: (-total_cost(k), -k[1]))
    kinds_rows = [[k[0], k[1], number(k[2]), number(k[3]), number(k[4]),
                   number(total_cost(k)) if k[2] is not None else '-',
                   share(total_cost(k)) if k[2] is not None else '-']
                  for k in kinds]
    kinds_links = [puzzle_link(k) for k in kinds]
    # no total row: the split byte cost is rounded, so its sum is a few units off the block cost in DETAILS

    bundles_rows = [[f"0x{b[0]}", b[6] or '-', b[1], number(b[2]), UTILS.human_amount(b[3]) if b[3] is not None else '-',
                     b[4]] for b in bundles]

    # a last row says what is missing: the block spends nothing, or some of its spends are in no
    # bundle seen in the mempool (rototiller was not running, or the bundle was never there)
    bundles_keys = [b[0] for b in bundles]
    in_bundles = set().union(*(b[5] for b in bundles))
    not_in_bundles = sum(1 for coin_id in coin_solutions if coin_id not in in_bundles)
    bundles_note = None
    if not coin_solutions:
        bundles_note = 'no bundles'
    elif not bundles:
        bundles_note = 'data not recorded'
    elif not_in_bundles:
        bundles_note = f"{not_in_bundles:,} coin{'s' if not_in_bundles > 1 else ''} not in a recorded bundle"
    if bundles_note:
        bundles_rows.append([bundles_note] + [''] * (len(BLOCK_BUNDLES_LEGEND) - 1))
        bundles_keys.append(None)

    return {'block_spend_bundles': (bundles_rows, bundles_keys),
            'block_spend_bundles_count': len(bundles),  # the note row is not a bundle
            'block_coins_added': (added_rows, [row[0] for row in added_rows]),
            'block_coins_removed': (removed_rows, [row[0] for row in removed_rows]),
            'block_puzzle_types': (kinds_rows, kinds_links)}


def selected_block_tab_rows(main_scope: Scope, screenState: ScreenState, block: WDB.BlockState,
                            blocks_loader: WDB.DataChunkLoader = None):
    """Rows of the coin tabs of a block, read in a thread: None until they are there, or an
    {'error': text}. The thread reads the selected block first, then prefetches the other blocks
    of the chunks the loader has in memory, the nearest first, so moving along the band finds
    them ready. A prefetched block is read once; the selected one again after BLOCK_DATA_MAX_AGE
    (a coin can be spent later), or BLOCK_DATA_ERROR_MAX_AGE after an error."""
    cache = main_scope.data.setdefault('block_tab_rows', {})
    key = block.header_hash

    # the blocks to read, in order. Built again only when the selection or the chunks change
    loaded, first_idx = blocks_loader.get_items_hot_chunks() if blocks_loader is not None else ([], 0)
    loaded = [b for b in loaded if b is not None and b.header_hash != key]
    wanted_signature = (key, first_idx, len(loaded))
    if main_scope.data.get('block_tab_rows_wanted_signature') != wanted_signature:
        loaded.sort(key=lambda b: abs(b.height - block.height))
        main_scope.data['block_tab_rows_wanted'] = [block] + loaded  # replaced whole: the thread reads it
        main_scope.data['block_tab_rows_wanted_signature'] = wanted_signature

    def is_fresh(b: WDB.BlockState, now: float) -> bool:
        cached = cache.get(b.header_hash)
        if cached is None:
            return False
        if b.header_hash != main_scope.data['block_tab_rows_wanted'][0].header_hash:
            return True  # prefetched: once is enough until it is selected
        max_age = BLOCK_DATA_ERROR_MAX_AGE if 'error' in cached['rows'] else BLOCK_DATA_MAX_AGE
        return now - cached['read_at'] < max_age

    def store(b: WDB.BlockState, rows: dict):
        cache.pop(b.header_hash, None)
        if len(cache) >= BLOCK_DATA_CACHE_SIZE:
            # the oldest block that is not wanted, or else the oldest one
            wanted_keys = {w.header_hash for w in main_scope.data['block_tab_rows_wanted']}
            old = next((k for k in cache if k not in wanted_keys), next(iter(cache)))
            cache.pop(old, None)
        cache[b.header_hash] = {'rows': rows, 'read_at': time.time()}

    def read_rows():
        while True:
            now = time.time()
            wanted = main_scope.data['block_tab_rows_wanted']
            todo = next((b for b in wanted if not is_fresh(b, now)), None)
            if todo is None:
                return
            try:
                rows = block_tab_rows(todo)
            except Exception as e:
                rows = {'error': str(e)}
                logging(debug_logger, "DEBUG", f"BLOCK TABS error on block {todo.height}: {e}")
            store(todo, rows)
            if todo is not wanted[0]:
                time.sleep(BLOCK_PREFETCH_PAUSE)

    thread = main_scope.data.get('block_tab_rows_thread')
    if thread is None or not thread.is_alive():
        now = time.time()
        if any(not is_fresh(b, now) for b in main_scope.data['block_tab_rows_wanted']):
            thread = _start_screen_thread(screenState, 'block tab rows', read_rows)
            main_scope.data['block_tab_rows_thread'] = thread

    cached = cache.get(key)
    return cached['rows'] if cached else None


def table_for_tab(main_scope: Scope, screenState: ScreenState, tab_name: str, signature, rows: list):
    """The table to give to create_tab for rows that are kept between frames. create_tab removes
    from its table the columns that do not fit, and its frame cache compares only the first and
    the last row: a new copy and an empty frame cache, only when the rows or the width change."""
    shown = main_scope.data.setdefault('tables_shown', {})
    name = f"{main_scope.id}_{tab_name}"
    signature = (signature, screenState.screen_size.x)
    if name not in shown or shown[name][0] != signature:
        shown[name] = (signature, [list(row) for row in rows])
        if name in screenState.scopes:
            screenState.scopes[name].data['cached_data_table'] = None
            screenState.scopes[name].data['column_sizes'] = None
    return shown[name][1]


def open_block_coin(scope: Scope, screenState: ScreenState, coin_name: str = None):
    if coin_name:
        ScopeActions.open_coin_record(scope, screenState, coin_name)


def open_spend_bundle(scope: Scope, screenState: ScreenState, tx_id: str = None):
    if tx_id:
        ScopeActions.open_transaction(scope, screenState, tx_id)


def open_block_puzzle_coins(scope: Scope, screenState: ScreenState, name: str, height: int, coins: list):
    """Enter on a row of the PUZZLE TYPES tab of a block that is several puzzles with one name:
    the list of its coins, to choose the puzzle to open. coins: (coin id, amount, fingerprint)"""
    return open_child_screen(scope, screenState, f"{scope.main_scope.name}_puzzle_coins", screen_block_puzzle_coins,
                             name=name, height=height, coins=coins)


BLOCK_PUZZLE_COINS_LEGEND = ['puzzle', 'amount', 'coin id', 'layers']
BLOCK_PUZZLE_COINS_WIDTHS = [None, None, 15, None]


def screen_block_puzzle_coins(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """The coins a block spent with one puzzle type that is several puzzles (layered puzzle
    fingerprints): a row per coin, its puzzle numbered. Enter opens the puzzle view of the coin's
    puzzle, when the puzzle is in the catalog"""
    height = screenState.screen_size.y
    width = screenState.screen_size.x

    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()

    win = createFullSubWin(stdscr, screenState, height, width)
    win.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))
    main_win_size = UIgraph.Point(win.getmaxyx()[1], win.getmaxyx()[0])

    C_background = screenState.colors["background"]
    P_text = screenState.colorPairs["body"]
    P_title = screenState.colorPairs["xch"]

    name, block_height, coins = (main_scope.data[k] for k in ('name', 'height', 'coins'))
    title = 'puzzle type'
    pos = UIgraph.Point(1, 1)
    ELEMENTS.create_text_double_space(win, screenState, pos, title, P_title, C_background, 3, True)
    put_text(win, pos + UIgraph.Point(len(title) + 6, 1), name, P_text, True)
    pos += UIgraph.Point(0, 3)

    # the puzzles numbered in the order of their first coin, the biggest coins first
    coins = sorted(coins, key=lambda c: -(c[1] or 0))
    numbers = {}
    for _, _, fingerprint in coins:
        numbers.setdefault(fingerprint, len(numbers) + 1)
    coins.sort(key=lambda c: numbers[c[2]])
    put_text(win, pos, f"block {block_height:,} | {len(coins):,} coins | {len(numbers)} puzzles with this name", P_text)
    pos += UIgraph.Point(0, 2)

    rows, links = [], []
    for coin_id, amount, fingerprint in coins:
        in_catalog = fingerprint and SCAN.CATALOG.get(fingerprint) is not None
        layers = ' '.join(h[:8] for h in fingerprint.split('|')) if fingerprint else '-'
        rows.append([str(numbers[fingerprint]), UTILS.human_amount(amount) if amount is not None else '-',
                     f"0x{coin_id}", layers])
        links.append(('puzzle', fingerprint) if in_catalog else None)
    if not all(links):
        screenState.help_notes.append("an underlined puzzle is in the catalog: enter opens it")

    tab_name = 'block_puzzle_coins'
    # esc goes back to the block
    tab_scope = list_tab_scope(screenState, main_scope, tab_name, open_link)
    link_footer(screenState, f"{main_scope.id}_{tab_name}", links)
    # every row a link: no underline (rule 17)
    attrs = None if all(links) else link_cell_attrs(links, column=0)
    ELEMENTS.create_table(win, screenState, main_scope, tab_name, ELEMENTS.TableSource(rows, links),
                          ELEMENTS.TableLook(list(BLOCK_PUZZLE_COINS_LEGEND), list(BLOCK_PUZZLE_COINS_WIDTHS),
                                             cell_attrs=attrs),
                          pos, UIgraph.Point(main_win_size.x - 2, max(main_win_size.y - pos.y - 2, 5)),
                          keyboardState, open_link, prepped_scope=tab_scope)


# how far ctrl-←→ looks for a transaction block in the loaded chunks (one in ~3 blocks is one)
TX_BLOCK_JUMP_MAX = 100


def jump_to_transaction_block(main_scope: Scope, blocks_loader: WDB.DataChunkLoader, height_last_block: int,
                              direction: int, keyboardState: KeyboardState):
    """Select the next transaction block in a direction (+1: higher, as ← on the band; -1: lower).
    Past the peak (the separator and the mempool blocks) it is a plain one step move. When no
    transaction block is in the loaded blocks, the selection does not move"""
    height = main_scope.cursor_x
    if height_last_block is None:
        return
    if height is None or height > height_last_block or height + direction > height_last_block:
        if direction > 0:
            keyboardState.moveLeft = True
        else:
            keyboardState.moveRight = True
        return
    for step in range(1, TX_BLOCK_JUMP_MAX + 1):
        h = height + direction * step
        if h < 0 or h > height_last_block:
            return
        block = blocks_loader.get_item_by_idx(h)
        if block is None or block.height != h:
            return  # not loaded: do not guess
        if block.is_transaction_block:
            main_scope.cursor_x = h
            return


def go_to_block(scope_go_to: Scope, main_scope: Scope, block_band_scope: Scope, blocks_loader: WDB.DataChunkLoader,
                height_last_block: int, screenState: ScreenState):
    """When enter is pressed in the go to block prompt, select the height or the hash written
    (main_scope.cursor_x), and move the block band there if there is one (block_band_scope)"""
    if not scope_go_to.data.get('pressed_enter'):
        return
    scope_go_to.data['pressed_enter'] = False
    prompt = scope_go_to.data['prompt']
    input_type = UTILS.classify_number(prompt)
    height = None

    match input_type:
        case 'int':
            input = int(prompt)
            if input <= height_last_block and input >= 0:
                height = input
            else:
                scope_go_to.data['valid_data'] = False
                scope_go_to.data["invalid_data_message"] = 'height out of range'

        case 'hex':

            prompt = prompt.removeprefix("0x").removeprefix("0X")
            if len(prompt) == 64:
                hash = bytes32.fromhex(prompt)
                conn = blocks_loader.create_sql_conneciton()
                try:
                    table = 'full_blocks'
                    fetcher = WDB.make_sql_fetcher(table)
                    block = fetcher(conn, 0, 1, filters={'header_hash':hash})
                    if len(block) < 1:
                        scope_go_to.data['valid_data'] = False
                        scope_go_to.data["invalid_data_message"] = 'hash not found'
                    else:
                        height = block[0][2]  # from the tuple select the third element > block_height
                except Exception as e:
                    logging(debug_logger, "DEBUG", f"block band validate input{e}")
                    UTILS.logging_traceback("BLOCK_BAND")
                finally:
                    conn.close()
            else:
                scope_go_to.data['valid_data'] = False
                scope_go_to.data["invalid_data_message"] = 'hash must be 32 bytes'

        case 'invalid':
            scope_go_to.data['valid_data'] = False
            scope_go_to.data["invalid_data_message"] = 'invalid input. Use int or hash'

    if height or height == 0:
        scope_go_to.data['prompt'] = ''
        scope_go_to.data['cursor'] = 0
        select_block_height(main_scope, block_band_scope, blocks_loader, height, height_last_block)
        ScopeActions.select_next_scope(scope_go_to, screenState)


def select_block_height(main_scope: Scope, block_band_scope: Scope, blocks_loader: WDB.DataChunkLoader,
                        height: int, height_last_block: int):
    """Select the block at height (main_scope.cursor_x), and move the block band there if there is
    one (block_band_scope)"""
    main_scope.cursor_x = height
    if block_band_scope is not None:
        blocks_loader.update_offset(height)
        blocks_loader.start_updater_thread()
        # offset selected block on the right if possible
        right_block_offset = 2
        if height_last_block - height < right_block_offset:
            right_block_offset = 0
        block_band_scope.data["idx_last_item"] = height + right_block_offset


# EXPLORING: UI tests (internal/ui-tests.md)
BLOCK_COLORS_KEY = 'c'  # pressed BLOCK_COLORS_PRESSES times in the blocks view: the block colors screen
BLOCK_COLORS_PRESSES = 3
BLOCK_COLORS_WITHIN = 1.5  # seconds between the first and the last press


def open_block_colors(main_scope: Scope, screenState: ScreenState, keyboardState: KeyboardState) -> bool:
    """c three times in the blocks view (not while typing in a prompt) opens the block colors
    screen, the palettes of the band. It is in no menu. True when it opened"""
    pressed = keyboardState.keys.count(BLOCK_COLORS_KEY)  # a fast typist sends them in one frame
    if not pressed or screenState.activeScope.mode == TYPES.ScopeMode.INSERT:
        return False
    now = time.time()
    presses = [t for t in main_scope.data.get('block_colors_presses', []) if now - t < BLOCK_COLORS_WITHIN]
    presses += [now] * pressed
    main_scope.data['block_colors_presses'] = presses
    if len(presses) < BLOCK_COLORS_PRESSES:
        return False
    main_scope.data['block_colors_presses'] = []
    open_child_screen(screenState.activeScope, screenState, f"{main_scope.name}_block_colors", screen_block_colors_test)
    return True


BLOCK_BAND_COMPACT_BELOW = 21  # rows the table under the full band would get: below, the compact band


def screen_blocks(stdscr, keyboardState: KeyboardState, screenState: ScreenState, fullNodeState: FullNodeState, figlet=False):

    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()

    if open_block_colors(main_scope, screenState, keyboardState):
        return

    full_node_meta: FullNodeMeta = fullNodeState.deepcopy_meta()

    height_last_block = full_node_meta.peak_height

    SCAN.MEMPOOL_SCANNER.want_fast()
    mempool_blocks = SCAN.mempool_blocks(SCAN.MEMPOOL_SCANNER.snapshot())

    # load blocks
    with fullNodeState.lock:
        blocks_loader: WDB.DataChunkLoader = fullNodeState.blocks_loader

    ### colors
    P_text = screenState.colorPairs["body"]
    P_foot = screenState.colorPairs["footer"]
    P_synced = screenState.colorPairs["block_band_synced"]
    P_syncing = screenState.colorPairs["block_band_syncing"]
    P_no_sync = screenState.colorPairs["block_band_no_sync"]

    ### sub win
    height = screenState.screen_size.y
    width = screenState.screen_size.x

    if 'peak_timestamp' not in main_scope.data:
        main_scope.data["peak_timestamp"] = "–"  # until a transaction block is the peak

    node_data = createFullSubWin(stdscr, screenState, height, width)
    node_data.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))

    pos = UIgraph.Point(2,1)
    main_win_size = node_data.getmaxyx()
    main_win_size = UIgraph.Point(main_win_size[1], main_win_size[0])
    block_band_size = UIgraph.Point(main_win_size.x - pos.x * 2, ELEMENTS.BLOCK_BAND_ROWS)

    # node data
    genesis_challenge = full_node_meta.genesis_challenge
    network_name = full_node_meta.network_name
    difficulty = full_node_meta.difficulty
    synced = full_node_meta.synced
    sync_mode = full_node_meta.sync_mode
    sub_slot_iters = full_node_meta.sub_slot_iters
    space = full_node_meta.net_space
    node_id = full_node_meta.node_id
    peak_height = full_node_meta.peak_height
    # only transaction blocks have a timestamp: on another peak, the time of the last one seen
    peak_timestamp = full_node_meta.peak_timestamp
    if peak_timestamp:
        peak_timestamp = datetime.fromtimestamp(peak_timestamp).strftime('%Y-%m-%d %H:%M:%S')
        main_scope.data["peak_timestamp"] = peak_timestamp
    else:
        peak_timestamp = main_scope.data["peak_timestamp"]

    ### node summary
    local = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    sync_status = "synced"
    peak_height_header = peak_height

    P_header = P_synced
    if not synced:
        if sync_mode:
            P_header = P_syncing
            sync_status = "syncing"
        else:
            P_header = P_no_sync
            sync_status = "not syncing"

        sync_max_block = full_node_meta.sync_tip_height
        sync_current_block = full_node_meta.sync_progress_height
        peak_height_header = f"{sync_current_block}/{sync_max_block} ({sync_max_block - sync_current_block} behind)"


    local_time = f"local time: {local}"
    chain_time = f"chain time: {peak_timestamp}"

    # by importance: what does not fit the width is dropped from the end
    text_list = []
    text_list.append(f"peak: {peak_height_header}")
    text_list.append(f"sync status: {sync_status}")
    text_list.append(f"netspace: {space[0]:.3f}{space[1]}")
    text_list.append(f"network: {network_name}")

    spacing = ' ' * 4
    tot_len = len(local_time + spacing)
    text = ''
    for i in text_list:
        tot_len += len(str(i))
        if tot_len < block_band_size.x:
            text = text + str(i) + spacing

    ELEMENTS.create_text(node_data, pos, ' ' * block_band_size.x, P_header, True, inv_color=True)
    ELEMENTS.create_text(node_data, pos, text, P_header, True, inv_color=True)
    ELEMENTS.create_text_aligned(node_data, pos, f"chain time: {peak_timestamp}", P_header, align_h=2, bold=True, inv_color=True)
    # local/chain time superimposition
    pos_local = pos + UIgraph.Point(0, 1)
    ELEMENTS.create_text_aligned(node_data, pos_local, f"local time: {local}", P_text, align_h=2, bold=True, inv_color=False)
    pos += UIgraph.Point(0, 2)

    pre_text = "go to block: "
    prompt_lenght = min(80, width - 4)
    scope_go_to = ELEMENTS.create_prompt(node_data, screenState, keyboardState, main_scope, 'go to block', pos,
                                         pre_text, prompt_lenght, P_text, True, False, custom_scope_function=ScopeActions.press_enter)
    pos += UIgraph.Point(0,3)

    # on a small terminal the compact band, so the table under it keeps some rows
    rows_under_full_band = main_win_size.y - pos.y - ELEMENTS.BLOCK_BAND_ROWS - 3
    if rows_under_full_band < BLOCK_BAND_COMPACT_BELOW:
        block_band_size = UIgraph.Point(block_band_size.x, ELEMENTS.BLOCK_BAND_COMPACT_ROWS)

    ### ←→ move the band only from the band and the go to block prompt, on the tabs they switch
    ### the tab. The keys are applied after the screen: take them away from main_scope.cursor_x
    block_tab_names = [name for _, name in BLOCK_TABS]
    tab_was_selected = False
    tab_step = 0
    selected_scope = main_scope.sub_scope_selected
    if (screenState.activeScope is main_scope and selected_scope is not None
            and selected_scope is not scope_go_to and selected_scope.name != 'block_band'):
        if selected_scope.name.removeprefix(f"{main_scope.id}_") in block_tab_names:
            tab_was_selected = True
            tab_step = int(keyboardState.moveRight) - int(keyboardState.moveLeft)
        keyboardState.moveLeft = False
        keyboardState.moveRight = False

    if synced:  # the band shows the mempool blocks (SCAN.mempool_blocks)
        screenState.help_notes.append("the mempool blocks are an estimate: the transactions by fee per cost, the highest "
                                      "first, each block takes them in order until the next one does not fit (a farmer "
                                      "can skip it and take a smaller one)")

    ### ctrl-←→ (ctrl-h, ctrl-l): to the next transaction block, over the others
    if blocks_loader is not None and screenState.activeScope is main_scope and not tab_was_selected:
        screenState.footer_text += "| next tx block=ctrl ←→ "
        if keyboardState.jumpLeft or keyboardState.jumpRight:
            jump_to_transaction_block(main_scope, blocks_loader, height_last_block,
                                      1 if keyboardState.jumpLeft else -1, keyboardState)

    ### block band
    block_band_scope = None
    if blocks_loader is not None:

        block_band_scope = ELEMENTS.create_block_band(stdscr, keyboardState, screenState, main_scope,
                                                      "block_band", pos, block_band_size, mempool_blocks,
                                                      blocks_loader, height_last_block, synced)

        go_to_block(scope_go_to, main_scope, block_band_scope, blocks_loader, height_last_block, screenState)
        # a link to a block (rule 17, open_block): the band goes there
        go_height = main_scope.data.pop('go_to_height', None)
        if go_height is not None and 0 <= go_height <= height_last_block:
            select_block_height(main_scope, block_band_scope, blocks_loader, go_height, height_last_block)


    pos += UIgraph.Point(0, block_band_size.y + 0)

    # show data

    tables_drawn = []
    idx_mempool_block = main_scope.cursor_x - (height_last_block + 2)  # after the peak and the separator

    # each view under the band (mempool block, peak, block) has its tables on other rows: when the
    # view changes, ncurses sees the same lines moved, scrolls the terminal and a band flashes in
    # the table colors. redrawln makes it send the lines again instead (rule 13)
    if block_band_scope is None:
        view = None
    elif synced and 0 <= idx_mempool_block < len(mempool_blocks):
        view = 'mempool'
    else:
        view = 'peak' if block_band_scope.data['on_peak'] else 'block'
    view = (view, block_band_size.y)
    if main_scope.data.get('drawn_view', view) != view:
        try:
            stdscr.redrawln(0, stdscr.getmaxyx()[0])
        except curses.error:
            pass
    main_scope.data['drawn_view'] = view

    if block_band_scope is None:
        pass  # no blocks DB
    elif synced and 0 <= idx_mempool_block < len(mempool_blocks):
        mempool_block: WDB.MempoolBlock = mempool_blocks[idx_mempool_block]
        now = time.time()
        screenState.help_notes.append("a mempool block: its transactions, the highest fee per cost first")
        max_y = main_win_size.y - pos.y - 3
        if max_y > 4:
            tx_ids = [tx.tx_id for tx in mempool_block.transactions]
            # after the cost, how much of a block it takes
            rows = [row[:3] + [f"{tx.cost / BLOCK_MAX_COST * 100:.2f}%"] + row[3:]
                    for tx, row in ((tx, mempool_tx_row(tx, now)) for tx in mempool_block.transactions)]
            table = table_for_tab(main_scope, screenState, MEMPOOL_BLOCK_TXS_TAB, (tx_ids, int(now)), rows)
            txs_scope = ELEMENTS.create_tab(node_data,
                                            screenState,
                                            main_scope,
                                            MEMPOOL_BLOCK_TXS_TAB,
                                            table,
                                            tx_ids or None,
                                            None,
                                            False,
                                            pos,
                                            UIgraph.Point(main_win_size.x - pos.x - 1, max_y),
                                            keyboardState,
                                            open_spend_bundle,
                                            True,
                                            False,
                                            MEMPOOL_TX_LEGEND[:3] + ['% of block'] + MEMPOOL_TX_LEGEND[3:],
                                            mempool_block_widths(main_win_size.x))
            txs_scope.exec_esc = ScopeActions.exit_scope
            tables_drawn.append(txs_scope)

    elif block_band_scope.data['on_peak']:

        # chia show data
        chia_show_data = []
        chia_show_label = []

        chia_show_label.append("node id")
        chia_show_data.append(node_id)

        chia_show_label.append("port")
        chia_show_data.append(full_node_port)

        chia_show_label.append("rpc port")
        chia_show_data.append(full_node_rpc_port)

        chia_show_label.append("genesis challenge")
        chia_show_data.append(genesis_challenge)

        peak_hash = full_node_meta.peak_header_hash

        if synced:
            chia_show_label.append("status")
            chia_show_data.append("synced")


        elif peak_height is not None and sync_mode:
            sync_max_block = full_node_meta.sync_tip_height
            sync_current_block = full_node_meta.sync_progress_height

            chia_show_label.append("status")
            chia_show_data.append(f"syncing {sync_current_block}/{sync_max_block}")

            chia_show_label.append("behind")
            chia_show_data.append(f"{sync_max_block - sync_current_block}")

        elif peak_height is not None:
            chia_show_label.append("status")
            chia_show_data.append("not synced")

        else:
            chia_show_label.append("searching for an initial chain")
            chia_show_data.append("You may be able to expedite with 'chia peer full_node -a host:port' using a known node.")

            chia_show_label.append(f"finished challenge")
            chia_show_data.append(full_node_meta.finished_challenge_slot_hashes)

            chia_show_label.append("infused")
            chia_show_data.append(full_node_meta.finished_infused_challenge_slot_hashes)

            chia_show_label.append("reward")
            chia_show_data.append(full_node_meta.finished_reward_slot_hashes)

            chia_show_label.append(f"prev hash")
            chia_show_data.append(full_node_meta.prev_hash)

            chia_show_label.append(f"prev transaction hash")
            chia_show_data.append(full_node_meta.prev_transaction_block_hash)

        if peak_height is not None:
            chia_show_label.append("peak hash")
            chia_show_data.append(peak_hash)

            chia_show_label.append("peak time")
            chia_show_data.append(peak_timestamp)

            chia_show_label.append("peak height")
            chia_show_data.append(peak_height)

            chia_show_label.append(f"netspace ({space[1].strip()})")
            chia_show_data.append(f"{space[0]:.4f}")


            chia_show_label.append("difficulty")
            chia_show_data.append(difficulty)

            chia_show_label.append("vdf sub-slot iterations")
            chia_show_data.append(sub_slot_iters)

        chia_show = [chia_show_label, chia_show_data]
        legend = ["chia show -s", ""]
        tab_size = UIgraph.Point(80, len(chia_show_data) + 1)

        ELEMENTS.create_tab(node_data,
                            screenState,
                            main_scope,
                            "chia_show_s",
                            chia_show,
                            None,
                            None,
                            True,
                            pos,
                            tab_size,
                            keyboardState,
                            ScopeActions.exit_scope,
                            False,
                            False,)

        pos += UIgraph.Point(0, len(chia_show_data) + 2)

        # last 10 block; None for the ones not loaded yet
        last_10_blocks = [[],[],[]]
        for h in range(int(peak_height), int(peak_height) - 10, -1):
            curr_block: WDB.BlockState = blocks_loader.get_item_by_idx(h) if h >= 0 else None
            last_10_blocks[0].append(h if curr_block is not None else None)
            last_10_blocks[1].append(curr_block.header_hash if curr_block is not None else None)
            if curr_block is None:
                last_10_blocks[2].append(None)
            else:
                last_10_blocks[2].append("trx" if curr_block.is_transaction_block else "")

        block_legend = ['height', 'header hash', 'block type']
        max_y = main_win_size.y - pos.y - 3
        if max_y > 4:
            tab_size = UIgraph.Point(80, max_y)

            ELEMENTS.create_tab(node_data,
                                screenState,
                                main_scope,
                                "last_blocks",
                                last_10_blocks,
                                None,
                                None,
                                True,
                                pos,
                                tab_size,
                                keyboardState,
                                ScopeActions.exit_scope,
                                False,
                                False,
                                block_legend)

    else:

        block_legend = ['property', 'value']
        pos_tab_title = pos
        pos += UIgraph.Point(0, 2)  # the tab titles touch the table
        max_y = main_win_size.y - pos.y - 3
        tab_size = UIgraph.Point(80, max_y)
        if main_scope.cursor_x == -1:
            blocks_loader.update_offset(0)
            zero_block: WDB.BlockState = blocks_loader.get_current_item()
            current_block = zero_block.operational_error() if zero_block is not None else None
        else:
            current_block: WDB.BlockState = blocks_loader.get_current_item()

        if current_block is None:
            # the loader has not read the selected block yet (e.g. after a jump or a new peak)
            block_data = [['block'], ['loading...']]
        elif main_scope.cursor_x == -1:
            block_data = current_block.b_block_to_2d_list()
        else:
            block_data = current_block.block_state_to_2d_list()

        # the block before the first has no coins (cursor -1)
        coins_block = current_block if main_scope.cursor_x != -1 else None
        if main_scope.cursor_x == -1:
            tab_rows = {}
        elif current_block is None:
            tab_rows = None  # still loading
        else:
            tab_rows = selected_block_tab_rows(main_scope, screenState, coins_block, blocks_loader)

        ### tabs: ←→ when they are selected, tab also from inside the table
        tab_names = [name for _, name in BLOCK_TABS]
        table_name = main_scope.data.get('block_tab', 'current_bloc')
        if table_name not in tab_names:
            table_name = 'current_bloc'
        previous_table = screenState.scopes.get(f"{main_scope.id}_{table_name}")
        in_previous_table = previous_table is not None and screenState.activeScope is previous_table
        if in_previous_table:
            screenState.footer_text += "| switch tab=tab "
        if tab_was_selected:
            screenState.footer_text += "| switch tab=←→ "
        if '\t' in keyboardState.keys and screenState.activeScope.mode != TYPES.ScopeMode.INSERT:
            tab_step = 1
        if tab_step:
            table_name = tab_names[(tab_names.index(table_name) + tab_step) % len(tab_names)]
            main_scope.data['block_tab'] = table_name

        tab_scope = None
        if max_y <= 4:
            pass  # no room for a table
        elif table_name == 'current_bloc':
            # the rows that open something (rule 17): underlined, enter opens them
            links = block_details_links(block_data)
            link_footer(screenState, f"{main_scope.id}_current_bloc", links)
            tab_scope = ELEMENTS.create_table(node_data, screenState, main_scope, "current_bloc",
                                              ELEMENTS.TableSource(block_data, links or None, transpose=True),
                                              ELEMENTS.TableLook(block_legend, cell_attrs=link_cell_attrs(links)),
                                              pos, tab_size, keyboardState, open_link)
        else:
            legend = BLOCK_BUNDLES_LEGEND if table_name == 'block_spend_bundles' else BLOCK_COINS_LEGEND.get(table_name, BLOCK_PUZZLE_TYPES_LEGEND)
            keys = None
            if tab_rows is None:
                rows = [['loading...'] + [''] * (len(legend) - 1)]
                signature = 'loading'
            elif 'error' in tab_rows:
                rows = [[f"error: {tab_rows['error']}"] + [''] * (len(legend) - 1)]
                signature = 'error'
            else:
                rows, keys = tab_rows.get(table_name, ([], None))
                # the rows are read again from time to time, a coin can be spent later
                signature = (coins_block.header_hash, id(rows)) if coins_block else 'no coins'
            table = table_for_tab(main_scope, screenState, table_name, signature, rows)
            if table_name == 'block_puzzle_types':
                # a puzzle type that is one puzzle of the catalog opens its puzzle view (rule 17)
                links = list(keys) if keys else [None] * len(table)
                link_footer(screenState, f"{main_scope.id}_{table_name}", links)
                tab_scope = ELEMENTS.create_table(node_data, screenState, main_scope, table_name,
                                                  ELEMENTS.TableSource(table, links),
                                                  ELEMENTS.TableLook(list(legend),
                                                                     cell_attrs=link_cell_attrs(links, column=0)),
                                                  pos, tab_size, keyboardState, open_link)
            else:
                activation = open_spend_bundle if table_name == 'block_spend_bundles' else open_block_coin
                widths = (widths_between([None, 18, None, None, None, None], [None, 48, None, None, None, None],
                                         160, main_win_size.x)
                          if table_name == 'block_spend_bundles' else None)
                tab_scope = ELEMENTS.create_table(node_data, screenState, main_scope, table_name,
                                                  ELEMENTS.TableSource(table, keys or None),
                                                  ELEMENTS.TableLook(list(legend), widths=widths),
                                                  pos, tab_size, keyboardState, activation)

        # a link to a coin of this block (rule 17, open_block): its row selected, the table active
        coin_to_select = main_scope.data.get('select_coin')
        if coin_to_select and tab_scope is not None and table_name in ('block_coins_added', 'block_coins_removed'):
            row_keys = (tab_rows or {}).get(table_name, ([], None))[1] or []
            if coin_to_select in row_keys:
                tab_scope.cursor = row_keys.index(coin_to_select)
                screenState.activeScope = tab_scope
                main_scope.sub_scope_selected = tab_scope
                main_scope.data.pop('select_coin')

        if tab_scope is not None:
            # esc keeps the table selected, so ←→ go on switching the tabs
            tab_scope.exec_esc = ScopeActions.exit_scope
            tables_drawn.append(tab_scope)
            if in_previous_table:
                screenState.activeScope = tab_scope
            if tab_was_selected:
                main_scope.sub_scope_selected = tab_scope  # the table of the tab just opened

        ### tab titles, after the table: the line under the selected one replaces its top border
        titles = []
        for title, name in BLOCK_TABS:
            text = f" {title} "
            if name in BLOCK_TABS_WITH_COUNT:
                # a fixed width, also while loading: the titles do not move from block to block
                count = tab_rows.get(f"{name}_count", len(tab_rows[name][0])) if tab_rows and name in tab_rows else None
                text = f" {title} {tab_count_text(count)} "
            titles.append(text)
        # 5 tabs need 91 columns: they scroll at 80
        ELEMENTS.create_tab_titles(node_data, screenState, main_scope, pos_tab_title, titles,
                                   tab_names.index(table_name), main_win_size.x - pos_tab_title.x - 1)

    # a table that is not drawn anymore (a new block took the mempool block, another view of the
    # band) can not stay active: nothing would show it and the keys would go nowhere
    block_tables = [f"{main_scope.id}_{name}" for _, name in BLOCK_TABS] + [f"{main_scope.id}_{MEMPOOL_BLOCK_TXS_TAB}"]
    if screenState.activeScope.name in block_tables and screenState.activeScope not in tables_drawn:
        screenState.activeScope = main_scope


    # run copy/paste action or other pending stuffs
    if len(screenState.pending_action) > 0:
        for i, fn in screenState.pending_action:
            fn()
        screenState.pending_action = []


VDF_BLOCKS_AROUND = 160  # blocks loaded on each side of the selected one, about 5 sub-slots
VDF_FULL_FROM_ROWS = 52  # terminal rows for the full graph (it needs 44, the tabs some more); below, the compact one
VDF_TABS_FROM_ROWS = 33  # terminal rows for the tabs under the compact graph; below, enter on the graph shows them
VDF_DETAILS_AROUND = 3  # VDFs loaded also for the blocks next to the selected one, so ←→ find them ready
VDF_DETAILS_KEPT = 200  # VDFs of blocks kept in memory


def start_vdf_chains_load(main_scope: Scope, screenState: ScreenState, blocks_loader: WDB.DataChunkLoader,
                          center_height: int, selected_height, peak_height: int):
    """Load in a thread the blocks around center_height (block records only) and the VDFs of the
    selected block and of the VDF_DETAILS_AROUND blocks on each side (data['vdf_details']: height ->
    WDB.load_block_vdfs). Nothing to do if they are loaded already, or if a load is running."""
    data = main_scope.data
    if data.get('vdf_loading'):
        return

    points = data.get('vdf_points', {})
    details = data.get('vdf_details', {})
    if data.get('vdf_peak') != peak_height:
        # the last blocks can change with a reorg, load them again
        points = {h: p for h, p in points.items() if h < peak_height - 10}
        details = {h: d for h, d in details.items() if h < peak_height - 10}
        data['vdf_points'] = points
        data['vdf_details'] = details
        data['vdf_peak'] = peak_height

    start = max(0, center_height - VDF_BLOCKS_AROUND)
    end = min(peak_height, center_height + VDF_BLOCKS_AROUND)
    missing = [h for h in range(start, end + 1) if h not in points]

    missing_details = []
    if selected_height is not None:
        # the selected block first
        around = sorted(range(max(0, selected_height - VDF_DETAILS_AROUND),
                              min(peak_height, selected_height + VDF_DETAILS_AROUND) + 1),
                        key=lambda h: abs(h - selected_height))
        missing_details = [h for h in around if h not in details]

    if not missing and not missing_details:
        return
    data['vdf_loading'] = True

    def load():
        conn = blocks_loader.create_sql_conneciton()
        try:
            new_points = dict(points) if len(points) < 5000 else {}
            if missing:
                new_points.update(WDB.load_vdf_block_points(conn, min(missing), max(missing)))
                data['vdf_points'] = new_points

            if missing_details:
                new_details = dict(details)
                if len(new_details) > VDF_DETAILS_KEPT:
                    new_details = {h: d for h, d in new_details.items()
                                   if abs(h - selected_height) <= VDF_DETAILS_KEPT // 2}
                for h in missing_details:
                    new_details[h] = WDB.load_block_vdfs(conn, h)
                    data['vdf_details'] = dict(new_details)  # the selected one is shown before the others load
            data['vdf_error'] = None
        except Exception as e:
            logging(debug_logger, "DEBUG", f"vdf chains ERROR {e}")
            UTILS.logging_traceback("VDF CHAINS")
            data['vdf_error'] = f"vdf chains error: {e}"
        finally:
            conn.close()
            data['vdf_loading'] = False

    _start_screen_thread(screenState, "loading vdf chains", load)


VDF_SEARCH_NAMES = {'overflow': "overflow block", 'long_slot': "slot of 2+ sub-slots"}


def open_vdf_tabs(scope: Scope, screen_state: ScreenState, *args):
    """Enter on the graph when the tabs are hidden: the VDF and legend tabs in its place, the vdf one selected"""
    main_scope = scope.main_scope
    main_scope.data['vdf_tabs_open'] = True
    main_scope.data['vdf_select'] = f"{main_scope.id}_vdf_{('table', 'legend')[main_scope.data.get('vdf_tab', 0)]}"
    screen_state.activeScope = main_scope


def close_vdf_tabs(scope: Scope, screen_state: ScreenState, *args):
    """Esc on the screen while the tabs are open: back to the graph, selected"""
    scope.data['vdf_tabs_open'] = False
    scope.data['vdf_select'] = f"{scope.id}_vdf_graph"
    screen_state.activeScope = scope


def start_vdf_search(data: dict, screenState: ScreenState, blocks_loader: WDB.DataChunkLoader, kind: str,
                     before_height: int):
    """Find in a thread the newest block of kind (WDB.find_previous_vdf_block) under before_height.
    data['vdf_search']: the kind while it runs; data['vdf_found']: the height found, the screen
    selects it; data['vdf_search_msg']: what to show when nothing is found or on error."""
    data['vdf_search'] = kind
    data['vdf_search_msg'] = None
    max_blocks = 50_000

    def search():
        conn = blocks_loader.create_sql_conneciton()
        try:
            height = WDB.find_previous_vdf_block(conn, before_height, kind, max_blocks)
            if height is None:
                data['vdf_search_msg'] = f"no {VDF_SEARCH_NAMES[kind]} in the {max_blocks:,} blocks before {before_height:,}"
            else:
                data['vdf_found'] = height
        except Exception as e:
            logging(debug_logger, "DEBUG", f"vdf search ERROR {e}")
            UTILS.logging_traceback("VDF SEARCH")
            data['vdf_search_msg'] = f"search error: {e}"
        finally:
            conn.close()
            data['vdf_search'] = None

    _start_screen_thread(screenState, "vdf search", search)


def vdf_sub_slots_around(points: dict, center_height: int, peak_height: int):
    """Sub-slots of the consecutive loaded blocks around center_height. The first and last
    sub-slots can miss some blocks, so they are removed (the last one is kept at the peak)."""
    if center_height not in points:
        return []
    first = center_height
    while first - 1 in points:
        first -= 1
    last = center_height
    while last + 1 in points:
        last += 1
    sub_slots = WDB.build_vdf_sub_slots([points[h] for h in range(first, last + 1)])
    if first > 0 and len(sub_slots) > 1:
        sub_slots = sub_slots[1:]
    if last < peak_height and len(sub_slots) > 1:
        sub_slots = sub_slots[:-1]
    return sub_slots


def screen_blocks_vdf(stdscr, keyboardState: KeyboardState, screenState: ScreenState, fullNodeState: FullNodeState, figlet=False):
    """The blocks on a real time axis, the slots, the sub-slots and the three VDF chains (challenge,
    infused challenge and reward), and the VDFs of the selected block.
    main_scope.cursor_x is the height of the selected block; on the peak it follows the new peaks.
    Below VDF_FULL_FROM_ROWS terminal rows the graph is compact, below VDF_TABS_FROM_ROWS also the
    VDF and legend tabs are hidden: enter on the graph shows
    them in its place, esc goes back to the graph"""

    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()
    data = main_scope.data

    full_node_meta: FullNodeMeta = fullNodeState.deepcopy_meta()
    height_last_block = full_node_meta.peak_height
    with fullNodeState.lock:
        blocks_loader: WDB.DataChunkLoader = fullNodeState.blocks_loader  # only for its DB connection

    C_background = screenState.colors["background"]
    P_text = screenState.colorPairs["body"]
    P_error = screenState.colorPairs["error"]
    P_title_selected = screenState.colorPairs["xch"]
    P_overflow = screenState.colorPairs["vdf_overflow"]

    height = screenState.screen_size.y
    width = screenState.screen_size.x
    win = createFullSubWin(stdscr, screenState, height, width)
    win.bkgd(' ', curses.color_pair(P_text))

    main_win_size = win.getmaxyx()
    main_win_size = UIgraph.Point(main_win_size[1], main_win_size[0])
    pos = UIgraph.Point(1, 1)

    ELEMENTS.create_text_double_space(win, screenState, pos, 'blocks and vdf chains', P_title_selected, C_background,
                                      3, True, inv_color=False)
    pos += UIgraph.Point(0, 3)

    if blocks_loader is None or height_last_block is None:
        ELEMENTS.create_text(win, pos, "no blocks: the node is not reachable", P_error, bold=True)
        return

    pre_text = "go to block: "
    prompt_lenght = min(80, width - 4)
    scope_go_to = ELEMENTS.create_prompt(win, screenState, keyboardState, main_scope, 'go to block vdf', pos,
                                         pre_text, prompt_lenght, P_text, True, False,
                                         custom_scope_function=ScopeActions.press_enter)
    pos += UIgraph.Point(0, 2)  # a row for the frame of the selected prompt

    # the graph is an element of its own: enter goes into it, then ←→ select a block (newest on
    # the left) and home goes back to the peak; graph_scope.cursor_x is the selected height.
    # A block is always selected: on the peak it follows the new peaks, elsewhere it stays
    graph_name = f"{main_scope.id}_vdf_graph"
    if graph_name not in screenState.scopes:
        graph_scope = Scope(graph_name, main_scope.screen, screenState)
        graph_scope.parent_scope = main_scope
        graph_scope.main_scope = main_scope
        graph_scope.exec = ScopeActions.activate_scope
        graph_scope.exec_own = ScopeActions.activate_scope
        graph_scope.keyboard_exec = KEYBOARD.block_band_execution
        graph_scope.cursor_x = height_last_block
        main_scope.cursor = 1  # the graph is selected when the screen opens
    graph_scope: Scope = screenState.scopes[graph_name]
    compact = stdscr.getmaxyx()[0] < VDF_FULL_FROM_ROWS
    tabs_hidden = stdscr.getmaxyx()[0] < VDF_TABS_FROM_ROWS
    if not tabs_hidden or screenState.activeScope is graph_scope:
        data['vdf_tabs_open'] = False
    tabs_open = data.get('vdf_tabs_open', False)
    # tabs hidden: enter on the graph (selected or entered) opens the tabs, esc on the screen closes
    # them; ←→ select the block also with the graph only selected
    graph_scope.exec = graph_scope.exec_own = open_vdf_tabs if tabs_hidden else ScopeActions.activate_scope
    if 'vdf_main_esc' not in data:
        data['vdf_main_esc'] = main_scope.exec_esc
    main_scope.exec_esc = close_vdf_tabs if tabs_open else data['vdf_main_esc']
    # the scope to select after opening or closing the tabs, once main_scope.update() has dropped
    # the ones hidden by the switch (a frame later), so its index does not change
    if data.get('vdf_select') in main_scope.sub_scopes:
        main_scope.cursor = list(main_scope.sub_scopes).index(data.pop('vdf_select'))
    if not tabs_open:
        graph_scope.set_visible()
    graph_scope.base_point = pos

    # ←→ move the selection also from outside the graph: main_scope.cursor_x follows it
    # (main_scope has the same flipped ←→ of the graph). When the vdf and legend tables are tabs
    # and one is selected, ←→ switch them instead
    tab_names = (f"{main_scope.id}_vdf_table", f"{main_scope.id}_vdf_legend")
    tab_is_selected = (data.get('vdf_tabs_toggle', False) and screenState.activeScope is main_scope
                       and main_scope.sub_scope_selected is not None
                       and main_scope.sub_scope_selected.name in tab_names)
    if screenState.activeScope is main_scope and 'vdf_main_x' in data:
        delta = main_scope.cursor_x - data['vdf_main_x']
        if tab_is_selected:
            data['vdf_tab'] = (data.get('vdf_tab', 0) + delta) % 2
        else:
            graph_scope.cursor_x += delta
    if tab_is_selected:
        screenState.footer_text += "| vdf / legend=←→ "
    elif screenState.activeScope in (main_scope, graph_scope):
        screenState.footer_text += "| select block=←→ | go to peak=home "
        if keyboardState.home:
            graph_scope.cursor_x = height_last_block
    if compact:
        screenState.footer_text += f"| full view from {VDF_FULL_FROM_ROWS} rows "
    if tabs_open and screenState.activeScope is main_scope:
        screenState.footer_text += "| back to the graph=esc "
    elif tabs_hidden and (screenState.activeScope is graph_scope
                      or (screenState.activeScope is main_scope and graph_scope.selected())):
        screenState.footer_text += "| vdf tables=enter "

    # o / s: go to the previous overflow block, or to the previous slot of 2 or more sub-slots,
    # older than the selected block; found in a thread, it can take some seconds
    if screenState.activeScope in (main_scope, graph_scope):
        screenState.footer_text += "| last overflow=o | last slot of 2+ sub-slots=s "
        for key, kind in (('o', 'overflow'), ('s', 'long_slot')):
            if key in keyboardState.keys and not data.get('vdf_search'):
                data['vdf_search_at'] = graph_scope.cursor_x
                start_vdf_search(data, screenState, blocks_loader, kind, graph_scope.cursor_x)
    if data.get('vdf_found') is not None:
        graph_scope.cursor_x = data.pop('vdf_found')
    elif data.get('vdf_search_msg') and graph_scope.cursor_x != data.get('vdf_search_at'):
        data['vdf_search_msg'] = None  # another block selected
    if data.get('vdf_last_peak') is not None and graph_scope.cursor_x == data['vdf_last_peak']:
        graph_scope.cursor_x = height_last_block  # it was on the peak: follow the new peak
    data['vdf_last_peak'] = height_last_block
    graph_scope.cursor_x = max(0, min(graph_scope.cursor_x, height_last_block))
    height_before = graph_scope.cursor_x
    go_to_block(scope_go_to, graph_scope, None, blocks_loader, height_last_block, screenState)
    if graph_scope.cursor_x != height_before:
        # a block was found: go into the graph, to move from there
        main_scope.cursor = list(main_scope.sub_scopes).index(graph_name)
        screenState.activeScope = graph_scope

    main_scope.cursor_x = data['vdf_main_x'] = graph_scope.cursor_x
    selected_height = center_height = graph_scope.cursor_x

    start_vdf_chains_load(main_scope, screenState, blocks_loader, center_height, selected_height, height_last_block)

    points = data.get('vdf_points', {})
    sub_slots = vdf_sub_slots_around(points, center_height, height_last_block)
    selected = points.get(selected_height)

    # speed of the VDFs, around the selected block or at the tip
    vdf_speed = ""
    if sub_slots:
        all_points = [b for sub_slot in sub_slots for b in sub_slot.blocks]
        around = selected if selected is not None else all_points[-1]
        clock = WDB.VdfClock.fit(all_points, around.sp_total_iters - around.sub_slot_iters,
                                 around.sp_total_iters + around.sub_slot_iters)
        if clock is not None:
            vdf_speed = f"~{clock.speed / 1000:,.0f}k it/s"

    # header of the graph: the selected block
    graph_top = pos.y
    if data.get('vdf_error'):
        header = [(data['vdf_error'], screenState.colors["red"])]
    elif not sub_slots:
        header = [("loading vdf chains...", None)]
    elif selected is None:
        header = [(f"block {selected_height:,}  |  loading...", None)]
    else:
        sp_interval = selected.sub_slot_iters / 64
        header = [(f"block {selected.height:,}  |  signage point {selected.signage_point_index}  |  "
                   f"infusion point sp {selected.ip_iters / sp_interval:.1f}  |  deficit {selected.deficit}", None)]
        if selected.is_challenge_block:
            header.append(("  |  challenge block", None))
        if selected.overflow:
            header.append(("  |  ", None))
            header.append(("overflow block", screenState.colors["yellow_bee"]))
    if vdf_speed and sub_slots:
        header.append((f"  |  vdf speed {vdf_speed}", None))
    if data.get('vdf_search'):
        header.append((f"  |  searching the last {VDF_SEARCH_NAMES[data['vdf_search']]}...", None))
    elif data.get('vdf_search_msg'):
        header.append((f"  |  {data['vdf_search_msg']}", screenState.colors["red"]))
    header_height = ELEMENTS.create_vdf_header(win, screenState, pos, main_win_size.x - 3, header, compact)
    pos += UIgraph.Point(0, header_height + 1)

    graph_width = main_win_size.x - 3
    graph_start = pos
    table, legend_active = [], set()
    graph_lines = 0
    block_vdfs = None
    if sub_slots:
        peak_point = points.get(height_last_block)
        peak_total_iters = peak_point.ip_total_iters if peak_point is not None else None
        if selected is not None:
            block_vdfs = data.get('vdf_details', {}).get(selected.height)
        max_lines = main_win_size.y - pos.y - 1
        # graph_width - 1: an empty column between the chains and the frame on the right
        graph_lines, table, legend_active = ELEMENTS.create_vdf_chains(
            win, screenState, pos, graph_width - 1, max_lines, sub_slots, peak_total_iters, selected, block_vdfs,
            compact=compact)
    pos += UIgraph.Point(0, graph_lines)

    # a frame on the right and the bottom of the graph, like the block band: grey, highlighted
    # when the graph is selected, in the active color when it is entered
    P_frame = screenState.colorPairs["tab_soft_bg"]
    if screenState.activeScope is graph_scope:
        P_frame = screenState.colorPairs["scope_selected"]
    elif graph_scope.selected():
        P_frame = screenState.colorPairs["win_selected"]
    if tabs_open:
        # the tabs in place of the graph (drawn for its VDF table), under the header of the block
        for y in range(graph_start.y, main_win_size.y - 1):
            ELEMENTS.create_text(win, UIgraph.Point(0, y), ' ' * (main_win_size.x - 1), P_text)
        pos = graph_start
    else:
        for y in range(graph_top, min(pos.y, main_win_size.y - 2)):
            ELEMENTS.create_text(win, UIgraph.Point(pos.x + graph_width, y), '▌', P_frame)
        if pos.y < main_win_size.y - 1:
            ELEMENTS.create_text(win, UIgraph.Point(pos.x, pos.y), '▀' * graph_width + '▘', P_frame)
        pos += UIgraph.Point(0, 2)

    # vdf data and legend: one on top of the other, or tabs switched with ←→; in a very small
    # window hidden until enter is pressed on the graph
    if (tabs_open or not tabs_hidden) and pos.y + 2 < main_win_size.y - 2:
        data['vdf_tabs_toggle'] = ELEMENTS.create_vdf_tabs(win, screenState, keyboardState, main_scope, pos,
                                                           main_win_size.y - 2, table, legend_active,
                                                           data.get('vdf_tab', 0))

    # run copy/paste action or other pending stuffs
    if len(screenState.pending_action) > 0:
        for i, fn in screenState.pending_action:
            fn()
        screenState.pending_action = []




def _open_related_bundle(scope: Scope, screenState: ScreenState, bundle_hash: str = None):
    """Enter on a row of the RELATED tab: open that bundle (a row without one does nothing)"""
    if not bundle_hash:
        return scope
    return ScopeActions.open_transaction(scope, screenState, bundle_hash)


def _open_tx_coin(scope: Scope, screenState: ScreenState, coin_id: str = None):
    """Open the coin record of a coin selected in screen_transaction (skip the empty separator row)."""
    if not coin_id:
        return scope
    return ScopeActions.open_coin_record(scope, screenState, coin_id)


def screen_transaction(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):

    # Steve transaction f3cf5c97a1e84186
    # https://xchplorer.com/blocks/2bb5c71a62a7ddce42565f922126fe2866b9ae79249654bec983229d882ba18b#f3cf5c97a1e84186


    # delete screenState size dimension? and get them from stdscr? why two places?
    width = screenState.screen_size.x
    height = screenState.screen_size.y

    tx_win = createFullSubWin(stdscr, screenState, height, width)
    tx_win.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))

    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]

    spend_bundle_hash = main_scope.data['spend_bundle_hash']

    if "watch_later" not in main_scope.data:
        conn = sqlite3.connect(DB_SB, timeout=SQL_TIMEOUT)
        try:
            name = WDB.watch_later_name(conn, spend_bundle_hash)
        finally:
            conn.close()
        main_scope.data["watch_later"] = name is not None
        main_scope.data["watch_later_name"] = name or ''


    if "tx_cache" not in main_scope.data:
        main_scope.data["tx_cache"] = None

    tx_cache = main_scope.data["tx_cache"]

    if tx_cache is None:
        tx_cache = {}
        mempool_tx = SCAN.MEMPOOL_SCANNER.get(spend_bundle_hash)
        if mempool_tx is not None:
            tx_cache["tx"] = WDB.MempoolItem(raw_json_spendbundle=mempool_tx.spend_bundle,
                                             timestamp=mempool_tx.added_at)
            tx_cache["mempool_tx"] = mempool_tx
        else:
            # not in the mempool anymore: the saved copy (a trimmed one is rebuilt from its block)
            saved = SCAN.saved_spend_bundle(spend_bundle_hash)
            if saved:
                sp, state = saved
                tx_cache["tx"] = WDB.MempoolItem(raw_json_spendbundle=sp.to_json_dict(),
                                                 timestamp=state.first_seen)
                tx_cache["saved_state"] = state
            else:
                tx_cache["tx"] = None

    main_scope.data["tx_cache"] = tx_cache

    tx = tx_cache["tx"]
    if tx is None:
        ELEMENTS.create_text(tx_win, UIgraph.Point(2, 2), f"bundle {spend_bundle_hash} not found: "
                             "it left the mempool and it was not saved", screenState.colorPairs['tab_soft'])
        return

    # w: the banner asks the name, then the bundle is saved and added to the group (the group only
    # references saved bundles)
    def save_to_watch_later(scope: Scope, screen_state: ScreenState, bundle_hash: str, name: str,
                            scope_prompt: Scope, *args):
        conn = sqlite3.connect(DB_SB, timeout=SQL_TIMEOUT)
        try:
            # the mempool scanner saves every bundle: this one too, unless it came from elsewhere
            WDB.save_spend_bundle(conn, WDB.PuzzleModCodec(conn), SpendBundle.from_json_dict(tx.spend_bundle),
                                  first_seen=tx_cache['mempool_tx'].added_at if tx_cache.get('mempool_tx') else None,
                                  fee=tx.fee, cost=tx.cost)
            conn.commit()
            main_scope.data['watch_later'] = WDB.add_spend_bundles_to_watch_later(conn, bundle_hash,
                                                                                 name.strip() or None)
        finally:
            conn.close()
        main_scope.data['watch_later_name'] = name.strip()
        scope_prompt.data['prompt'], scope_prompt.data['cursor'] = '', 0
        screen_state.footer_message = 'bundle saved in watch later...'
        SCAN.saved_groups_changed()  # the watched count and the watch later list
        screen_state.activeScope = main_scope
        return main_scope

    banner_name = 'save_bundle_banner'
    save_scope = screenState.scopes.get(banner_name)
    banner_open = save_scope is not None and (screenState.activeScope is save_scope
                                              or screenState.activeScope.parent_scope is save_scope)
    if banner_open:
        pass
    elif keyboardState.key == 'w' and screenState.activeScope.mode == TYPES.ScopeMode.INSERT:
        pass  # a w typed in a text field
    elif keyboardState.key == 'w' and not main_scope.data['watch_later']:
        banner_open = True  # opened at the end of the screen, over it
    elif keyboardState.key == 'w':
        # only the user takes a bundle out of watch later: then it can be trimmed and deleted again
        conn = sqlite3.connect(DB_SB, timeout=SQL_TIMEOUT)
        if WDB.remove_spend_bundle_from_group(conn, spend_bundle_hash, "watch later"):
            main_scope.data['watch_later'] = False
            SCAN.saved_groups_changed()
        conn.close()

    pos = UIgraph.Point(1,1)
    ELEMENTS.create_text_double_space(tx_win, screenState, pos, 'spend bundle', screenState.colorPairs['xch'],
                                      screenState.colors['background'], 3, True, inv_color=False)
    pos += UIgraph.Point(0,3)
    if not banner_open:  # while the banner asks the name, its own keys
        screenState.footer_text += ("| remove from watch later=w " if main_scope.data['watch_later']
                                    else "| watch later=w ")

    # the rows of the coins tables, once per bundle (dicts, see coin_rows_of_bundle)
    if "coin_rows" not in tx_cache:
        tx_cache["coin_rows"] = coin_rows_of_bundle(tx)
    removed = [r for r in tx_cache["coin_rows"] if r['action'] == 'remove']
    added = [r for r in tx_cache["coin_rows"] if r['action'] == 'add']

    # tabs (docs/ui-rules.md rule 2): the bundle (its properties), the added coins, the removed
    # ones, the removed and the added side by side, the value of each asset, the conditions of
    # each spend, the announcements (who creates, who asserts), the opcodes of all the spends
    main_scope.update()
    tab_titles = [" BUNDLE ", f" ADDED ({len(added)}) ", f" REMOVED ({len(removed)}) ",
                  " REMOVED ⇄ EPHEMERAL ⇄ ADDED ", " ASSETS ", " CONDITIONS ",
                  " ANNOUNCEMENTS ", " OPCODES ", " RELATED " + (  # the others, not this bundle
                      f"({len(tx_cache['related']) - 1}) " if isinstance(tx_cache.get('related'), list) else '')]
    tab_selected = main_scope.cursor_x % len(tab_titles)
    if screenState.activeScope is main_scope:
        screenState.footer_text += "| tab=←→ "
    pos += UIgraph.Point(0,1)
    pos_tab_title = pos
    pos += UIgraph.Point(0,2)
    tab_size = UIgraph.Point(width - 2, max(height - pos.y - 3, 5))
    selected_id = None
    active_table_scope = None

    if tab_selected == 0:
        rows = sb_properties_rows(spend_bundle_hash, tx, tx_cache, main_scope.data['watch_later'],
                                  main_scope.data.get('watch_later_name', ''))
        table_h = min(len(rows) + 4, height - pos.y - 3)
        if table_h >= 5:
            active_table_scope = ELEMENTS.create_table(
                tx_win, screenState, main_scope, "bundle_properties",
                ELEMENTS.TableSource(rows, [r[0] for r in rows], None),
                ELEMENTS.TableLook(['property', 'value'],
                                   widths=[TAB_PROPERTY_WIDTH, max(width - TAB_PROPERTY_WIDTH - 10, 10)]),
                pos, UIgraph.Point(width - 2, table_h), keyboardState, None)
    elif tab_selected == 4:
        rows = sb_asset_rows(tx_cache["coin_rows"], tx.fee)
        screenState.help_notes.append("assets: in, the coins spent; out, the coins created; the difference "
                                      "of XCH is the fee, of a CAT what is melted (more in) or minted (more out)")
        active_table_scope = ELEMENTS.create_table(
            tx_win, screenState, main_scope, "bundle_assets",
            ELEMENTS.TableSource(rows, [r[-1] for r in rows], None),
            ELEMENTS.TableLook(['asset', 'in', 'out', 'difference', 'coins in/out', 'what',
                                'asset id'], widths=[16, None, None, None, 12, 24, None]),
            pos, UIgraph.Point(width - 2, min(len(rows) + 4, tab_size.y)), keyboardState, None)
    elif tab_selected == 8:
        # the saved bundles that spend some of the same coins, read once in a thread (rule 6)
        if 'related' not in tx_cache and not tx_cache.get('related_running'):
            tx_cache['related_running'] = True

            def read_related():
                conn = sqlite3.connect(DB_SB, timeout=SQL_TIMEOUT)
                try:
                    tx_cache['related'] = WDB.related_bundles(conn, spend_bundle_hash)
                except Exception as e:
                    UTILS.logging_traceback("TRANSACTION related")
                    tx_cache['related'] = e
                finally:
                    conn.close()
                    tx_cache['related_running'] = False

            _start_screen_thread(screenState, "reading the related bundles", read_related)
        related = tx_cache.get('related')
        legend = ['relation', 'status', 'height', 'fee', 'shared coins', 'first seen', 'bundle hash/tx_id']
        if related is None:
            rows, keys = [['reading...' if 'related' not in tx_cache else 'this bundle is not saved']
                          + [''] * (len(legend) - 1)], ['']
        elif isinstance(related, Exception):
            rows, keys = [[f"error: {related}"] + [''] * (len(legend) - 1)], ['']
        else:
            rows, keys = sb_related_rows(related)
        screenState.help_notes.append("related: the saved bundles that spend some of the same coins as this one: "
                                      "the fee bump that replaced it, the ones it replaced, a conflict, the "
                                      "version that reached the chain; this bundle among them in bold, to "
                                      "compare, the oldest first; shared coins of this bundle: all its coins")
        # the activation of a table is kept from its first frame (still reading): always given
        on_enter = _open_related_bundle
        if any(keys) and screenState.activeScope is not main_scope and not banner_open:
            screenState.footer_text += "| open bundle=enter "
        active_table_scope = ELEMENTS.create_table(
            tx_win, screenState, main_scope, "bundle_related",
            ELEMENTS.TableSource(rows, keys, None),
            ELEMENTS.TableLook(legend, [24, 10, None, None, 12, 16, None], cell_attrs={
                (i, c): curses.A_BOLD for i, r in enumerate(rows) if r[0] == 'this bundle'
                for c in range(len(legend))}),
            pos, UIgraph.Point(width - 2, min(len(rows) + 4, tab_size.y)), keyboardState, on_enter)
    elif tab_selected in (5, 6, 7):
        spends = _bundle_conditions(screenState, tx, tx_cache)
        legend = {5: ['opcode', 'arguments'], 6: ['announcement', 'asserted by', 'message'],
                  7: ['opcode', 'conditions', 'spends']}[tab_selected]
        widths = {5: [32, None], 6: [32, 36, None], 7: [40, 12, 12]}[tab_selected]
        # the activation of a table is kept from its first frame (the spends still running):
        # CONDITIONS always has it, _open_tx_coin skips a row without a coin
        on_enter, colors = (_open_tx_coin if tab_selected == 5 else None), None
        if spends is None:
            rows, keys = [['running the spends...'] + [''] * (len(legend) - 1)], ['']
        elif isinstance(spends, Exception):
            rows, keys = [[f"error: {spends}"] + [''] * (len(legend) - 1)], ['']
        else:
            label = sb_spend_labels(spends, tx_cache["coin_rows"])
            if tab_selected == 5:
                rows, keys = sb_condition_rows(spends, label)
                screenState.help_notes.append("conditions: what each spend outputs when its puzzle runs with its "
                                              "solution; enter opens the coin of the spend")
            elif tab_selected == 6:
                rows, keys = sb_announcement_rows(_bundle_announcements(tx_cache), label)
                C_gray = screenState.colors["gray"]  # asserted by no spend: gray, the links stand out
                colors = [[C_gray] * 3 if r[1] == 'nobody in the bundle' else None for r in rows]
                screenState.help_notes.append("announcements: under the spend that creates each one, the spends "
                                              "that assert it; an announcement asserted and created by no spend "
                                              "of the bundle is under 'not created in the bundle'")
            else:
                counts, failed = PUZ.condition_counts(spends)
                rows = sb_opcode_rows(counts, failed, len(spends))
                keys = [str(r[0]) for r in rows]
                screenState.help_notes.append("opcodes: the conditions every spend outputs when its puzzle runs "
                                              "with its solution; spends: how many output at least one")
        if on_enter and any(keys) and screenState.activeScope is not main_scope and not banner_open:
            screenState.footer_text += "| open coin=enter "
        active_table_scope = ELEMENTS.create_table(
            tx_win, screenState, main_scope, f"bundle_tab_{tab_selected}",
            ELEMENTS.TableSource(rows, keys, colors), ELEMENTS.TableLook(legend, widths),
            pos, UIgraph.Point(width - 2, min(len(rows) + 4, tab_size.y)), keyboardState, on_enter)
    else:
        C_gray = screenState.colors["gray"]
        # fixed widths, the most useful columns first: at 80 columns the last ones come with ←→;
        # the hashes are whole from 200 columns
        hash_width = 66 if width >= 200 else 24
        legend = ['puzzle', 'amount', 'asset id', 'created by', 'ephemeral', 'hint',
                  'coin id', 'parent coin info', 'puzzle hash']
        flow_legend = ['puzzle', 'role', 'amount', 'created by', 'coin id', 'parent coin info', 'puzzle hash']
        widths = [24, None, 18, 24, 11, 20, hash_width, hash_width, hash_width]

        def coin_table(win, name, coin_rows, table_pos, size, widths=widths):
            rows = [[r['puzzle'] or 'not revealed', r['amount'], r['asset_id'] or '', r['created_by'] or '-',
                     'yes' if r['ephemeral'] else '', r['hint'] or '', r['coin_id'], r['parent'], r['puzzle_hash']]
                    for r in coin_rows]
            table_legend, widths, rows = sb_with_actions(coin_rows, legend, widths, rows)
            keys = [r['coin_id'] for r in coin_rows]
            colors = [[C_gray if not r['puzzle'] else None] + [None] * (len(table_legend) - 1) for r in coin_rows]
            scope = ELEMENTS.create_table(win, screenState, main_scope, name,
                                          ELEMENTS.TableSource(rows, keys, colors),
                                          ELEMENTS.TableLook(table_legend, list(widths)), table_pos, size,
                                          keyboardState, _open_tx_coin, no_cache=True)
            selected = keys[scope.cursor] if keys and 0 <= scope.cursor < len(keys) else None
            return scope, selected

        if tab_selected in (1, 2):
            tab_key, coin_rows = ('add', added) if tab_selected == 1 else ('remove', removed)
            active_table_scope, selected_id = coin_table(tx_win, f"coins_selection_{tab_key}", coin_rows, pos, tab_size)
        else:
            # one table in three sections: the coins spent that were there before the bundle, the
            # ephemeral ones (created and spent in it), the coins created that stay; on its right
            # the lines from the selected coin to the coins connected to it, by creation (its
            # parent, the coins it creates) and by announcements, each in its color; a: all of them
            flow_all = main_scope.data.get('flow_all', False)
            if (keyboardState.key == 'a' and not banner_open
                    and screenState.activeScope.mode != TYPES.ScopeMode.INSERT):
                flow_all = main_scope.data['flow_all'] = not flow_all
            if not banner_open:
                screenState.footer_text += ("| selected connections=a " if flow_all else "| all connections=a ")
            # all: creation on the left of the table, announcements on the right; else both on the right
            gutter = min(FLOW_GUTTER_ALL // 2, max(6, width // 6)) if flow_all else FLOW_GUTTER_SELECTED
            gutter_left = gutter if flow_all else 0
            if flow_all:
                pos_tab_title = UIgraph.Point(pos_tab_title.x + gutter_left, pos_tab_title.y)  # rule 2
            coins = sb_flow_coins(tx_cache["coin_rows"])
            spends = _bundle_conditions(screenState, tx, tx_cache)
            announcements = _bundle_announcements(tx_cache) if isinstance(spends, list) else []
            flow_name = f"{main_scope.id}_coins_flow"
            flow_scope = screenState.scopes.get(flow_name)
            sel = None
            if flow_scope is not None and coins and (screenState.activeScope is flow_scope or flow_scope.selected()):
                sel = next((i for i in range(min(flow_scope.cursor, len(coins) - 1), len(coins))
                            if isinstance(coins[i], dict)), None)
            groups = []
            if flow_all:
                groups = flow_groups(coins, spends, announcements)
            elif sel is not None:
                for kind, links in (('creation', coin_links(coins, sel)),
                                    ('announcements', announcement_links(coins, sel, spends, announcements)
                                     if isinstance(spends, list) else [])):
                    if links:  # the arrow on the selected coin when a link points from the other one
                        groups.append((kind, [(sel, any(not arrow for _, arrow in links))] + links))
            flow_rows = [[TYPES.TableSection(c)] + [''] * (len(flow_legend) - 1) if isinstance(c, str) else
                         [c['puzzle'] or 'not revealed', c['role'], c['amount'], c['created_by'] or '-',
                          c['coin_id'], c['parent'], c['puzzle_hash']] for c in coins]
            flow_legend, flow_widths, rows = sb_with_actions(
                coins, flow_legend, [24, 10, None, 24, hash_width, hash_width, hash_width], flow_rows)
            bold = {(i, c): curses.A_BOLD for _, ends in ([] if flow_all else groups) for i, _ in ends
                    for c in range(len(flow_legend))} if sel is not None else {}
            keys = [c['coin_id'] if isinstance(c, dict) else '' for c in coins]
            colors = [[C_gray if isinstance(c, dict) and not c['puzzle'] else None] + [None] * (len(flow_legend) - 1)
                      for c in coins]
            table_win = tx_win.derwin(tab_size.y + 1, width - gutter - gutter_left, pos.y, gutter_left)
            table_h = min(len(rows) + 4, tab_size.y)
            active_table_scope = flow_scope = ELEMENTS.create_table(
                table_win, screenState, main_scope, "coins_flow", ELEMENTS.TableSource(rows, keys, colors),
                ELEMENTS.TableLook(flow_legend, flow_widths, cell_attrs=bold),
                UIgraph.Point(pos.x, 0), UIgraph.Point(width - gutter - gutter_left - 2, table_h), keyboardState,
                _open_tx_coin, no_cache=True)
            if sel is not None:
                selected_id = coins[sel]['coin_id']
            table_at = (flow_scope, pos.y, table_h)
            if flow_all:
                hidden = draw_flow_links(tx_win, screenState, gutter_left + pos.x - gutter, gutter, table_at,
                                         [g for g in groups if g[0] == 'creation'], left=True)
                hidden += draw_flow_links(tx_win, screenState, width - gutter, gutter, table_at,
                                          [g for g in groups if g[0] == 'announcements'])
            else:
                hidden = draw_flow_links(tx_win, screenState, width - gutter, gutter, table_at, groups)
            if hidden:
                screenState.help_notes.append(f"{hidden} lines are not drawn: no room on the right of the table")
            if spends is None:
                screenState.help_notes.append("the announcements come when the spends have run")
            screenState.help_notes.append("removed ⇄ ephemeral ⇄ added: the coins spent that were there before the "
                                          "bundle, the ones created and spent in it, the ones created that stay")
            screenState.help_notes.append(f"the lines, from the selected coin (a: all of them, creation on the left of "
                                          f"the table, announcements on the right): {LINK_COLORS['creation']}, "
                                          "creation: its parent and the coins it creates, ◀ on the coin created; "
                                          f"{LINK_COLORS['announcements']}, announcements: the spend that creates "
                                          "an announcement and the spends that assert it, ◀ on the one that "
                                          "asserts. The connected coins are bold")
        if selected_id and screenState.activeScope is not main_scope and not banner_open:
            screenState.footer_text += "| open coin=enter "

    flow_legend_items = ([(screenState.colors[LINK_COLORS['creation']], 'creation'),
                          (screenState.colors[LINK_COLORS['announcements']], 'announcements')]
                         if tab_selected == 3 else None)
    ELEMENTS.create_tab_titles(tx_win, screenState, main_scope, pos_tab_title, tab_titles, tab_selected,
                               width - pos_tab_title.x - 1, color_legend=flow_legend_items,
                               table_scope=active_table_scope)


    if banner_open:
        if save_scope is None or screenState.activeScope not in (save_scope, *save_scope.sub_scopes.values()):
            screenState.activeScope = save_scope  # None the first time: the banner makes its scope
        ELEMENTS.create_save_address_banner(tx_win, screenState, main_scope, spend_bundle_hash, 'bundle',
                                            save_to_watch_later)


    ### saved spendbundle -> folder with the spend save clearly
    ### save all the mempool...
    ### make sqlite for mempool and puzzle_reveal


def sb_opcode_rows(counts: dict, failed, spends: int) -> list:
    """The OPCODES tab of screen_transaction, from PUZ.condition_counts: [opcode,
    conditions, spends], the most used first; the spends that did not run in a last row"""
    rows = [[name, f"{n:,}", f"{k:,} of {spends:,}"]
            for name, (n, k) in sorted(counts.items(), key=lambda item: (-item[1][1], -item[1][0], item[0]))]
    if failed:
        rows.append(['did not run', '', failed if isinstance(failed, str) else f"{failed:,} of {spends:,}"])
    return rows or [['no conditions', '', '']]


FLOW_ROLES = (('before', 'removed'), ('ephemeral', 'ephemeral'), ('after', 'added'))  # the sections, in order
LINK_COLORS = {'creation': 'light_azure', 'announcements': 'orange_btc'}  # the lines (ui rule 15)
LINE_CROSSING = {'│': '┼', '┐': '┬', '┘': '┴', '┤': '┼', '┌': '┬', '└': '┴', '├': '┼', '┼': '┼', '┬': '┬',
                 '┴': '┴'}  # a stub across a line
CORNER_ON_STUB = {'┐': '┬', '┘': '┴', '┤': '┼', '┌': '┬', '└': '┴', '├': '┼'}  # the end of a line where a stub of another one goes on
FLOW_GUTTER_SELECTED = 4  # the columns of the lines right of the table: the arrows and 2 lanes
FLOW_GUTTER_ALL = 24  # with all the connections: the arrows and up to 23 lanes


def _bundle_conditions(screenState: ScreenState, tx, tx_cache: dict):
    """The conditions of every spend (PUZ.bundle_conditions), run once in a thread (rule 6): None
    while it runs, an Exception when it failed"""
    if 'conditions' not in tx_cache and not tx_cache.get('conditions_running'):
        tx_cache['conditions_running'] = True

        def run_spends():
            try:
                tx_cache['conditions'] = PUZ.bundle_conditions(tx.spend_bundle['coin_spends'])
            except Exception as e:
                UTILS.logging_traceback("TRANSACTION conditions")
                tx_cache['conditions'] = e
            finally:
                tx_cache['conditions_running'] = False

        _start_screen_thread(screenState, "running the spends", run_spends)
    return tx_cache.get('conditions')


def _bundle_announcements(tx_cache: dict) -> list:
    """PUZ.bundle_announcements of the conditions, once per bundle"""
    if 'announcements' not in tx_cache:
        tx_cache['announcements'] = PUZ.bundle_announcements(tx_cache['conditions'])
    return tx_cache['announcements']


def sb_flow_coins(coin_rows: list) -> list:
    """The rows of the REMOVED ⇄ EPHEMERAL ⇄ ADDED table, from coin_rows_of_bundle, in three
    sections: the coins spent that were there before the bundle, the ephemeral ones (created and
    spent in it: their removed row), the coins created that stay. A section title is a str (its
    role), a coin a dict with its 'role'"""
    removed = [r for r in coin_rows if r['action'] == 'remove']
    added = [r for r in coin_rows if r['action'] == 'add']
    groups = {'before': [r for r in removed if not r['ephemeral']],
              'ephemeral': [r for r in removed if r['ephemeral']],
              'after': [r for r in added if not r['ephemeral']]}
    out = []
    for key, role in FLOW_ROLES:
        if groups[key]:
            out.append(role)
            out += [dict(r, role=role) for r in groups[key]]
    return out


def _spend_rows(coins: list, spends: list) -> dict:
    """spend index (PUZ.bundle_conditions) -> its row in coins"""
    row_of = {c['coin_id']: i for i, c in enumerate(coins) if isinstance(c, dict) and c['action'] == 'remove'}
    return {k: row_of[f"0x{sp['coin_id']}"] for k, sp in enumerate(spends) if f"0x{sp['coin_id']}" in row_of}


def coin_links(coins: list, index: int) -> list:
    """The coins connected by creation to coins[index] (sb_flow_coins): its parent and the coins it
    creates. [(row, the arrow points to it)]: the arrow goes from the parent to the coin created"""
    coin = coins[index]
    links = []
    for i, r in enumerate(coins):
        if i == index or not isinstance(r, dict):
            continue
        if r['parent'] == coin['coin_id']:
            links.append((i, True))  # it creates this one
        elif r['coin_id'] == coin['parent']:
            links.append((i, False))  # its parent
    return links


def announcement_links(coins: list, index: int, spends: list, announcements: list) -> list:
    """The coins connected by announcements to coins[index]: the spends that assert the
    announcements it creates (the arrow points to them) and the spends that create the ones it
    asserts. [(row, the arrow points to it)]; a coin not spent in the bundle has none"""
    rows = _spend_rows(coins, spends)
    me = next((k for k, i in rows.items() if i == index), None)
    links = []
    for a in announcements:
        if me is None:
            break
        if a['created_by'] == me:
            others = [(k, True) for k in a['asserted_by'] if k != me]
        elif me in a['asserted_by'] and a['created_by'] not in (None, me):
            others = [(a['created_by'], False)]
        else:
            continue
        for k, arrow in others:
            if k in rows and (rows[k], arrow) not in links:
                links.append((rows[k], arrow))
    return links


def flow_groups(coins: list, spends, announcements) -> list:
    """All the connections of the bundle, a group per line: ('creation', [(the parent, False), (each
    coin it creates, True)]) and ('announcements', [(the spend that creates announcements, False),
    (each spend that asserts one of them, True)])"""
    groups = []
    for i, c in enumerate(coins):
        if isinstance(c, dict):
            children = [(j, True) for j, r in enumerate(coins)
                        if j != i and isinstance(r, dict) and r['parent'] == c['coin_id']]
            if children:
                groups.append(('creation', [(i, False)] + children))
    if isinstance(spends, list):
        rows = _spend_rows(coins, spends)
        by_creator = {}
        for a in announcements:
            if a['created_by'] in rows:
                targets = by_creator.setdefault(a['created_by'], [])
                targets += [(rows[k], True) for k in a['asserted_by']
                            if k in rows and k != a['created_by'] and (rows[k], True) not in targets]
        groups += [('announcements', [(rows[k], False)] + t) for k, t in by_creator.items() if t]
    return groups


def link_lanes(spans: list, lanes: int) -> list:
    """A lane (a column) for each line, by its span (first, last row): two lines share a lane when
    their spans do not touch. None for a line that finds no lane"""
    ends, out = [], [None] * len(spans)
    for n in sorted(range(len(spans)), key=lambda n: spans[n]):
        first, last = spans[n]
        lane = next((k for k, end in enumerate(ends) if end < first), None)
        if lane is None and len(ends) < lanes:
            lane = len(ends)
            ends.append(last)
        elif lane is not None:
            ends[lane] = last
        out[n] = lane
    return out


def draw_flow_links(win, screenState: ScreenState, x: int, width: int, table: tuple, groups: list,
                    left: bool = False) -> int:
    """The lines of the groups [(kind, [(row, arrow)])] in width columns from x, right of the table
    (its scope, y and height), or left of it: on the row of each end a stub from the column next to
    the table, '◀' ('▶' on the left) on the arrow ends, to the line's lane, where a vertical line
    joins the ends; each kind in its color (LINK_COLORS). An end scrolled out of the table goes to
    its first or last visible row, with ▲ or ▼. Returns how many lines found no lane"""
    arrow_char = '▶' if left else '◀'
    corners = ('┌', '└', '├') if left else ('┐', '┘', '┤')
    edge = x + width - 1 if left else x  # the column next to the table: the arrows
    step = -1 if left else 1  # from the table outwards
    scope, top, h = table
    first = scope.data.get('idx_first_element', 0)
    visible = h - 1 - ELEMENTS.TABLE_LEGEND_ROWS
    pairs = {kind: UIgraph.addCustomColorTuple((screenState.colors[c], screenState.colors['background']),
                                               screenState.cursesColors) for kind, c in LINK_COLORS.items()}
    lines = []
    for kind, ends in groups:
        points = {}
        for row, arrow in ends:
            line = row - first
            mark = arrow_char if arrow else '─'
            if line < 0:
                line, mark = 0, '▲'
            elif line >= visible:
                line, mark = visible - 1, '▼'
            y = top + ELEMENTS.TABLE_LEGEND_ROWS + line
            if points.get(y) != arrow_char:
                points[y] = mark if mark != '─' or y not in points else points[y]
        if len(points) >= 2:
            lines.append((kind, points))
    lanes = link_lanes([(min(p), max(p)) for _, p in lines], width - 1)
    grid = {}  # (y, x) -> [char, kind]
    for (kind, points), lane in zip(lines, lanes):  # the vertical lines first
        if lane is None:
            continue
        lx = edge + step * (1 + lane)
        for y in range(min(points), max(points) + 1):
            if y not in points:
                old = grid.get((y, lx))
                grid[(y, lx)] = ['┼' if old and old[0] == '─' else '│', kind]
    for (kind, points), lane in zip(lines, lanes):  # then the ends, across the lines on their way
        if lane is None:
            continue
        lx = edge + step * (1 + lane)
        ys = sorted(points)
        for y, mark in points.items():
            old = grid.get((y, edge))
            if not (old and old[0] == arrow_char):
                grid[(y, edge)] = [mark, kind]
            for cx in range(edge + step, lx, step):
                old = grid.get((y, cx))
                grid[(y, cx)] = [LINE_CROSSING.get(old[0], '─') if old else '─', kind]
            corner = corners[0] if y == ys[0] else corners[1] if y == ys[-1] else corners[2]
            old = grid.get((y, lx))
            grid[(y, lx)] = [CORNER_ON_STUB[corner] if old and old[0] in '─┬┴┼' else corner, kind]
    for (y, cx), (char, kind) in grid.items():
        try:
            win.addstr(y, cx, char, curses.color_pair(pairs[kind]) | curses.A_BOLD)
        except curses.error:
            pass
    return sum(1 for lane in lanes if lane is None)


def sb_related_rows(related: list) -> tuple:
    """The RELATED tab, from WDB.related_bundles: [relation, status, height, fee, shared coins,
    first seen, bundle hash]; keys: the bundle hashes (enter opens the bundle; this bundle: none)"""
    if len(related) < 2:  # only this bundle
        return [['no other saved bundle spends these coins', '', '', '', '', '', '']], ['']
    rows = [[r['relation'], r['status'], f"{r['block_height']:,}" if r['block_height'] else '-',
             _sb_fee(r['fee']).strip(), f"{r['shared']:,}", _sb_time(r['first_seen']), f"0x{r['hash']}"]
            for r in related]
    return rows, ['' if r['relation'] == 'this bundle' else f"0x{r['hash']}" for r in related]


def sb_with_actions(coin_rows: list, legend: list, widths: list, rows: list) -> tuple:
    """(legend, widths, rows) of a coins table of a bundle with the column of the solution actions after the
    puzzle, when a spend of coin_rows (one per row; a str: a section title) has one; else as they are"""
    if not any(isinstance(c, dict) and c.get('solution_actions') for c in coin_rows):
        return legend, widths, rows
    actions = ['' if isinstance(c, str) else c.get('solution_actions') or '-' for c in coin_rows]
    return (legend[:1] + ['spend paths'] + legend[1:], widths[:1] + [SB_ACTIONS_WIDTH] + widths[1:],
            [r[:1] + [a] + r[1:] for r, a in zip(rows, actions)])


def sb_spend_labels(spends: list, coin_rows: list) -> list:
    """The name of each spend of PUZ.bundle_conditions, for the tables: its puzzle, the start of its
    coin id and its solution actions ('Forge pool 137d629b · add liquidity, swap x3')"""
    row_of = {r['coin_id']: r for r in coin_rows if r['action'] == 'remove'}
    labels = []
    for sp in spends:
        row = row_of.get('0x' + sp['coin_id'], {})
        actions = row.get('solution_actions')
        labels.append(f"{row.get('puzzle') or 'unknown'} {sp['coin_id'][:8]}"
                      + (f"{SCAN.PATTERN_ACTIONS_SEPARATOR}{actions}" if actions else ''))
    return labels


def sb_condition_rows(spends: list, label: list) -> tuple:
    """The CONDITIONS tab: a section per spend (its label), a row per condition: [opcode, its
    arguments]; the key of every row is the coin id of its spend"""
    rows, keys = [], []
    for sp, name in zip(spends, label):
        rows.append([TYPES.TableSection(f"{name}  ({len(sp['conditions'])})", tree=True), ''])
        keys.append('')
        for opcode, args in sp['conditions']:
            rows.append([opcode, '  '.join(PUZ.condition_arg_text(a) for a in args)])
            keys.append(f"0x{sp['coin_id']}")
        if sp['error']:
            rows.append(['did not run', sp['error']])
            keys.append(f"0x{sp['coin_id']}")
    return rows, keys


def _announcement_text(message) -> str:
    """A message as text when it reads as text, else 0x hex"""
    if message is None:
        return '-'
    if message and all(32 <= b < 127 for b in message):
        return f'"{message.decode()}"'
    return f"0x{message.hex()}"


def sb_announcement_rows(announcements: list, label: list) -> tuple:
    """The ANNOUNCEMENTS tab, from PUZ.bundle_announcements: a section per spend that creates
    announcements, a row per announcement: [kind and id, the spends that assert it, message]; the
    announcements nobody in the bundle creates in a last section. Keys: the announcement ids"""
    rows, keys, sections = [], [], {}
    for a in announcements:
        sections.setdefault(a['created_by'], []).append(a)
    for creator in sorted(sections, key=lambda c: (c is None, c or 0)):
        title = label[creator] if creator is not None else 'not created in the bundle'
        rows.append([TYPES.TableSection(title, tree=True), '', ''])
        keys.append('')
        for a in sections[creator]:
            asserted = ', '.join(label[i] for i in a['asserted_by']) or 'nobody in the bundle'
            rows.append([f"{a['kind']} 0x{a['id'][:12]}", asserted, _announcement_text(a['message'])])
            keys.append(f"0x{a['id']}")
    return (rows, keys) if rows else ([['no announcements', '', '']], [''])


def sb_asset_rows(coin_rows: list, fee) -> list:
    """The ASSETS tab: a row per asset, XCH first: [asset, in (the coins spent), out (the coins
    created), difference, coins in/out, what the difference is, asset id]"""
    assets = {}
    for r in coin_rows:
        a = assets.setdefault(r['asset_id'], {'in': 0, 'out': 0, 'n_in': 0, 'n_out': 0, 'ticker': r.get('ticker')})
        side = 'in' if r['action'] == 'remove' else 'out'
        a[side] += r['mojos']
        a[f"n_{side}"] += 1
    rows = []
    for asset_id in sorted(assets, key=lambda k: (k is not None, k or '')):
        a = assets[asset_id]
        diff = a['in'] - a['out']
        if asset_id is None:
            def amount(m):
                return UTILS.human_amount(m).strip()
            if diff > 0:
                what = 'the fee' if diff == (fee or 0) else f"fee {amount(fee or 0)}, the rest elsewhere"
            else:
                what = 'no fee' if diff == 0 else 'more out than in'
            name = 'XCH'
        else:
            ticker = a['ticker'] or 'CAT'

            def amount(m, t=ticker):
                return f"{cat_amount(m)} {t}"
            what = 'melted' if diff > 0 else 'minted' if diff < 0 else 'balanced'
            name = ticker
        rows.append([name, amount(a['in']), amount(a['out']), ('-' if diff < 0 else '') + amount(abs(diff)),
                     f"{a['n_in']} / {a['n_out']}", what, asset_id or '-'])
    return rows


def sb_properties_rows(spend_bundle_hash: str, tx, tx_cache: dict, watch_later: bool, name: str) -> list:
    """The BUNDLE tab of screen_transaction: [property, value] rows"""
    mempool_tx = tx_cache.get("mempool_tx")
    saved = tx_cache.get("saved_state")
    if mempool_tx is None:
        where = 'saved copy, not in the mempool'
    elif mempool_tx.validated_at is not None:
        where = 'in a block'
    elif mempool_tx.gone_at is not None:
        where = 'left the mempool'
    else:
        where = f'in the mempool for {human_age(time.time() - mempool_tx.added_at)}'
    first_seen = mempool_tx.added_at if mempool_tx is not None else saved.first_seen if saved else None
    rows = [['bundle hash/tx_id', spend_bundle_hash.removeprefix('0x')], ['where', where]]
    if saved is not None:
        rows.append(['saved status', saved.status + (f" at height {saved.block_height:,}" if saved.block_height else '')])
    rows += [['first seen', _sb_time(first_seen)], ['fee', _sb_fee(tx.fee).strip()], ['cost', f"{tx.cost:,}"],
             ['coins removed', f"{tx.removed_coins_count:,}"], ['coins added', f"{tx.added_coins_count:,}"],
             ['watch later', (f"yes: {name}" if name else 'yes') if watch_later else 'no']]
    return rows


def cat_amount(mojos: int) -> str:
    """A CAT amount in its units (1 CAT = 1000 mojos), 3 decimals, exact also for the biggest
    amounts (a float loses the last digits of a uint64)"""
    whole, rest = divmod(abs(mojos), 1000)
    return f"{'-' if mojos < 0 else ''}{whole:,}.{rest:03d}"


def coin_rows_of_bundle(tx) -> list:
    """The coins of a bundle (WDB.MempoolItem), removed first, as dicts for the coins table of
    screen_transaction. Only facts from the bundle:
    - puzzle: the name of the spent puzzle; a created coin has it only when its puzzle hash is also
      spent in the bundle (same hash, same puzzle), else None (not revealed until it is spent);
    - solution actions: what the spend of a removed coin does (SCAN.solution_actions_text), '' for none;
    - created by: the puzzle name of the parent when the parent is spent in this bundle;
    - ephemeral: created and spent in the same bundle;
    - asset id: from the CAT layer of a spent coin; a coin created by a CAT spend is a CAT of the
      same asset (the CAT layer wraps every CREATE_COIN of its inner puzzle);
    - hint: the first memo of the CREATE_COIN, 32 bytes, as an address;
    - amount: XCH or mojos by its size (UTILS.human_amount), a CAT in its units (1 CAT = 1000
      mojos) with its ticker when CATNAME knows it ('mojos': the number, 'ticker': of a CAT)"""
    def norm(h) -> str:
        return (h.hex() if isinstance(h, (bytes, bytearray)) else str(h)).removeprefix('0x').lower()

    spends = {}  # coin id -> coin spend
    names_by_puzzle_hash = {}
    asset_by_puzzle_hash = {}
    fingerprint_by_puzzle_hash = {}
    for c in tx.spend_bundle['coin_spends']:
        coin = c['coin']
        coin_id = norm(UTILS.calc_coin_id(coin['parent_coin_info'], coin['puzzle_hash'], uint64(coin['amount'])))
        spends[coin_id] = c
        puzzle_hash = norm(coin['puzzle_hash'])
        if puzzle_hash in names_by_puzzle_hash:
            continue
        puzzle = PyProgram.fromhex(c['puzzle_reveal'].removeprefix('0x'))
        fingerprint = SCAN.classify_puzzle(puzzle)[0]
        fingerprint_by_puzzle_hash[puzzle_hash] = fingerprint
        names_by_puzzle_hash[puzzle_hash] = SCAN.spend_label(SCAN.CATALOG, fingerprint, bytes(puzzle))
        try:
            asset_by_puzzle_hash[puzzle_hash] = dict(PUZ.puzzle_data(puzzle)).get('asset_id')
        except Exception as e:  # a puzzle that does not uncurry as expected: no asset id
            logging(debug_logger, "DEBUG", f"TRANSACTION no puzzle data: {e}")
            asset_by_puzzle_hash[puzzle_hash] = None

    def asset_of_spent(coin_id):
        spend = spends.get(coin_id)
        return asset_by_puzzle_hash.get(norm(spend['coin']['puzzle_hash'])) if spend else None

    def actions_of_spent(coin_id, puzzle_hash):
        solution = bytes.fromhex(spends[coin_id]['solution'].removeprefix('0x'))
        return SCAN.solution_actions_text(SCAN.spend_action_times(fingerprint_by_puzzle_hash[puzzle_hash], solution))

    cats = CATNAME.load_cat_names() if any(asset_by_puzzle_hash.values()) else {}
    rows = []
    for action, coins_list in (('remove', tx.removals), ('add', tx.additions)):
        for c in coins_list:
            coin_id = norm(UTILS.calc_coin_id(c['parent_coin_info'], c['puzzle_hash'], uint64(c['amount'])))
            puzzle_hash = norm(c['puzzle_hash'])
            parent = norm(c['parent_coin_info'])
            asset_id = asset_by_puzzle_hash.get(puzzle_hash) or asset_of_spent(parent) if action == 'add' \
                else asset_by_puzzle_hash.get(puzzle_hash)
            ticker = None
            if asset_id:
                known = CATNAME.cat_name(asset_id, cats)
                ticker = known['ticker'] if known and known.get('ticker') else 'CAT'
                amount = f"{cat_amount(int(c['amount']))} {ticker}"
            else:
                amount = UTILS.human_amount(c['amount']).strip()
            parent_spend = spends.get(parent)
            hint = c.get('hint')
            rows.append({
                'action': action,
                'puzzle': names_by_puzzle_hash.get(puzzle_hash),
                'solution_actions': actions_of_spent(coin_id, puzzle_hash) if action == 'remove' and coin_id in spends else '',
                'amount': amount,
                'mojos': int(c['amount']),
                'ticker': ticker,
                'asset_id': f"0x{asset_id}" if asset_id else None,
                'created_by': names_by_puzzle_hash.get(norm(parent_spend['coin']['puzzle_hash']))
                if parent_spend else None,
                'ephemeral': action == 'add' and coin_id in spends or action == 'remove' and parent in spends,
                'hint': PUZ.puzzle_hash_to_address(hint) if hint and len(hint) == 32 else None,
                'coin_id': f"0x{coin_id}",
                'parent': f"0x{parent}",
                'puzzle_hash': f"0x{puzzle_hash}",
            })
    return rows


def fit_text(text, max_len: int) -> str:
    text = str(text)
    if len(text) <= max_len:
        return text
    return text[:max(max_len - 3, 0)] + '...'


def put_text(win, pos: UIgraph.Point, text, P_color, bold=False):
    """create_text that cuts the text at the window border"""
    max_y, max_x = win.getmaxyx()
    if pos.y >= max_y - 1 or pos.x >= max_x - 1:
        return
    ELEMENTS.create_text(win, pos, fit_text(text, max_x - pos.x - 1), P_color, bold)


def human_age(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m {seconds % 60:02d}s"
    return f"{seconds // 3600}h {seconds % 3600 // 60:02d}m"


def fresh_table_colors(rows: list):
    """create_tab trims the columns that do not fit also in its cached color table, a table
    that changes every frame needs a new color table every frame"""
    return [[None] * len(row) for row in rows]


def view_entered(data: dict, key: str = 'drawn_at') -> bool:
    """True in the first frame a view is drawn after it was not (opened, or back from a screen
    opened from it): data is the view's main_scope.data"""
    now = time.time()
    previous = data.get(key)
    data[key] = now
    return previous is None or now - previous > 1.0


def scopeAction_nothing(scope: Scope, screenState: ScreenState, *args):
    return scope


def scopeAction_to_table(tab_name: str):
    """enter in a table: the focus goes to another table of the screen, on its selected row"""
    def to_table(scope: Scope, screenState: ScreenState, *args):
        main = scope.main_scope
        tab = screenState.scopes.get(f"{main.id}_{tab_name}")
        if tab is None or tab.name not in main.sub_scopes:  # no room for it
            return scope
        main.select_sub_scope(tab)
        screenState.activeScope = tab
        return tab
    return to_table


def scopeAction_search_to_table(tab_name: str):
    """enter in a search prompt: the focus goes to the table below it, on its selected row (↑↓
    move through the results); back to the screen when the table has no rows. The screen keeps
    the row count in main_scope.data[f"{tab_name}_rows"]"""
    def to_table(scope: Scope, screenState: ScreenState, *args):
        main = scope.parent_scope
        tab = screenState.scopes.get(f"{main.id}_{tab_name}")
        if tab is None or tab.name not in main.sub_scopes or not main.data.get(f"{tab_name}_rows"):
            return ScopeActions.exit_scope(scope, screenState)
        main.select_sub_scope(tab)
        screenState.activeScope = tab
        return tab
    return to_table


def list_tab_scope(screenState: ScreenState, main_scope: Scope, tab_name: str, scope_activation_func):
    """Scope of a tab that is the only element of the screen. It is active as soon as the
    screen opens and esc goes back to the menu"""
    scope_name = f"{main_scope.id}_{tab_name}"
    if scope_name not in screenState.scopes:
        tab_scope = Scope(scope_name, main_scope.screen, screenState)
        tab_scope.parent_scope = main_scope
        tab_scope.main_scope = main_scope
        tab_scope.exec = ScopeActions.activate_scope
        tab_scope.exec_esc = ScopeActions.exit_scope_N(2)
        tab_scope.exec_own = scope_activation_func
        main_scope.sub_scopes[scope_name] = tab_scope
        tab_scope.visible = True

    tab_scope = screenState.scopes[scope_name]
    if screenState.activeScope is main_scope:
        screenState.activeScope = tab_scope
    return tab_scope


def screen_mempool(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):

    height = screenState.screen_size.y
    width = screenState.screen_size.x

    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()

    win = createFullSubWin(stdscr, screenState, height, width)
    win.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))
    main_win_size = UIgraph.Point(win.getmaxyx()[1], win.getmaxyx()[0])

    C_background = screenState.colors["background"]
    P_text = screenState.colorPairs["body"]
    P_title = screenState.colorPairs["xch"]

    pos = UIgraph.Point(1,1)
    ELEMENTS.create_text_double_space(win, screenState, pos, 'mempool', P_title, C_background,
                                      3, True, inv_color=False)
    # the next block, beside the title and in its shape: the estimate, its background by the timing
    # (green far, white near, orange late), then the last block and the average gap, apart
    block_text, block_details, timing = next_transaction_block_info(main_scope, screenState, fullNodeState)
    pair_name = next_block_pair_name(timing)
    x = pos.x + len('mempool') + 6
    if pair_name is None:
        put_text(win, UIgraph.Point(x, pos.y + 1), block_text, P_text)
    else:
        screenState.help_notes.append("next block: green while it is far, white when it is near, orange when late")
        window = CONF.NEXT_BLOCK_AVERAGE_WINDOW
        window_text = 'hour' if window == 3600 else f"{window // 60} minutes"
        screenState.help_notes.append(f"average: the gap between the transaction blocks of the last {window_text} "
                                      f"before the last one; the next block is the last one plus this average")
        chips = [(block_text, screenState.colorPairs[pair_name])]
        chips += [(detail, screenState.colorPairs["title"]) for detail in block_details]
        for text, pair in chips:
            if x + len(text) + 2 > main_win_size.x - 2:
                break  # dropped when it does not fit (rule 7)
            ELEMENTS.create_text_double_space(win, screenState, UIgraph.Point(x, pos.y), text, pair,
                                              C_background, 3, True)
            x += len(text) + 2 + 2
    pos += UIgraph.Point(0,3)

    scanner = SCAN.MEMPOOL_SCANNER
    scanner.want_fast()
    now = time.time()
    # the scanner drops validated txs only at its next scan, hide them here on time; it keeps
    # for a while the txs that left the mempool without a block yet, hide them
    txs = [tx for tx in scanner.snapshot()
           if (tx.validated_at is None and tx.gone_at is None)
           or (tx.validated_at is not None and now - tx.validated_at <= CONF.MEMPOOL_VALIDATED_TX_DELAY)]
    pending_txs = [tx for tx in txs if tx.validated_at is None]
    total_cost = sum(tx.cost for tx in pending_txs)
    total_fee = sum(tx.fee for tx in pending_txs)
    if fullNodeState.full_node_meta.synced is False:  # a label on the totals table (rule 2), red on white
        table_labels(win, screenState, pos, main_win_size.x - 2, None, None,
                     "the node is syncing, the mempool stays empty until it is synced",
                     screenState.colorPairs["error_label"], bold_title=False)
        pos += UIgraph.Point(0,1)

    # the totals: a table of one row, the titles as its legend; ←→ move between them, y copies them
    under_minimum = {tx.tx_id for tx in SCAN.under_minimum_fee(pending_txs)}
    stats = mempool_stats(len(pending_txs), total_cost, total_fee, len(txs) - len(pending_txs),
                          SCAN.mempool_blocks(pending_txs), len(under_minimum))
    ELEMENTS.create_table(win, screenState, main_scope, "mempool_totals",
                          ELEMENTS.TableSource([[value for _, value in stats]], ['totals'], None),
                          ELEMENTS.TableLook([title for title, _ in stats]),
                          pos, UIgraph.Point(main_win_size.x - 2, MEMPOOL_TOTALS_ROWS), keyboardState, None)
    screenState.help_notes.append("blocks: the cost of the transactions over the cost of a full block, an estimate")
    screenState.help_notes.append("fee per block: the total fee over the estimated blocks")
    pos += UIgraph.Point(0, MEMPOOL_TOTALS_ROWS + 2)  # one empty line under the table and its selection line

    legend = list(MEMPOOL_TX_LEGEND)
    C_validated = screenState.colors["white"]  # just validated: white, then the usual green
    # under the node's minimum fee, in no block of this node: dimmed (mid_gray; gray reads as white,
    # the color of a transaction just validated)
    C_under_minimum = screenState.colors["mid_gray"]

    def validated_color(tx):
        if tx.validated_at is None:
            return None
        remaining = CONF.MEMPOOL_VALIDATED_TX_DELAY - (now - tx.validated_at)
        if remaining <= CONF.MEMPOOL_VALIDATED_TX_FLASH and int(now * 2) % 2:
            return None  # blink off: back to the normal color
        return C_validated

    # the search (rule 4), over the transactions table: it looks in every column at once (and in
    # the whole tx id); the words it found are highlighted in the table, as / in vim
    tab_name = "mempool_txs"
    prompt_length = min(60, main_win_size.x - 4)
    search_scope = ELEMENTS.create_prompt(win, screenState, keyboardState, main_scope, 'mempool_search', pos,
                                          "search: ", prompt_length, P_text, True, False,
                                          custom_scope_function=scopeAction_search_to_table(tab_name),
                                          search=True)
    groups = ELEMENTS.parse_filter(search_scope.data.get('prompt', ''))
    screenState.help_notes.append("search: it looks in every column of the transactions and in the whole tx id")
    rules = SCAN.node_block_rules()
    screenState.help_notes.append(f"dimmed: under the minimum fee of this node ({SCAN.block_minimum_fee_per_cost(rules)} mojos "
                                  f"per cost, minimum_block_fee_per_cost): in none of its blocks")
    screenState.help_notes.append(f"blocks: made as this node makes them, rules from {rules.source}")

    rows = []
    keys = []
    colors = []
    for tx in txs:
        row = mempool_tx_row(tx, now)
        if not ELEMENTS.filter_match(groups, [str(value) for value in row] + [tx.tx_id]):
            continue
        colors.append([validated_color(tx) or (C_under_minimum if tx.tx_id in under_minimum else None)] * len(legend))
        rows.append(row)
        keys.append(tx.tx_id)
    main_scope.data[f"{tab_name}_rows"] = len(rows)
    # the labels of the table right under the bottom row of the prompt (rules 2 and 7), while the
    # filter has text: at the left what it searched, at the right how many it found
    pos_labels = pos + UIgraph.Point(0, 2)
    pos += UIgraph.Point(0, 3)

    # an element of the main scope (not the only one): enter goes into it
    tab_size = UIgraph.Point(main_win_size.x - 2, main_win_size.y - pos.y - 1)
    table_scope = ELEMENTS.create_table(win, screenState, main_scope, tab_name, ELEMENTS.TableSource(rows, keys, colors),
                                        ELEMENTS.TableLook(legend, highlight=ELEMENTS.filter_words(groups)), pos, tab_size,
                                        keyboardState, ScopeActions.open_transaction)
    if groups:
        table_labels(win, screenState, pos_labels, tab_size.x, f"{len(rows):,} of {len(txs):,} found",
                     screenState.colorPairs["title"],
                     f"search results: {search_scope.data.get('prompt', '').strip()}")
    else:
        ELEMENTS.create_table_color_legend(win, screenState, table_scope,
                                           [(None, 'pending'), (C_validated, 'validated'),
                                            (C_under_minimum, 'under min fee')])


# the mempool totals table, its height: the legend (3 rows), its row and the end line of the table
MEMPOOL_TOTALS_ROWS = 5


def mempool_stats(pending: int, total_cost: int, total_fee: int, validated: int, blocks: list = None,
                  under_minimum: int = 0) -> list:
    """The totals of the mempool: (title, value). blocks: the estimated next blocks of this node
    (SCAN.mempool_blocks), counted as the full ones and the share of the last one; without them the
    cost over the cost of a full block. The fee per block is the fee of the transactions in them.
    under_minimum: the transactions under the node's minimum fee, in no block"""
    if blocks is None:
        estimated, block_fee = total_cost / BLOCK_MAX_COST, total_fee
    elif blocks and blocks[0].transactions:
        estimated = len(blocks) - 1 + blocks[-1].total_cost / BLOCK_MAX_COST
        block_fee = sum(tx.fee for b in blocks for tx in b.transactions)
    else:
        estimated, block_fee = 0, 0
    fee_per_block = block_fee / estimated if estimated > 0 else 0
    return [
        ('transactions', f"{pending:,}"),
        ('blocks', f"{estimated:,.2f}"),
        ('under min fee', f"{under_minimum:,}"),
        ('total fee', UTILS.human_amount(total_fee).strip()),  # ui rule 18
        ('fee per block', UTILS.human_amount(round(fee_per_block)).strip()),
        ('cost', f"{total_cost:,}"),
        ('validated', f"{validated:,}"),
    ]


def next_block_pair_name(timing):
    """The color pair of the next transaction block: green while it is far, white when it is near
    (timing, the time left as a share of the average gap, is under CONF.NEXT_BLOCK_SOON), orange
    when it is late; None when the timing is not known"""
    if timing is None:
        return None
    if timing < 0:
        return 'next_block_orange'
    if timing < CONF.NEXT_BLOCK_SOON:
        return 'next_block_white'
    return 'next_block_green'


MEMPOOL_TX_LEGEND = ['bundle hash/tx_id', 'pattern', 'cost', 'fee', 'fee/cost', 'coins in', 'coins out', 'age']


_mempool_patterns = {'key': None, 'labels': {}, 'patterns': {}}  # see mempool_pattern


def mempool_pattern(tx) -> str:
    """The pattern of a mempool transaction, made once: again when the puzzle catalog changes (its files,
    a puzzle seen)"""
    key = (PUZ.catalog_generation(), SCAN.CATALOG.version)
    if _mempool_patterns['key'] != key:
        _mempool_patterns.update(key=key, labels={}, patterns={})
    patterns = _mempool_patterns['patterns']
    if tx.tx_id not in patterns:
        patterns[tx.tx_id] = SCAN.bundle_pattern(SCAN.CATALOG, SCAN.mark_fee_spend(tx.layered_puzzle_fingerprints, tx.fee),
                                                 labels=_mempool_patterns['labels'], counts=True)
    return patterns[tx.tx_id]


def mempool_tx_row(tx, now: float) -> list:
    """Row of a mempool transaction (SCAN.MempoolTx), with the columns of MEMPOOL_TX_LEGEND"""
    return [
        f"0x{tx.tx_id}",  # whole: the table cuts it (ui rule 16), y copies it
        mempool_pattern(tx),
        f"{tx.cost:,}",
        UTILS.human_amount(tx.fee),  # ui rule 18
        f"{tx.fee_per_cost:.2f}",
        tx.coins_in,
        tx.coins_out,
        human_age(now - tx.added_at),
    ]


def next_transaction_block_info(main_scope: Scope, screenState: ScreenState, fullNodeState: FullNodeState):
    """When the next transaction block should come (only those take mempool transactions):
    the last one + the average gap of those of the last hour (CONF.NEXT_BLOCK_AVERAGE_WINDOW,
    before the last one). Times are arrivals: a timestamp +
    WDB.BLOCK_INFUSION_DELAY. The timestamps are read in a thread, again at every new peak.
    Returns (text, details, timing): the estimate; the last block and the average gap, each its
    own text; timing, the time left as a share of the average gap (negative when late), None when
    it is not known (then details is empty)."""
    data = main_scope.data
    peak = fullNodeState.full_node_meta.peak_height
    thread = data.get('tx_block_times_thread')
    if data.get('tx_block_times_peak') != peak and (thread is None or not thread.is_alive()):
        data['tx_block_times_peak'] = peak

        def load_times():
            try:
                data['tx_block_times'] = WDB.recent_transaction_block_timestamps(
                    DB_BLOCKCHAIN_RO, window=CONF.NEXT_BLOCK_AVERAGE_WINDOW)
            except Exception as e:
                data['tx_block_times'] = None
                logging(debug_logger, "DEBUG", f"MEMPOOL tx block times error: {e}")

        thread = _start_screen_thread(screenState, 'tx block times', load_times)
        data['tx_block_times_thread'] = thread

    times = data.get('tx_block_times')
    if times is None:
        return 'next block: reading the chain...', [], None
    if len(times) < 2:
        return 'next block: too few blocks to estimate', [], None
    average_gap = (times[-1] - times[0]) / (len(times) - 1)
    since_last = time.time() - (times[-1] + WDB.BLOCK_INFUSION_DELAY)
    remaining = average_gap - since_last
    timing = remaining / average_gap if average_gap > 0 else None
    details = [f"last {human_age(max(since_last, 0))} ago", f"average {average_gap:.1f}s"]
    if remaining >= 0:
        return f"next block in ~{human_age(remaining)}", details, timing
    return f"next block late {human_age(-remaining)}", details, timing


# the two lists of the puzzles screen: status -> label, tab switches between them
def scopeAction_open_puzzle(scope: Scope, screenState: ScreenState, layered_puzzle_fingerprint: str = None):
    if layered_puzzle_fingerprint is None:
        return scope

    return open_child_screen(scope, screenState, f"puzzle_{layered_puzzle_fingerprint}", screen_puzzle_detail,
                             layered_puzzle_fingerprint=layered_puzzle_fingerprint)




CANDLE_TEST_INFO_MIN = 14  # the columns the tabs leave to the value of the selection (its short form)


def screen_candle_test(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """TEST ONLY (EXPLORING: UI tests, internal/ui-tests.md): the candle graph (CANDLEtiller) on made up trades, one tab a
    shape of data (CANDLE.SAMPLE_SETS)"""

    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()

    win, main_win_size, pos = screen_win(stdscr, screenState, 'candle test')
    P_text = screenState.colorPairs["body"]
    sets = CANDLE.SAMPLE_SETS
    tab = main_scope.cursor_x % len(sets)
    data = main_scope.data
    if 'trades' not in data:
        data['trades'] = {kind: CANDLE.sample_trades(kind) for kind in sets}
    trades = data['trades'][sets[tab]]

    status = f"{len(trades):,} made up trades"
    if trades:
        status += (f" | {datetime.fromtimestamp(min(t.timestamp for t in trades)):%Y-%m-%d} → "
                   f"{datetime.fromtimestamp(max(t.timestamp for t in trades)):%Y-%m-%d}")
    title_end = 1 + len('candle test') + 4 + 2
    if title_end + len(status) <= main_win_size.x - 2:
        put_text(win, UIgraph.Point(title_end, 2), status, P_text, True)
    else:
        put_text(win, pos, status, P_text, True)
        pos += UIgraph.Point(0, 1)
    pos += UIgraph.Point(0, 1)

    # rule 2: the graph 2 lines under the tab titles. On the row of the titles, at the right, the
    # graph has its top bar (the time frames and the value of the selection), as the heat map: the
    # titles leave it room (they scroll), and the graph starts its value after them
    pos_tabs = pos
    pos += UIgraph.Point(0, 3)
    size = UIgraph.Point(main_win_size.x - 2, max(main_win_size.y - pos.y - 1, 8))
    room = size.x - CANDLE.time_frames_width() - CANDLE.INFO_GAP - CANDLE_TEST_INFO_MIN
    titles = [f" {kind.upper()} " for kind in sets]
    tabs_end = ELEMENTS.create_tab_titles(win, screenState, main_scope, pos_tabs, titles, tab, max(room, 20))
    CANDLE.create_candle_graph(win, screenState, keyboardState, main_scope, f"candles_{tab}", pos, size,
                               trades, quote='XCH', base='CAT', top_left=tabs_end + 2)


# the screens the glitch test bends, t switches: the made up table, then real screens drawn without keys
GLITCH_TEST_VIEWS = ['table', 'blocks', 'vdf', 'graph']


def screen_glitch_test(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """TEST ONLY (EXPLORING: UI tests, internal/ui-tests.md): the déjà vu effect (UIgraph.scan_glitch)
    on a made up table (box lines and wide characters) or on a real screen, the blocks, the vdf
    chains or the candle graph; r starts it, t switches the screen"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()
    data = main_scope.data

    if keyboardState.key == 't':
        data['view'] = (data.get('view', 0) + 1) % len(GLITCH_TEST_VIEWS)
    view = GLITCH_TEST_VIEWS[data.get('view', 0)]

    if view == 'table':
        win, main_win_size, pos = screen_win(stdscr, screenState, 'glitch test')
        pairs = [screenState.colorPairs[name] for name in ('body', 'xch', 'title', 'error')]
        put_text(win, pos, "─" * (main_win_size.x - 2), pairs[0])
        for i in range(max(main_win_size.y - pos.y - 3, 0)):
            row = f"│ {9_619_900 + i:>10,} │ 0x{(i * 2654435761) % 16**12:012x}… │ 漢字 ● ▀▌ │ {'█' * (i % 12):<12}│"
            put_text(win, pos + UIgraph.Point(0, i + 1), row, pairs[i % len(pairs)])
    else:
        # the real screen in its own scope, as the quit banner draws the screen under it; it gets
        # the keys (r and t are free in them), so e.g. home moves the band to the peak
        handler = {'blocks': screen_blocks, 'vdf': screen_blocks_vdf, 'graph': screen_candle_test}[view]
        # kept in data: main_scope.update() drops the sub scopes that are not drawn as elements
        view_scope = data.setdefault('view_scopes', {}).get(view)
        if view_scope is None:
            view_scope = Scope(f"glitch_{view}", handler, screenState)
            view_scope.parent_scope = active_scope
            data['view_scopes'][view] = view_scope
        screenState.activeScope = view_scope
        try:
            view_scope.screen(stdscr, keyboardState, screenState, fullNodeState)
        finally:
            screenState.activeScope = active_scope

    if keyboardState.key == 'r' and screenState.glitch_start is None:
        screenState.glitch_start = time.monotonic()
    screenState.footer_text += f"| glitch=r | screen=t ({view}) "


COLORS_VIEW_TABS = ['palette', 'elements', 'data']


def screen_colors(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """DEBUG (EXPLORING: UI tests, internal/ui-tests.md): every color in use (docs/ui-rules.md rule 15),
    one tab a group: the palette with the role of each color, the elements drawn with it (text,
    table, buttons, text field, banner, selection frame) and the data colors (graph bars, block
    band, VDF chains, heat maps). Nothing in it can be selected: ←→ change the tab"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()

    win, main_win_size, pos = screen_win(stdscr, screenState, 'colors')
    P_text = screenState.colorPairs["body"]
    P_white = screenState.colorPairs["down"]
    tab = main_scope.cursor_x % len(COLORS_VIEW_TABS)
    pairs = main_scope.data.setdefault('pairs', {})
    screenState.footer_text += "| tab=←→ "
    width = main_win_size.x - 2
    bottom = main_win_size.y - 2  # the footer line stays free

    def pair(rgb):
        return ELEMENTS.heatmap_pair_fg(screenState, pairs, rgb)

    def swatch(p, rgb, w=4):
        ELEMENTS.create_text(win, p, '█' * w, pair(rgb))

    pos_tabs = pos
    pos += UIgraph.Point(0, 3)
    if tab == 0:
        colors_view_palette(win, screenState, pos, width, bottom, swatch)
    elif tab == 1:
        colors_view_elements(win, screenState, keyboardState, main_scope, pos, width, bottom)
    else:
        colors_view_data(win, screenState, pos, width, bottom, swatch, pair)
    titles = [f" {name} " for name in COLORS_VIEW_TABS]
    ELEMENTS.create_tab_titles(win, screenState, main_scope, pos_tabs, titles, tab, width)


def colors_view_palette(win, screenState, pos, width, bottom, swatch):
    """The colors of COLORS.RGB: a swatch, the name, the value and the role (from the comment of
    COLORStiller: the table there is the one place of the roles)"""
    P_text = screenState.colorPairs["body"]
    P_gray = screenState.colorPairs["menu_title"]
    roles = colors_roles()
    names = list(COLORS.RGB)
    rows = bottom - pos.y
    columns = 1 if len(names) <= rows else 2
    column_w = width // columns
    per_column = -(-len(names) // columns)
    for i, name in enumerate(names):
        p = pos + UIgraph.Point((i // per_column) * column_w, i % per_column)
        if p.y >= bottom:
            continue
        rgb = COLORS.RGB[name]
        swatch(p, rgb)
        text = f"{name:<18}{'%d,%d,%d' % rgb:<12}"
        put_text(win, p + UIgraph.Point(5, 0), fit_text(text, column_w - 6), P_text)
        if column_w - 6 > len(text):
            put_text(win, p + UIgraph.Point(5 + len(text), 0),
                     fit_text(roles.get(name, ''), column_w - 6 - len(text)), P_gray)


def colors_roles() -> dict:
    """The role of each color of COLORS.RGB: the comment on its line in COLORStiller"""
    roles = {}
    try:
        with open(COLORS.__file__) as f:
            for line in f:
                line = line.strip()
                if line.startswith("'") and '#' in line:
                    roles[line.split("'")[1]] = line.split('#', 1)[1].strip()
    except OSError:
        pass
    return roles


def colors_view_elements(win, screenState, keyboardState, main_scope, pos, width, bottom):
    """The elements with their colors: text, a table, buttons, a text field, a banner. They hang
    from a scope of their own, out of main_scope: the arrows never reach them"""
    P_text = screenState.colorPairs["body"]
    C = screenState.colors
    showcase_name = f"{main_scope.id}_colors_showcase"
    if showcase_name not in screenState.scopes:
        showcase = Scope(showcase_name, main_scope.screen, screenState)
        showcase.parent_scope = main_scope
    showcase = screenState.scopes[showcase_name]

    # text, on the left
    texts = [("text", "body"), ("not available", None), ("error", "error"), ("warning", None),
             ("second warning", None), ("highlight for a moment", "down"), ("title of a sub menu", "menu_title"),
             ("text a filter found", "filter_match"), (" warning label of a table ", "error_label")]
    extra = {"not available": C["gray"], "warning": C["yellow_bee"], "second warning": C["orange_ee"]}
    p = UIgraph.Point(pos.x, pos.y)
    for text, pair_name in texts:
        if pair_name is None:
            P = UIgraph.addCustomColorTuple((extra[text], C["background"]), screenState.cursesColors)
        else:
            P = screenState.colorPairs[pair_name]
        put_text(win, p, text, P)
        p += UIgraph.Point(0, 1)
    put_text(win, p, " white on red ", screenState.colorPairs["error_white"])
    put_text(win, p + UIgraph.Point(15, 0), " title ", screenState.colorPairs["xch"])
    put_text(win, p + UIgraph.Point(23, 0), " tab title ", screenState.colorPairs["title"])
    p += UIgraph.Point(0, 2)
    put_text(win, p, " selected row of the active table ", screenState.colorPairs["tab_select"])
    p += UIgraph.Point(0, 1)

    # on the right of the text: buttons, a text field, a banner
    right = UIgraph.Point(pos.x + 38, pos.y)
    y = right.y
    # the palette of the buttons: b shows the next one of COLORS.BUTTON_SCHEMES (EXPLORING: UI tests)
    schemes = COLORS.BUTTON_SCHEMES
    screenState.footer_text += "| buttons=b "
    if keyboardState.key == 'b':
        main_scope.data['button_scheme'] = (main_scope.data.get('button_scheme', 0) + 1) % len(schemes)
    scheme_idx = main_scope.data.get('button_scheme', 0)
    scheme_name, scheme = schemes[scheme_idx]
    rgb = {**COLORS.RGB, **COLORS.NO_NODE_TRY, **COLORS.BUTTON_TRY}

    def color(name):
        return UIgraph.addCustomColor(rgb[name], screenState.cursesColors)

    buttons = [(name, color(scheme[name][0]), color(scheme[name][1])) for name in ('delete', 'ok', 'quit', 'cancel')]
    x = right.x
    button_scopes = []
    for name, C_button, C_label in buttons:
        if x + len(name) + 8 > pos.x + width or y + 3 > bottom:
            break
        button_scopes.append(ELEMENTS.create_button(win, screenState, showcase, name, UIgraph.Point(x, y),
                                                    custom_scope_function=scopeAction_nothing,
                                                    button_type='execution', C_background=C["background"],
                                                    C_text=C_label, C_button=C_button, C_selection=C["gray"]))
        x += len(name) + 9
    if len(button_scopes) > 2:
        showcase.sub_scope_selected = button_scopes[2]  # the white selection line on quit
    y += 4
    put_text(win, UIgraph.Point(right.x, y), "deletes: red, cancel green / loses nothing: orange, cancel yellow",
             screenState.colorPairs["menu_title"])
    put_text(win, UIgraph.Point(right.x, y + 1), f"buttons {scheme_idx + 1}/{len(schemes)}: {scheme_name} (b: next)",
             screenState.colorPairs["down"], True)
    delete_bg, delete_fg = scheme['delete']
    P_no_node = UIgraph.addCustomColorTuple((rgb[delete_fg], rgb[delete_bg]), screenState.cursesColors)
    put_text(win, UIgraph.Point(right.x, y + 2), "  no active full node founded  ", P_no_node, True)
    put_text(win, UIgraph.Point(right.x + 33, y + 2), "the no node screen in the red of delete",
             screenState.colorPairs["menu_title"])

    # a text field with its selection frame (rule 9): ▀ under it, ▌ on its right
    y += 4
    if y + 2 <= bottom:
        label = "search: "
        field_w = min(24, width - 38 - len(label) - 2)
        P_frame = screenState.colorPairs["win_selected"]
        put_text(win, UIgraph.Point(right.x, y), label, P_text)
        put_text(win, UIgraph.Point(right.x + len(label), y), fit_text("text", field_w).ljust(field_w),
                 screenState.colorPairs["text_field"])
        put_text(win, UIgraph.Point(right.x + len(label) + field_w, y), '▌', P_frame)
        put_text(win, UIgraph.Point(right.x, y + 1), '▀' * (len(label) + field_w) + '▘', P_frame)

    # a banner, beside the text field when there is room, else under it
    if width >= 100:
        banner = UIgraph.Point(right.x + 38, y - 1)
    else:
        banner = UIgraph.Point(right.x, y + 3)
    banner_w = min(30, pos.x + width - banner.x)
    lines = ['', ' banner: white on tab_softer', '']
    for n, line in enumerate(lines):
        if banner.y + n < bottom:
            put_text(win, banner + UIgraph.Point(0, n), line.ljust(banner_w), screenState.colorPairs["copy_banner"],
                     bold=(n == 1))

    # a table under them all: alternating rows, a gray row, a yellow row, a section with its rows
    # as a tree (its selected row shows only while it is active: it is the label above); beside
    # it, a table with rows 3 lines tall
    p = UIgraph.Point(pos.x, max(p.y, banner.y + len(lines)) + 2)
    tall_w = 30 if width >= 100 else 0
    table_w = width - tall_w
    rows = [['row 1', 'light', '1.00'], ['row 2', 'dark', '2.00'], ['row 3', 'light', '3.00'],
            ['row 4', 'not available', '4.00'], ['row 5', 'warning', '5.00'],
            [TYPES.TableSection('a section', tree=True), '', ''], ['row 7', 'in the section', '7.00'],
            ['row 8', 'its last row', '8.00']]
    colors = fresh_table_colors(rows)
    colors[3] = [C["gray"]] * 3
    colors[4] = [C["yellow_bee"]] * 3
    room = max(bottom - p.y, 0)
    if room >= 5:
        # create_table is as wide as its window from its x: each table in a window of its own
        table_h = min(room, len(rows) + 4)
        table_win = win.derwin(table_h + 1, table_w, p.y, p.x) if tall_w else win
        ELEMENTS.create_table(table_win, screenState, showcase, f"{showcase.id}_colors_table",
                              ELEMENTS.TableSource(rows, [str(r[0]) for r in rows], colors),
                              ELEMENTS.TableLook(['name', 'kind', 'value'], widths=[8, 14, None]),
                              UIgraph.Point(0, 0) if tall_w else p, UIgraph.Point(table_w, table_h), keyboardState,
                              scopeAction_nothing)
    if room >= 8 and tall_w:
        tall_win = win.derwin(min(room, 11), tall_w, p.y, p.x + table_w)
        ELEMENTS.create_table(tall_win, screenState, showcase, f"{showcase.id}_colors_tall",
                              ELEMENTS.TableSource([['tall', '3 lines'], ['rows', 'text in the middle']]),
                              ELEMENTS.TableLook(['rows', ''], row_height=3),
                              UIgraph.Point(1, 0), UIgraph.Point(tall_w - 1, min(room, 11)), keyboardState,
                              scopeAction_nothing)


def colors_view_data(win, screenState, pos, width, bottom, swatch, pair):
    """The data colors: the graph bars, the block band, the VDF chains, the heat maps"""
    P_white = screenState.colorPairs["down"]
    C = screenState.colors
    p = UIgraph.Point(pos.x, pos.y)

    def row(title, items):
        """title, then for each (label, rgb) a swatch and its label, 3 rows"""
        nonlocal p
        if p.y + 2 > bottom:
            return
        put_text(win, p, title, P_white, True)
        x = p.x
        for label, rgb in items:
            w = max(len(label), 4)
            if x + w > pos.x + width:
                break
            swatch(UIgraph.Point(x, p.y + 1), rgb, w)
            put_text(win, UIgraph.Point(x, p.y + 2), label, screenState.colorPairs["menu_title"])
            x += w + 2
        p += UIgraph.Point(0, 3)

    rgb = COLORS.RGB
    # graph bars, as the candles and the price graphs draw them: on the right when there is room
    bars = UIgraph.Point(pos.x + width - 22, pos.y) if width >= 100 else p
    if bars.y + 6 <= bottom:
        put_text(win, bars, "graph bars: up, down", P_white, True)
        heights = [3, 4, 2, 5, 3, 4, 1, 3]
        for i, h in enumerate(heights):
            P = screenState.colorPairs["up" if i % 3 != 2 else "down"]
            for k in range(h):
                put_text(win, UIgraph.Point(bars.x + i * 2, bars.y + 6 - k), '█', P)
        if bars is p:
            p += UIgraph.Point(0, 8)

    ramp = HEAT.make_ramp(dict(ELEMENTS.BLOCK_FULLNESS_PALETTES)[ELEMENTS.block_band_palette()],
                          ELEMENTS.BLOCK_FULLNESS_STEPS)
    row(f"block band: {ELEMENTS.block_band_palette()}, no tx then empty to full",
        [('no tx', ramp[0])] + [(f"{i * 100 // (len(ramp) - 1)}%", c) for i, c in enumerate(ramp)])
    mempool_ramp = HEAT.make_ramp(COLORS.MEMPOOL_FULLNESS, ELEMENTS.BLOCK_FULLNESS_STEPS)
    row("block band: mempool blocks, empty to full",
        [(f"{i * 100 // (len(mempool_ramp) - 1)}%", c) for i, c in enumerate(mempool_ramp)])
    row("node map: median delays, short to long", [('', c) for c in HEAT.make_ramp(COLORS.NODE_DELAY, MAP_DELAY_STEPS)])
    row("node map: best delays, short to long", [('', c) for c in HEAT.make_ramp(COLORS.NODE_BEST_DELAY, MAP_DELAY_STEPS)])
    row("block band: node status", [('synced', rgb['chia_green']), ('syncing', rgb['orange_ee']),
                                    ('not synced', rgb['red'])])
    row("VDF chains", [('cc', rgb['azure_up']), ('icc', rgb['light_azure']), ('rc', rgb['azure_up']),
                       ('overflow', rgb['yellow_bee']), ('dim', rgb['dark_gray']),
                       ('long slot', rgb['orange_btc'])])
    row("heat maps: reorg forks", [('none', COLORS.HEAT_ZERO)] + [('', c) for c in REORG_FORK_RAMP])
    row("heat maps: reorg depth", [('none', COLORS.HEAT_ZERO)] + [('', c) for c in REORG_DEPTH_RAMP]
        + [('4+', COLORS.HEAT_OVER)])
    row("heat maps: harvester", [('', c) for c in HARVEST_STYLE.ramp] + [('more', COLORS.HEAT_OVER)])
    row("heat maps: log lines", [('none', COLORS.HEAT_ZERO)] + [('', c) for c in COUNT_RAMP])


# EXPLORING: UI tests (internal/ui-tests.md): the title rows of the tag colors screen, the most common
# of the address viewer: (title, type, family of the type, held by, hinted); None type: not known
TAG_COLORS_CASES = [
    ('address', 'XCH', 'XCH', None, False),
    ('my wallet', 'XCH', 'XCH', None, True),
    ('vault', 'XCH', 'XCH', 'in vault', False),
    ('vault cats', 'CAT2', 'CAT', 'in vault', True),
    ('pool address', 'XCH', 'XCH', 'pool contract', False),
    ('nft', 'NFT', 'singleton', None, False),
    ('did', 'DID', 'singleton', None, True),
    ('plot nft', 'plot NFT', 'singleton', None, False),
    ('new address', 'no spent coin', None, None, False),
]


def tag_colors_tags(case, address=True):
    """The boxes of a title row of TAG_COLORS_CASES: [(text, kind)], the kind a key of a tag scheme;
    address 'short': its start and end only"""
    title, type_label, family, held, hinted = case
    tags = [(title, 'title')]
    if address:
        text = encode_puzzle_hash(bytes32(hashlib.sha256(title.encode()).digest()), 'xch')
        tags.append((f"{text[:8]}…{text[-4:]}" if address == 'short' else text, 'address'))
    tags.append((f"type {type_label}", f"type {family}" if family else 'not known'))
    if held:
        tags.append((held, 'held by'))
    if hinted:
        tags.append(('hinted', 'flag'))
    return tags


def screen_tag_colors_test(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """EXPLORING: UI tests (internal/ui-tests.md): the boxes beside a title (the address viewer: the
    address, the type, who holds it, hinted) in each scheme of a group of COLORS.TAG_SCHEME_GROUPS
    (variants of 'by role'; g changes the group), one tab a scheme: its legend, then the common title rows; the last tab, one row in every scheme"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()

    win, main_win_size, pos = screen_win(stdscr, screenState, 'tag colors')
    P_text = screenState.colorPairs["body"]
    if keyboardState.key == 'g':
        main_scope.data['tag_group'] = (main_scope.data.get('tag_group', 0) + 1) % len(COLORS.TAG_SCHEME_GROUPS)
    group_name, schemes = COLORS.TAG_SCHEME_GROUPS[main_scope.data.get('tag_group', 0)]
    put_text(win, UIgraph.Point(1 + len('tag colors') + 4 + 2, 2), f"group: {group_name}", P_text, True)
    tab_names = [name for name, _ in schemes] + ['side by side']
    tab = main_scope.cursor_x % len(tab_names)
    pairs = main_scope.data.setdefault('tag_pairs', {})
    screenState.footer_text += "| scheme=←→ | group=g "
    width = main_win_size.x - 2
    bottom = main_win_size.y - 2  # the footer line stays free
    C_background = screenState.colors["background"]

    def pair(colors):
        if colors not in pairs:
            pairs[colors] = UIgraph.addCustomColorTuple_FAST(
                tuple({**COLORS.RGB, **COLORS.TAG_TRY}[c] for c in colors), screenState.cursesColors)
        return pairs[colors]

    def colors_of(scheme, kind):
        if kind.startswith('type '):
            return scheme.get(kind) or scheme['type']
        return scheme[kind]

    def box(x, y, text, colors):
        ELEMENTS.create_text_double_space(win, screenState, UIgraph.Point(x, y), text, pair(colors),
                                          C_background, 3, True)
        return x + len(text) + 4

    def row(p, scheme, tags):
        """the boxes on one row; the address on its own row when they do not fit, as in the viewer;
        returns where the next row goes, None when it does not fit"""
        lines = 3 if sum(len(t) + 4 for t, _ in tags) <= width - p.x else 6
        if p.y + lines > bottom:
            return None
        x = p.x
        for text, kind in tags:
            if kind == 'gap':
                x += 4
                continue
            if kind == 'address' and lines == 6:
                box(p.x, p.y + 3, text, colors_of(scheme, kind))
                continue
            x = box(x, p.y, text, colors_of(scheme, kind))
        return p + UIgraph.Point(0, lines + 1)

    pos_tabs = pos
    pos += UIgraph.Point(0, 3)
    if tab < len(schemes):
        scheme = schemes[tab][1]
        kinds = COLORS.TAG_KINDS + [k for k in scheme if k not in COLORS.TAG_KINDS]
        p = row(pos, scheme, [(kind, kind) for kind in kinds])  # the legend: each kind in its colors
        for case in TAG_COLORS_CASES:
            if p is None:
                break
            p = row(p, scheme, tag_colors_tags(case))
    else:  # every scheme on a row: three cases side by side, the address of the first one short
        name_w = max(len(name) for name, _ in schemes) + 2
        cases = (TAG_COLORS_CASES[3], TAG_COLORS_CASES[4], TAG_COLORS_CASES[8])
        tags = [t for i, case in enumerate(cases)
                for t in ([('', 'gap')] if i else []) + tag_colors_tags(case, 'short' if i == 0 else False)]
        p = pos
        for name, scheme in schemes:
            if p is None:
                break
            put_text(win, p + UIgraph.Point(0, 1), name, P_text, True)
            p = row(p + UIgraph.Point(name_w, 0), scheme, tags)
            p = p and p + UIgraph.Point(-name_w, 0)
    ELEMENTS.create_tab_titles(win, screenState, main_scope, pos_tabs, [f" {n} " for n in tab_names], tab, width)


NO_NODE_TEXT = "no active full node founded"  # as the main loop (UItiller) writes them
DINKY_TEXT = ["What am I, some dinky puppy terminal?", "I can't even get these punch cards to fit in!"]


def screen_no_node_colors_test(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """EXPLORING: UI tests (internal/ui-tests.md): the colors of the two screens without a view (UItiller
    main loop), the one without a node and the one of a too small terminal, in a scheme of
    COLORS.NO_NODE_SCHEMES; the button 'next colors' (or n) shows the next one, the rows under them all"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()

    title = 'no node colors'
    win, main_win_size, pos = screen_win(stdscr, screenState, title)
    P_text = screenState.colorPairs["body"]
    P_white = screenState.colorPairs["down"]
    data = main_scope.data
    pairs = data.setdefault('no_node_pairs', {})
    schemes = COLORS.NO_NODE_SCHEMES
    rgb = {**COLORS.RGB, **COLORS.NO_NODE_TRY}
    screenState.footer_text += "| next colors=n "

    def pair(background, text):
        if (text, background) not in pairs:
            pairs[(text, background)] = UIgraph.addCustomColorTuple_FAST((rgb[text], rgb[background]),
                                                                         screenState.cursesColors)
        return pairs[(text, background)]

    button = ELEMENTS.create_button(win, screenState, main_scope, 'next colors', pos,
                                    custom_scope_function=ScopeActions.press_enter, button_type='execution')
    if button.data.pop('pressed_enter', False) or keyboardState.key == 'n':
        data['no_node_scheme'] = (data.get('no_node_scheme', 0) + 1) % len(schemes)
    idx = data.get('no_node_scheme', 0)
    name, background, text = schemes[idx]
    P = pair(background, text)
    put_text(win, UIgraph.Point(1 + len(title) + 4 + 2, 2),
             f"{idx + 1}/{len(schemes)}: {name} | {text} on {background}", P_text, True)

    # the two screens side by side, the dinky one as wide as its text; the schemes under them
    width = main_win_size.x - 2
    bottom = main_win_size.y - 2  # the footer line stays free
    top = pos.y + 4
    dinky_w = max(len(t) for t in DINKY_TEXT) + 4
    node_w = width - dinky_w - 2
    preview_h = bottom - top - 1 - (len(schemes) + 2)
    if preview_h < 6 or node_w < len(NO_NODE_TEXT) + 4:
        put_text(win, UIgraph.Point(1, top), "make the window bigger to see the screens", P_text, True)
        return
    put_text(win, UIgraph.Point(1, top), "no node", P_white, True)
    put_text(win, UIgraph.Point(1 + node_w + 2, top), "too small terminal", P_white, True)
    node = win.derwin(preview_h, node_w, top + 1, 1)
    node.bkgd(' ', curses.color_pair(P))
    ELEMENTS.create_blinking_text(node, UIgraph.Point(node_w // 2 - len(NO_NODE_TEXT) // 2, preview_h // 2),
                                  NO_NODE_TEXT, P, bold=True)
    dinky_h = min(preview_h, 8)
    dinky = win.derwin(dinky_h, dinky_w, top + 1, 1 + node_w + 2)
    dinky.bkgd(' ', curses.color_pair(P))
    for i, line in enumerate(DINKY_TEXT):
        ELEMENTS.create_text_aligned(dinky, UIgraph.Point(0, dinky_h // 2 - 1 + i), line, P,
                                     bold=True, align_h=1, align_v=0)

    y = top + 1 + preview_h + 1
    name_w = max(len(n) for n, _, _ in schemes) + 2
    for i, (n, bg, fg) in enumerate(schemes):
        put_text(win, UIgraph.Point(1, y + i), n, P_white if i == idx else P_text, i == idx)
        put_text(win, UIgraph.Point(1 + name_w, y + i), f"  {NO_NODE_TEXT}  ", pair(bg, fg), True)


def screen_block_colors_test(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """EXPLORING: UI tests (internal/ui-tests.md): the color of a transaction block by its fullness, one tab a
    palette (ELEMENTS.BLOCK_FULLNESS_PALETTES): the steps, a made up band, the last blocks of the chain and
    all the palettes side by side. A button sets the palette of the block band, after a confirmation"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()

    win, main_win_size, pos = screen_win(stdscr, screenState, 'block colors')
    P_text = screenState.colorPairs["body"]
    P_white = screenState.colorPairs["down"]
    tab = main_scope.cursor_x % len(ELEMENTS.BLOCK_FULLNESS_PALETTES)
    pairs = main_scope.data.setdefault('fullness_pairs', {})
    ramps = main_scope.data.setdefault('fullness_ramps', {})
    screenState.footer_text += "| palette=←→ "

    def ramp_of(idx):
        if idx not in ramps:
            ramps[idx] = HEAT.make_ramp(ELEMENTS.BLOCK_FULLNESS_PALETTES[idx][1], ELEMENTS.BLOCK_FULLNESS_STEPS)
        return ramps[idx]

    def pair(color):
        return ELEMENTS.heatmap_pair_fg(screenState, pairs, color)

    width = main_win_size.x - 2
    bottom = main_win_size.y - 2  # the footer line stays free

    def fits(p, w, h=1):
        return p.x + w <= width and p.y + h <= bottom

    ramp = ramp_of(tab)
    tab_name = ELEMENTS.BLOCK_FULLNESS_PALETTES[tab][0]
    in_use = ELEMENTS.block_band_palette()
    put_text(win, UIgraph.Point(1 + len('block colors') + 4 + 2, 2),
             f"{len(ELEMENTS.BLOCK_FULLNESS_PALETTES)} palettes, {ELEMENTS.BLOCK_FULLNESS_STEPS} steps"
             f" | on the band: {in_use}", P_text, True)

    # the palette of the tab on the band, after a confirmation (the banner is drawn at the end)
    data = main_scope.data
    if tab_name == in_use:
        put_text(win, pos + UIgraph.Point(0, 1), "this palette is on the band", P_text, True)
    else:
        use_button = ELEMENTS.create_button(win, screenState, main_scope, 'use this palette', pos,
                                            custom_scope_function=ScopeActions.press_enter,
                                            button_type='execution')
        if use_button.data.get('pressed_enter'):
            use_button.data['pressed_enter'] = False
            data['palette_to_use'] = tab_name
            banner_scope = ELEMENTS.confirm_banner_scope(screenState, main_scope, 'palette_banner')
            banner_scope.cursor_x = 1  # cancel is selected when the banner opens
            screenState.activeScope = banner_scope
        if data.get('palette_message'):
            put_text(win, pos + UIgraph.Point(24, 1), fit_text(data['palette_message'], width - 24), P_text)
    pos += UIgraph.Point(0, 4)

    pos_tabs = pos
    pos += UIgraph.Point(0, 3)

    # the steps: the block without transactions, then empty to full
    p = UIgraph.Point(pos.x, pos.y)
    labels = ['no tx'] + [f"{i * 100 // (ELEMENTS.BLOCK_FULLNESS_STEPS - 1)}%" for i in range(ELEMENTS.BLOCK_FULLNESS_STEPS)]
    colors = [ramp[0]] + list(ramp)
    for label, color in zip(labels, colors):
        if not fits(p, 7, 2):
            break
        ELEMENTS.create_text(win, p, '█' * 6, pair(color))
        put_text(win, p + UIgraph.Point(0, 1), label, P_white)
        p += UIgraph.Point(8 if label == 'no tx' else 7, 0)
    pos += UIgraph.Point(0, 3)

    rec = UIgraph.Point(12, 6)
    rec_mini = UIgraph.Point(6, 3)

    def draw_band(p, blocks, title):
        """blocks: (height text, cost or None for no transactions), newest first, like the band"""
        if not fits(p, 20, rec.y + 3):
            return p
        put_text(win, p, title, P_white, True)
        p = p + UIgraph.Point(0, 1)
        x = p.x
        for label, cost in blocks:
            if cost is None:
                if x + rec_mini.x > width:
                    break
                color = ramp[0]
                put_text(win, UIgraph.Point(x, p.y + 3), f"...{label[-2:]}", pair(color), True)
                ELEMENTS.draw_rect(win, UIgraph.Point(x, p.y + 4), rec_mini, pair(color))
                ELEMENTS.create_text(win, UIgraph.Point(x, p.y + 4), "sp3", pair(color), True, inv_color=True)
                x += rec_mini.x + 2
            else:
                if x + rec.x > width:
                    break
                color = ramp[ELEMENTS.block_fullness_step(cost)]
                ELEMENTS.create_text(win, UIgraph.Point(x, p.y), label, pair(color), True)
                ELEMENTS.draw_rect(win, UIgraph.Point(x, p.y + 1), rec, pair(color))
                ELEMENTS.create_text(win, UIgraph.Point(x, p.y + 4), f"cost: {UTILS.human_int(cost)}", pair(color), True, inv_color=True)
                ELEMENTS.create_text(win, UIgraph.Point(x, p.y + 5), f"used: {cost / BLOCK_MAX_COST * 100:.3g}%",
                                     pair(color), True, inv_color=True)
                x += rec.x + 2
        return p + UIgraph.Point(0, rec.y + 3)

    # the last blocks of the chain, if the loader has them, then a made up band with every step
    real = []
    with fullNodeState.lock:
        blocks_loader = fullNodeState.blocks_loader
    if blocks_loader is not None:
        loaded, _ = blocks_loader.get_items_hot_chunks()
        for b in sorted((b for b in loaded if b is not None), key=lambda b: -b.height)[:40]:
            real.append((f"{b.height:_}", b.cost if b.is_transaction_block else None))
    if real:
        pos = draw_band(pos, real, 'last blocks')
    sample = [(f"{100 + i:_}", None if f is None else int(f * BLOCK_MAX_COST)) for i, f in enumerate(ELEMENTS.BLOCK_FULLNESS_SAMPLE)]
    pos = draw_band(pos, sample, 'made up')

    # all the palettes, one row each, the selected one in white
    if fits(pos, 40, 2):
        for idx, (name, _) in enumerate(ELEMENTS.BLOCK_FULLNESS_PALETTES):
            if not fits(pos, 40):
                break
            put_text(win, pos, f"{name:<16}", P_white if idx == tab else P_text, idx == tab)
            x = pos.x + 17
            for i, color in enumerate(ramp_of(idx)):
                ELEMENTS.create_text(win, UIgraph.Point(x, pos.y), '███', pair(color))
                x += 4 if i == 0 else 3  # a gap after the first: it is also the block without transactions
            if name == in_use and fits(UIgraph.Point(x + 1, pos.y), 11):
                put_text(win, UIgraph.Point(x + 1, pos.y), "on the band", P_text)
            pos += UIgraph.Point(0, 1)

    titles = [f" {name.upper()} " for name, _ in ELEMENTS.BLOCK_FULLNESS_PALETTES]
    ELEMENTS.create_tab_titles(win, screenState, main_scope, pos_tabs, titles, tab, width - pos_tabs.x)

    to_use = data.get('palette_to_use')
    lines = [f"Use the palette {to_use} for the block band?",
             f"The blocks are drawn in it from now on, in place of {in_use}.",
             f"The choice is saved in {CONF.SETTINGS_FILE}."]
    if ELEMENTS.create_confirm_banner(win, screenState, main_scope, 'palette_banner', lines, 'use it'):
        try:
            ELEMENTS.set_block_band_palette(to_use)
            data['palette_message'] = f"the band uses {to_use}"
        except OSError as e:
            data['palette_message'] = f"not saved: {e}"


def screen_menu_test(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """TEST ONLY (EXPLORING: UI tests, internal/ui-tests.md): a menu with 25 items, to see a long
    menu scroll and to try the numbers (menu_number_jump): 1 waits for a second digit (12), 3
    moves at once (no item 30)"""
    submenu(stdscr, keyboardState, screenState, fullNodeState,
            [(f"sub menu {i}", screen_puzzles) for i in range(25)])


def screen_puzzles(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """The puzzles menu: all the puzzles seen, how they are classified (the scanners are in
    the services screen)"""
    submenu(stdscr, keyboardState, screenState, fullNodeState, puzzles_menu_items())


def puzzles_menu_items() -> list:
    return [('all puzzles', screen_puzzles_all), ('unknown puzzle mods', screen_puzzles_unknown_mods),
            ('name the unknown', screen_name_the_unknown), ('classification', screen_puzzle_classification),
            ('tails', screen_tails)]


def screen_cats_menu(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """The CATs menu: every CAT (named or not), the CAT watchlist"""
    submenu(stdscr, keyboardState, screenState, fullNodeState, cats_menu_items())


def cats_menu_items() -> list:
    return [('all CATs', screen_cats), ('watchlist', screen_cat_watchlist)]


# the tails menu: the TAIL kinds found by the TAIL scan (SCAN.tail_kinds, the TAILS tab of the
# services screen), the ones whose mod is in the catalog and the unknown ones
# the TAIL runs columns, in the keys banner (?) of every table that shows them
TAIL_RUNS_HELP = TYPES.HelpTable('TAIL runs', [
    ('TAIL runs', 'the spends that ran the TAIL: the CAT layer runs it at an eve spend, or when a spend asks '
                  'to change the supply; mints + melts, unless a TAIL approved a run that changes nothing '
                  '(none on chain so far)'),
    ('mints', 'the runs that add to the supply: an eve spend (coins enter the CAT from outside), or a CAT '
              'coin that adds to it'),
    ('melts', 'the runs that take from the supply: a CAT coin melted back to XCH')])
TAILS_LEGEND = ['TAIL', 'issuance', 'CATs', 'CAT2', 'CAT1', 'revocable', 'TAIL runs', 'mints', 'melts',
                'first run', 'last run', 'mod hash']
UNKNOWN_TAILS_GUESSED = 2  # where the unknown tails tab puts its columns of the analysts' guesses
UNKNOWN_TAILS_GUESSED_LEGEND = ['guessed name', 'guessed issuance']
TAILS_GUESSED_HELP = TYPES.HelpTable('unknown tails', [
    ('guessed name', "the name the analysts (LLMs) gave the TAIL mod (name the unknown, TAILs): ? when not "
                     "sure, / between two analysts that differ; a guess, never applied"),
    ('guessed issuance', 'who can mint and melt, as the analysts guess it'),
    ('TAIL', "unknown until a person writes a name in tail_overrides.json: then ~name")])
TAILS_RELOAD = 30  # s between two reads of the TAIL DB
TAILS_PAGES = ['known tails', 'unknown tails']  # the tabs: the mod in the catalog, or not


def guessed_cells(guesses: list) -> list:
    """The guessed name and issuance of a TAIL mod: the analysts' guesses [(analyst, guess)]
    (SCAN.guessed_tails), each value once, ? after one not sure, / between them"""
    cells = []
    for field in ('name', 'issuance'):
        values = []
        for _, g in guesses:
            v = g.get(field)
            if not v:
                continue
            v = (PUZ.value_label('issuance', v) or v) if field == 'issuance' else v
            v += '' if g.get('sure') else '?'
            if v not in values:
                values.append(v)
        cells.append(' / '.join(values) or '-')
    return cells


def tail_kind_row(k: dict) -> list:
    """A row of the tails views: a TAIL kind of SCAN.tail_kinds"""
    mod_hash = SCAN.tail_mod(k['fingerprint'])[0]
    return [k['label'], PUZ.value_label('issuance', k['issuance']) or '-', f"{k['cat1'] + k['cat2']:,}",
            f"{k['cat2']:,}", f"{k['cat1']:,}", f"{k['revocable']:,}" if k['revocable'] else '-', f"{k['runs']:,}",
            f"{k['mints']:,}", f"{k['melts']:,}", f"{k['first']:,}" if k['first'] else '-', f"{k['last']:,}" if k['last'] else '-', mod_hash]


def screen_tails(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """The TAIL kinds the TAIL scan found, read only, a tab each: the known ones (their mod is in
    the catalog) and the unknown ones, the most CATs first"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()
    data = main_scope.data
    title = 'tails'
    win, main_win_size, pos = screen_win(stdscr, screenState, title)
    screenState.help_notes.append(TAIL_RUNS_HELP)
    page = TAILS_PAGES[main_scope.cursor_x % len(TAILS_PAGES)]
    known = page == 'known tails'
    if screenState.activeScope is main_scope:
        screenState.footer_text += "| switch page=←→ "
    P_text = screenState.colorPairs["body"]

    # the kinds: from the TAIL DB, in a thread (the loading line of the header), again every TAILS_RELOAD s
    def load_tails():
        if not os.path.exists(CONF.DB_TAILS):
            return {'tails': []}
        conn = SCAN.tail_connect()
        try:
            return {'guessed': SCAN.guessed_tails(), 'tails': SCAN.tail_kinds(conn)}
        finally:
            conn.close()

    reload_in_thread(screenState, data, 'the TAIL kinds', load_tails, TAILS_RELOAD,
                     ('tails_loading', 'tails_time', 'tails_error'), error="the TAILs not read: {e}")

    kinds = data.get('tails')
    if kinds is None:
        if data.get('tails_error'):
            put_text(win, pos + UIgraph.Point(0, 1), data['tails_error'], screenState.colorPairs["error_white"])
        return
    shown = [k for k in kinds if (SCAN.tail_mod(k['fingerprint'])[0] in CONF.KNOWN_PUZZLES) == known]
    # the counts of the tab in tags beside the title (rule 1)
    x = 1 + len(title) + 4
    for text in (f"{len(shown):,} of {len(kinds):,} TAIL kinds", f"{sum(k['cat1'] + k['cat2'] for k in shown):,} CATs"):
        if x + len(text) + 2 > main_win_size.x - 2:
            break
        x = ELEMENTS.create_tag(win, screenState, x, 1, text, 'value')
    pos += UIgraph.Point(0, 1)
    table_pos = pos + UIgraph.Point(0, 2)
    legend, widths = list(TAILS_LEGEND), [30, None, None, None, None, None, None, None, None, None, None, 64]
    rows = [tail_kind_row(k) for k in shown]
    if not known:  # the analysts' guesses beside the TAIL, which stays unknown
        screenState.help_notes.append(TAILS_GUESSED_HELP)
        guessed = data.get('guessed') or {}
        at = UNKNOWN_TAILS_GUESSED
        legend[at:at] = UNKNOWN_TAILS_GUESSED_LEGEND
        widths[at:at] = [30, None]
        for row, k in zip(rows, shown):
            row[at:at] = guessed_cells(guessed.get(SCAN.tail_mod(k['fingerprint'])[0], []))
    rows = rows or [["no TAIL yet: run the TAIL scan in services, TAILS" if not kinds else f"no {page[:-1]}"]
                    + [''] * (len(legend) - 1)]
    keys = [k['fingerprint'] for k in shown] or ['-']
    ELEMENTS.create_tab(win, screenState, main_scope, f"tails_{page.split()[0]}", rows, keys,
                        fresh_table_colors(rows), False, table_pos,
                        UIgraph.Point(main_win_size.x - 2, max(main_win_size.y - table_pos.y - 2, 5)),
                        keyboardState, scopeAction_open_tail_cats, True, False, legend, widths, no_cache=True)
    data['tail_label_of'] = {k['fingerprint']: k['label'] for k in shown}
    tab_scope = screenState.scopes.get(f"{main_scope.id}_tails_{page.split()[0]}")
    if shown and screenState.activeScope is tab_scope:
        screenState.footer_text += "| its CATs=enter "
    # the tabs, after the table: the ▀ under the selected one is its top border (rule 2)
    ELEMENTS.create_tab_titles(win, screenState, main_scope, pos, [f" {p.upper()} " for p in TAILS_PAGES],
                               main_scope.cursor_x, main_win_size.x - 4)


def scopeAction_open_tail_cats(scope: Scope, screenState: ScreenState, fingerprint: str = None):
    """enter on a TAIL kind of the tails view: the CATs that use it (not on the row of an empty table)"""
    if fingerprint is None or fingerprint == '-':
        return scope
    label = scope.parent_scope.data.get('tail_label_of', {}).get(fingerprint) or SCAN.tail_label(fingerprint)
    return open_child_screen(scope, screenState, f"tail_cats_{fingerprint}", screen_tail_cats,
                             fingerprint=fingerprint, label=label)


TAIL_CATS_LEGEND = ['ticker', 'name', 'asset id', 'CAT', 'price XCH', '30d XCH', '30d CAT', 'CAT trades',
                    'traded with', 'revocable', 'TAIL runs', 'mints', 'melts', 'first run', 'last run']
TAIL_CATS_WIDTHS = [16, 22, 64, None, None, None, None, None, 16, None, None, None, None, None, None]


def tail_cat_rows(tail_cats: list, cats: dict, search: str, prices: dict = None):
    """The rows of the CATs of one TAIL kind that match the search (ticker, name, asset id), the
    last run first, with their name from the name sources ('-' without one) and their price.
    Returns (rows, keys, named): named, the CAT has a name"""
    groups = ELEMENTS.parse_filter(search)
    prices = prices or {}
    rows, keys, named = [], [], []
    for c in tail_cats:
        cat = cats.get(c['asset_id']) or {}
        price = prices.get(c['asset_id']) or {}
        row = [cat.get('ticker') or '-', cat.get('name') or '-', c['asset_id'], c['versions'],
               price_text(price.get('price')), volume_text(price.get('volume_30d_xch')),
               volume_30d_cat_text(price, cats), *cat_trades_cells(price, cats),
               'yes' if c['revocable'] else '-', f"{c['runs']:,}", f"{c['mints']:,}", f"{c['melts']:,}",
               f"{c['first']:,}", f"{c['last']:,}"]
        if groups and not ELEMENTS.filter_match(groups, row + [f"0x{c['asset_id']}"]):
            continue
        rows.append(row)
        keys.append(c['asset_id'])
        named.append(bool(cat))
    return rows, keys, named


TAIL_GUESSES_LEGEND = ['analyst', 'guessed name', 'guessed issuance', 'sure', 'date', 'pack', 'note']
TAIL_GUESSES_WIDTHS = [22, 30, 16, 4, 10, 18]  # the note after them takes the room left


def widths_between(narrow: list, wide: list, wide_from: int, width: int) -> list:
    """The column widths at this screen width: the narrow ones at 80 columns, the wide ones from
    wide_from on, in between in proportion; a None (the column fits its text) stays None"""
    t = min(max((width - 80) / (wide_from - 80), 0), 1)
    return [None if a is None else round(a + (b - a) * t) for a, b in zip(narrow, wide)]


def tabs_width(texts) -> int:
    """The columns of the tab titles (create_text_double_space adds a space on each side)"""
    return sum(len(text) + 2 for text in texts)


def widths_with_rest(widths: list, table_width: int) -> list:
    """Fixed widths, then a last column as wide as the room they leave: no column moves when the
    rows change (the room left would widen the fixed ones up to their longest text), and the
    last text is not dropped (a text wider than 2/3 of the table would be), cut at the edge"""
    sep = ELEMENTS.TABLE_COLUMN_SEPARATOR
    used = sum(widths) + sep * (len(widths) + 2) + 2
    return list(widths) + [max(table_width - used, 20)]


def tail_guesses_widths(table_width: int) -> list:
    """The widths of the guesses table: the note takes the room left (enter shows it whole)"""
    return widths_with_rest(TAIL_GUESSES_WIDTHS, table_width)
TAIL_GUESSES_HELP = TYPES.HelpTable('the guesses', [
    ('the guesses', "an unknown TAIL (its mod not in the catalog): what each analyst (an LLM) guessed of its "
                    "mod, the newest first; of two guesses of one analyst, the newer. A guess is never applied: "
                    "a person writes the name in tail_overrides.json"),
    ('pack', 'the known-unknown pack the guess was answered in (name the unknown, TAILs)'),
    ('enter', 'on a guess: its whole note in a pop-up; ↑↓ the note of the next guess, enter or esc closes it')])


def tail_guess_rows(guesses: list) -> list:
    """The rows of the guesses table of an unknown TAIL: the analysts' guesses [(analyst, guess)]
    of its mod (SCAN.guessed_tails), the newest first"""
    return [[analyst, g.get('name') or '-', PUZ.value_label('issuance', g.get('issuance')) or g.get('issuance') or '-',
             'yes' if g.get('sure') else 'no',
             (g.get('date') or '-')[:10], g.get('review') or '-', ' '.join((g.get('note') or '-').split())]
            for analyst, g in guesses]


def scopeAction_tail_note(scope: Scope, screenState: ScreenState, name: str = None):
    """enter on a guess of an unknown TAIL (TAIL CATs): its whole note in a pop-up, or the pop-up
    closed (not on the row of an empty table)"""
    data = scope.parent_scope.data
    data['note_open'] = not data.get('note_open') and bool(data.get('guesses'))
    return scope


TAIL_NOTE_MAX_WIDTH = 100


def tail_note_popup(win, screenState: ScreenState, analyst: str, guess: dict):
    """The pop-up of a guess of an unknown TAIL, over the screen: a banner with the analyst, its
    guessed name and issuance, then its whole note, wrapped (cut at the bottom of the screen)"""
    win_h, win_w = win.getmaxyx()
    banner_w = min(win_w - 4, TAIL_NOTE_MAX_WIDTH)
    text_w = banner_w - 8
    lines = textwrap.wrap(' '.join((guess.get('note') or '-').split()), text_w) or ['-']
    lines = lines[:max(win_h - 12, 1)]
    # 1 above, the title, 1, the note, 1, the key, 1, the shadow of the banner
    banner_h = len(lines) + 7
    banner = win.subwin(banner_h, banner_w, win.getbegyx()[0] + max((win_h - banner_h) // 2, 0),
                        win.getbegyx()[1] + (win_w - banner_w) // 2)
    P_banner = screenState.colorPairs["copy_banner"]
    for i in range(banner_h - 1):
        ELEMENTS.create_text(banner, UIgraph.Point(0, i), ' ' * banner_w, P_banner, True)
    issuance = PUZ.value_label('issuance', guess.get('issuance')) or guess.get('issuance') or '-'
    title = fit_text(f"{analyst}: {guess.get('name') or '-'}, {issuance}{'' if guess.get('sure') else ', not sure'}",
                     text_w)
    ELEMENTS.create_text(banner, UIgraph.Point(4, 1), title, P_banner, bold=True)
    for i, line in enumerate(lines):
        ELEMENTS.create_text(banner, UIgraph.Point(4, 3 + i), line, P_banner)
    ELEMENTS.create_text_aligned(banner, UIgraph.Point(0, banner_h - 3), "enter or esc closes", P_banner,
                                 align_h=1)


def screen_tail_cats(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """The CATs of one TAIL kind (opened from the tails view): their name when the name sources
    have one, their price, runs, mints and melts, the last run first; a search; enter opens the
    price screen of the CAT. An unknown TAIL (its mod not in the catalog) has above them the
    table of the analysts' guesses of its mod"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()
    data = main_scope.data
    fingerprint = data['fingerprint']
    mod_hash = SCAN.tail_mod(fingerprint)[0]
    unknown = mod_hash not in CONF.KNOWN_PUZZLES
    title = 'TAIL CATs'
    win, main_win_size, pos = screen_win(stdscr, screenState, title)
    P_text = screenState.colorPairs["body"]
    screenState.help_notes.append(TAIL_RUNS_HELP)
    screenState.help_notes.append(CAT_TRADES_HELP)

    if 'cats' not in data:
        data['cats'] = CATNAME.load_cat_names()
    # the CATs of the TAIL: in a thread, again every CATS_RELOAD s
    def load():
        tail_cats = []
        if os.path.exists(CONF.DB_TAILS):
            conn = SCAN.tail_connect()
            try:
                tail_cats = SCAN.tail_cats(conn, fingerprint)
            finally:
                conn.close()
        guesses = SCAN.guessed_tails().get(mod_hash, []) if unknown else []
        return dict(tail_cats=tail_cats, guesses=guesses)

    reload_in_thread(screenState, data, 'the CATs of the TAIL', load, CATS_RELOAD, ('loading', 'loaded_at', 'error'),
                     error="the CATs not read: {e}")
    # their prices apart: the CATs show without them until they come
    reload_in_thread(screenState, data, 'CAT prices', lambda: {'prices': PRICE.cat_prices()}, PRICES_RELOAD,
                     ('prices_loading', 'prices_time', None))

    tail_cats = data.get('tail_cats')
    cats = data['cats']
    pos += UIgraph.Point(0, 1)
    width = main_win_size.x - 2

    # an unknown TAIL: the analysts' guesses of its mod, a table with its label on the row over it
    if unknown:
        screenState.help_notes.append(TAIL_GUESSES_HELP)
        guess_rows = tail_guess_rows(data.get('guesses') or [])
        if not guess_rows:  # an empty table says why in its first row (rule 20)
            guess_rows = [["loading..." if tail_cats is None else
                           "no analyst guessed this TAIL yet: name the unknown, TAILs"]
                          + [''] * (len(TAIL_GUESSES_LEGEND) - 1)]
        table_labels(win, screenState, pos, width, None, None, 'the guesses')
        height = max(min(len(guess_rows) + 4, 10), 5)
        ELEMENTS.create_tab(win, screenState, main_scope, 'tail_guesses', guess_rows,
                            [str(n) for n in range(len(guess_rows))], fresh_table_colors(guess_rows), False,
                            pos + UIgraph.Point(0, 1), UIgraph.Point(width, height), keyboardState,
                            scopeAction_tail_note, True, False, list(TAIL_GUESSES_LEGEND),
                            tail_guesses_widths(width), no_cache=True)
        pos += UIgraph.Point(0, height + 3)

    prompt_length = min(60, main_win_size.x - 4)
    search_scope = ELEMENTS.create_prompt(win, screenState, keyboardState, main_scope, 'cat_search', pos,
                                          "search: ", prompt_length, P_text, True, False,
                                          custom_scope_function=scopeAction_search_to_table('tail_cats'),
                                          search=True)
    search = search_scope.data.get('prompt', '')
    # the rows made once: again for a new read of the CATs or of the prices, or another search
    made_of, made = data.get('rows_made') or (None, None)
    now_of = (tail_cats, cats, data.get('prices'), search)
    if made is None or any(a is not b for a, b in zip(made_of[:3], now_of)) or made_of[3] != search:
        rows, keys, named = tail_cat_rows(tail_cats or [], cats, search, data.get('prices'))
        # the CATs without a name in gray
        colors = [[None if ok else screenState.colors["gray"]] * len(TAIL_CATS_LEGEND) for ok in named]
        with_name = sum(1 for c in tail_cats or [] if c['asset_id'] in cats)
        data['cat_of'] = {k: cats[k] for k in keys if k in cats}  # the name of a CAT, for its price screen
        made = rows, keys, colors, with_name
        data['rows_made'] = (now_of, made)
    rows, keys, colors, with_name = made

    # the TAIL and the counts in tags beside the title (rule 1)
    tags = [(data['label'], 'type')]
    if tail_cats is not None:
        tags += [(f"{len(tail_cats):,} CATs", 'value'),
                 (f"{with_name:,} with a name", 'value')]
    if search:
        tags.append((f"{len(rows):,} found", 'value'))
    x = 1 + len(title) + 4
    for text, kind in tags:
        if x + len(text) + 2 > main_win_size.x - 2:
            break
        x = ELEMENTS.create_tag(win, screenState, x, 1, text, kind)
    data['tail_cats_rows'] = len(rows)
    if screenState.activeScope is search_scope and rows:
        screenState.footer_text += "| results=enter "

    pos += UIgraph.Point(0, 3)
    table_labels(win, screenState, pos, width, None, None, 'the CATs of this TAIL')
    pos += UIgraph.Point(0, 1)
    if not rows:  # an empty table says why in its first row (rule 20)
        empty = data.get('error') or ("loading..." if tail_cats is None else "no CAT found" if tail_cats
                                      else "no CAT of this TAIL in the TAIL scan")
        rows, keys = [[empty] + [''] * (len(TAIL_CATS_LEGEND) - 1)], ['-']
        colors = fresh_table_colors(rows)
    full_name = f"{main_scope.id}_tail_cats"
    if full_name in screenState.scopes:
        # the columns are sized on the rows: again when the search or the rows change them
        tab_scope = screenState.scopes[full_name]
        if tab_scope.data.get('rows_search') != (search, len(rows)):
            tab_scope.data['rows_search'] = (search, len(rows))
            tab_scope.data['column_sizes'] = tab_scope.data['cached_data_table'] = None
            tab_scope.cursor = 0
        if screenState.activeScope is tab_scope and keys != ['-']:
            screenState.footer_text += "| details=enter "
    ELEMENTS.create_table(win, screenState, main_scope, 'tail_cats',
                          ELEMENTS.TableSource(rows, keys, colors, fixed=True),
                          ELEMENTS.TableLook(list(TAIL_CATS_LEGEND), list(TAIL_CATS_WIDTHS)), pos,
                          UIgraph.Point(main_win_size.x - 2, max(main_win_size.y - pos.y - 2, 5)),
                          keyboardState, scopeAction_open_cat_detail)

    # the whole note of the guess selected, over the screen: enter on a guess opens it, ↑↓ go to
    # the next guess, enter again or esc (out of the table) closes it
    guesses_scope = screenState.scopes.get(f"{main_scope.id}_tail_guesses")
    guesses = data.get('guesses') or []
    if guesses_scope is None or screenState.activeScope is not guesses_scope:
        data['note_open'] = False
    elif data.get('note_open') and guesses:
        analyst, guess = guesses[min(guesses_scope.cursor, len(guesses) - 1)]
        tail_note_popup(win, screenState, analyst, guess)
        screenState.footer_text += "| other guess=↑↓ | close=enter esc "
    elif guesses:
        screenState.footer_text += "| whole note=enter "


KNOWN_CATS_LEGEND = ['ticker', 'name', 'price XCH', '30d XCH', '30d CAT', 'supply', 'mcap XCH', 'CAT trades',
                     'traded with', 'asset id', 'check', 'denom']
KNOWN_CATS_WIDTHS = [8, 13, 10, 9, 12, 10, 10, 10, 11, 13, 12, None]  # at 80 columns
KNOWN_CATS_WIDTHS_WIDE = [12, 24, 12, 11, 16, 14, 14, 10, 16, 64, 24, None]  # from 196 columns: the whole asset id
KNOWN_CATS_WIDE_FROM = 196
PRICES_RELOAD = 60  # s between two reads of the prices in the known CATs view (the live scanner adds trades)


def price_text(value) -> str:
    return CANDLE.format_price(value) if value else '-'


def volume_text(value) -> str:
    if not value:
        return '-'
    return f"{value:,.0f}" if value >= 100 else f"{value:,.2f}" if value >= 1 else CANDLE.format_price(value, 2)


def volume_30d_cat_text(price: dict, cats: dict) -> str:
    vol = (price or {}).get('volume_30d_cat')
    asset = (price or {}).get('volume_30d_cat_asset')
    if not vol or not asset:
        return '-'
    return f"{volume_text(vol)} {trading_ticker(asset, cats)}"


def compact_amount_text(value) -> str:
    if value is None:
        return '-'
    if value == 0:
        return '0'
    if value >= 1e9:
        return f"{value / 1e9:,.2f}B"
    if value >= 1e6:
        return f"{value / 1e6:,.2f}M"
    return f"{value:,.0f}" if value >= 100 else f"{value:,.2f}" if value >= 1 else CANDLE.format_price(value, 2)


def cat_market_cap(supply, price, volume_30d_xch):
    """The supply at the last price, in XCH; None without a trade in XCH in the last 30 days: an old price
    of a few coins says nothing of all of them"""
    return supply * price if supply is not None and price is not None and volume_30d_xch else None


def exact_supply_text(value) -> str:
    if value is None:
        return '-'
    return f"{value:,.3f}".rstrip('0').rstrip('.')


def cat_trades_cells(price: dict, cats: dict) -> list:
    """The columns CAT trades and traded with of a CAT (PRICE.cat_prices): its trades against
    other CATs, all time, and the CAT it traded with the most (its ticker, or the start of its
    asset id), '+N' the others"""
    partners = list((price or {}).get('partners') or {})
    if not partners:
        return ['-', '-']
    top = (cats.get(partners[0]) or {}).get('ticker') or partners[0][:8]
    return [f"{price['cat_trades']:,}", top + (f" +{len(partners) - 1}" if len(partners) > 1 else '')]


CAT_TRADES_HELP = TYPES.HelpTable('CAT trades', [
    ('CAT trades', 'the trades against another CAT, not XCH, all time: a CAT that trades only against '
                   'other CATs has no price in XCH'),
    ('traded with', 'the CAT it traded with the most (its ticker, or the start of its asset id), +N the others'),
    ('market cap', 'the supply at the last price in XCH; - without a trade in XCH in the last 30 days')])


TRADING_PAIR_RELOAD = 60  # s between reads of the distinct pairs and their known CAT names


def trading_asset_label(asset: str, cats: dict) -> str:
    """The ticker and name of a traded asset, or its short id when it has no known name"""
    if asset == PRICE.XCH:
        return 'XCH'
    cat = cats.get(asset) or {}
    ticker, name = (cat.get('ticker') or '').strip(), (cat.get('name') or '').strip()
    label = ticker or name or asset[:8]
    if ticker and name and ticker.casefold() != name.casefold():
        label = f"{ticker} · {name}"
    return label


TRADING_LEGEND = ['pair', 'names', 'trades', 'last trade', 'ids', 'asset ids']
TRADING_WIDTHS = [16, 14, 13, 10, 8, None]  # at 80 columns (the asset ids are for the copy)
TRADING_WIDTHS_WIDE = [24, 40, 13, 10, 17, None]  # from TRADING_WIDE_FROM columns
TRADING_WIDE_FROM = 166


def trading_ticker(asset: str, cats: dict) -> str:
    """The ticker of a traded asset (its name, its short id when it has none)"""
    if asset == PRICE.XCH:
        return 'XCH'
    cat = cats.get(asset) or {}
    return (cat.get('ticker') or '').strip() or (cat.get('name') or '').strip() or asset[:8]


def trading_pair_options(pairs: list, cats: dict, stats: dict = None) -> list:
    """Prompt-dropdown options, the most traded pairs first: searchable ticker, name, source
    aliases and asset ids; the row is the columns of the dropdown: the pair, the names, the trades,
    the last trade and the short ids (only of the assets with a ticker: the others already show
    their id in the pair)"""
    stats = stats or {}
    options = []
    for base, quote in pairs:
        search_text = []
        names, ids = [], []
        for asset in (base, quote):
            search_text.extend((asset, f"0x{asset}"))
            cat = cats.get(asset) or {}
            search_text.extend((cat.get('ticker') or '', cat.get('name') or ''))
            search_text.extend(text or '' for pair in cat.get('sources', {}).values() for text in pair)
            if asset == PRICE.XCH:
                continue
            ticker = trading_ticker(asset, cats)
            name = (cat.get('name') or '').strip()
            if quote != PRICE.XCH:
                names.append(name or ticker)  # a CAT/CAT pair: a name on each side
            elif name and name.casefold() != ticker.casefold():
                names.append(name)
            if ticker != asset[:8]:
                ids.append(asset[:8])
        count, last = stats.get((base, quote), (None, None))
        row = [f"{trading_ticker(base, cats)} / {trading_ticker(quote, cats)}",
               ' / '.join(names),
               f"{count:,} trades" if count is not None else '',
               ago_text(last) if last else '',
               ' '.join(ids)]
        options.append((' '.join(search_text), row, (base, quote), count or 0))
    options.sort(key=lambda option: (-option[3], option[1][0].casefold(), option[2]))
    return [option[:3] for option in options]


def scopeAction_open_trading_pair(scope: Scope, screenState: ScreenState, pair: tuple = None):
    """Enter on a pair in the trading table opens its candle graph"""
    if pair is None:
        return scope
    info = scope.parent_scope.data.get('trading_pair_info', {}).get(pair)
    if info is None:
        return scope
    base, quote = pair
    return open_child_screen(scope, screenState, f"trading_pair_{base}_{quote}", screen_trading_pair,
                             base=base, quote=quote, base_label=info['base_label'], quote_label=info['quote_label'])


def screen_trading(stdscr, keyboardState, screenState: ScreenState, fullNodeState: FullNodeState, figlet=False):
    """The existing CAT/XCH and CAT/CAT pairs: search the pair list, then open its candle graph"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()
    data = main_scope.data

    # opening the view checks for new CAT names (CATNAME.UPDATER); new ones: the pairs read again
    if view_entered(data):
        CATNAME.UPDATER.start()
    generation = CATNAME.UPDATER.generation

    def load_pairs():
        stats = PRICE.load_pair_stats()
        return dict(trading_pairs=sorted(stats), trading_stats=stats, trading_cats=CATNAME.load_cat_names())

    # new CAT names: read again now
    if reload_in_thread(screenState, data, 'trading pairs', load_pairs, TRADING_PAIR_RELOAD,
                        ('pairs_loading', 'pairs_time', 'pairs_error'), due=data.get('names_generation') != generation):
        data['names_generation'] = generation

    with screenState.lock:
        pairs = list(data.get('trading_pairs', []))
        cats = dict(data.get('trading_cats', {}))
        stats = data.get('trading_stats', {})
        loading = data.get('pairs_loading', False)
        error = data.get('pairs_error')

    win, main_win_size, pos = screen_win(stdscr, screenState, 'trading')
    P_text = screenState.colorPairs["body"]
    status = (f"{len(pairs):,} pairs" if pairs else "reading pairs..." if loading
              else "pair list unavailable" if error else "no pairs found")
    if CATNAME.UPDATER.job:
        status += f" | names: {CATNAME.UPDATER.job}"
    title_end = 1 + len('trading') + 4 + 2
    if title_end + len(status) <= main_win_size.x - 2:
        put_text(win, UIgraph.Point(title_end, 2), status, P_text, True)
    else:
        put_text(win, pos, status, P_text, True)
        pos += UIgraph.Point(0, 1)
    if error:
        put_text(win, pos, fit_text(f"pairs not read: {error}", main_win_size.x - 3),
                 screenState.colorPairs["error"], True)
        pos += UIgraph.Point(0, 1)
    pos += UIgraph.Point(0, 1)

    # built again only when the pairs or the names change (2,000+ pairs, every frame is too much)
    loaded = (id(data.get('trading_pairs')), id(data.get('trading_cats')))
    if data.get('trading_options_of') != loaded:
        data['trading_options_of'] = loaded
        data['trading_options'] = trading_pair_options(pairs, cats, stats)
        data['trading_pair_info'] = {
            key: {'base_label': trading_asset_label(key[0], cats), 'quote_label': trading_asset_label(key[1], cats)}
            for _, _, key in data['trading_options']
        }
    options = data['trading_options']

    # the search: the table follows the text while it is typed (like known CATs)
    prompt_length = min(60, main_win_size.x - 4)
    search_scope = ELEMENTS.create_prompt(win, screenState, keyboardState, main_scope, 'trading_search', pos,
                                          "search: ", prompt_length, P_text, True, False,
                                          custom_scope_function=scopeAction_search_to_table('trading_pairs'),
                                          search=True)
    search = search_scope.data.get('prompt', '')
    found = ELEMENTS.filter_prompt_dropdown_options(options, search)
    data['trading_pairs_rows'] = len(found)
    put_text(win, pos + UIgraph.Point(prompt_length + 3, 0), f"{len(found):,} found", P_text)
    if screenState.activeScope is search_scope and found:
        screenState.footer_text += "| results=enter "
    pos += UIgraph.Point(0, 3)

    if not found:
        empty = "reading pairs..." if loading and not pairs else ("no trade pairs" if not pairs else "no pair found")
        put_text(win, pos + UIgraph.Point(0, 1), empty, P_text)
        return
    # the whole asset ids at the end, for the copy banner (ui-rules, 14)
    rows = [list(row) + [' '.join(a for a in key if a != PRICE.XCH)] for _, row, key in found]
    keys = [key for _, _, key in found]

    tab_name = 'trading_pairs'
    full_name = f"{main_scope.id}_{tab_name}"
    if full_name in screenState.scopes:
        # the columns are sized on the rows: again when the search changes them
        tab_scope = screenState.scopes[full_name]
        if tab_scope.data.get('rows_search') != search:
            tab_scope.data['rows_search'] = search
            tab_scope.data['column_sizes'] = tab_scope.data['cached_data_table'] = None
            tab_scope.cursor = 0
        if screenState.activeScope is tab_scope:
            screenState.footer_text += "| candle graph=enter "
    ELEMENTS.create_tab(win, screenState, main_scope, tab_name, rows, keys, fresh_table_colors(rows), False, pos,
                        UIgraph.Point(main_win_size.x - 2, max(main_win_size.y - pos.y - 2, 5)),
                        keyboardState, scopeAction_open_trading_pair, False, False, list(TRADING_LEGEND),
                        column_widths=widths_between(TRADING_WIDTHS, TRADING_WIDTHS_WIDE, TRADING_WIDE_FROM,
                                                     main_win_size.x), no_cache=True)


def known_cat_rows(cats: dict, search: str, prices: dict = None, supplies: dict = None):
    """The rows of the known CATs that match the search (in the ticker, the names of both
    sources, the asset id), sorted by ticker, with the last price in XCH, the XCH and the most traded
    other CAT of the last 30 days (PRICE.cat_prices), total supply and market cap (cat_market_cap). Returns (rows, keys, checked flags)"""
    prices = prices or {}
    supplies = supplies or {}
    groups = ELEMENTS.parse_filter(search)  # and, or, not, exact text (ELEMENTS.FILTER_HELP)
    found = []
    for asset_id, c in cats.items():
        if groups:
            texts = [asset_id, f"0x{asset_id}"] + [t or '' for pair in c['sources'].values() for t in pair]
            if not ELEMENTS.filter_match(groups, texts):
                continue
        found.append((asset_id, c))
    found.sort(key=lambda item: ((item[1]['ticker'] or '~').casefold(), item[0]))

    rows, keys, checked = [], [], []
    for asset_id, c in found:
        src = c['sources']
        if c['checked']:
            check = '2 sources'
        elif len(src) == 1:
            check = f"only {next(iter(src))}"
        else:
            # the tickers the sources give: the first one is shown in the ticker column
            check = 'differs: ' + ' / '.join(t or '-' for t, _ in src.values())
        if c['shared_ticker']:
            check += ', shared ticker'
        price = prices.get(asset_id) or {}
        sup = supplies.get(asset_id)
        supply_val = sup['supply'] if sup else None
        p = price.get('price')
        mcap_val = cat_market_cap(supply_val, p, price.get('volume_30d_xch'))
        rows.append([c['ticker'] or '-', c['name'] or '-', price_text(p),
                     volume_text(price.get('volume_30d_xch')), volume_30d_cat_text(price, cats),
                     compact_amount_text(supply_val),
                     compact_amount_text(mcap_val), *cat_trades_cells(price, cats), asset_id, check,
                     str(c['denom']) if c['denom'] else '-'])
        keys.append(asset_id)
        checked.append(c['checked'] and not c['shared_ticker'])
    return rows, keys, checked


CATS_PAGES = ['known', 'unknown']  # the tabs of the CATs screen: with a name, without one
UNKNOWN_CATS_LEGEND = ['asset id', 'CAT', 'TAIL', 'issuance', 'price XCH', '30d XCH', '30d CAT', 'supply',
                       'mcap XCH', 'CAT trades', 'traded with', 'revocable', 'TAIL runs', 'mints', 'melts',
                       'first run', 'last run']
UNKNOWN_CATS_WIDTHS = [64, None, 30, None, None, None, None, None, None, None, 16, None, None, None, None, None, None]
CATS_RELOAD = 30  # s between two reads of the CATs of the TAIL scan


def unknown_cat_rows(tail_cats: list, cats: dict, search: str, prices: dict = None, supplies: dict = None):
    """The rows of the unknown CATs (found by the TAIL scan, no name in the name sources) that
    match the search (asset id, TAIL, issuance), the last run first, with the last price in XCH,
    the XCH and the most traded other CAT of the last 30 days, total supply and market cap
    (cat_market_cap). Returns (rows, keys)"""
    groups = ELEMENTS.parse_filter(search)
    prices = prices or {}
    supplies = supplies or {}
    rows, keys = [], []
    for c in tail_cats:
        if c['asset_id'] in cats:
            continue
        price = prices.get(c['asset_id']) or {}
        sup = supplies.get(c['asset_id'])
        supply_val = sup['supply'] if sup else None
        p = price.get('price')
        mcap_val = cat_market_cap(supply_val, p, price.get('volume_30d_xch'))
        row = [c['asset_id'], c['versions'], c['tail'], PUZ.value_label('issuance', c['issuance']) or '-',
               price_text(p), volume_text(price.get('volume_30d_xch')), volume_30d_cat_text(price, cats),
               compact_amount_text(supply_val),
               compact_amount_text(mcap_val), *cat_trades_cells(price, cats),
               'yes' if c['revocable'] else '-', f"{c['runs']:,}", f"{c['mints']:,}", f"{c['melts']:,}",
               f"{c['first']:,}", f"{c['last']:,}"]
        if groups and not ELEMENTS.filter_match(groups, row + [f"0x{c['asset_id']}"]):
            continue
        rows.append(row)
        keys.append(c['asset_id'])
    return rows, keys


def known_cat_sort_keys(rows: list, keys: list, cats: dict, prices: dict = None, supplies: dict = None) -> list:
    """The sort values of the KNOWN tab rows, matching KNOWN_CATS_LEGEND"""
    prices = prices or {}
    supplies = supplies or {}
    out = []
    for row, asset_id in zip(rows, keys):
        c = cats.get(asset_id) or {}
        price = prices.get(asset_id) or {}
        sup = supplies.get(asset_id)
        supply_val = sup['supply'] if sup else None
        p = price.get('price')
        mcap_val = cat_market_cap(supply_val, p, price.get('volume_30d_xch'))
        out.append((c.get('ticker') or None, c.get('name') or None, p,
                    price.get('volume_30d_xch') or None, price.get('volume_30d_cat') or None,
                    supply_val, mcap_val, price.get('cat_trades') or None,
                    None if row[8] == '-' else row[8], asset_id, row[10], c.get('denom')))
    return out


def unknown_cat_sort_keys(rows: list, keys: list, tail_cats: list, prices: dict = None, supplies: dict = None) -> list:
    """The sort values of the UNKNOWN tab rows, matching UNKNOWN_CATS_LEGEND"""
    prices = prices or {}
    supplies = supplies or {}
    by_id = {c['asset_id']: c for c in tail_cats or []}
    out = []
    for row, asset_id in zip(rows, keys):
        c = by_id.get(asset_id) or {}
        price = prices.get(asset_id) or {}
        sup = supplies.get(asset_id)
        supply_val = sup['supply'] if sup else None
        p = price.get('price')
        mcap_val = cat_market_cap(supply_val, p, price.get('volume_30d_xch'))
        out.append((asset_id, row[1], row[2], None if row[3] == '-' else row[3], p,
                    price.get('volume_30d_xch') or None, price.get('volume_30d_cat') or None,
                    supply_val, mcap_val, price.get('cat_trades') or None,
                    None if row[10] == '-' else row[10], 1 if c.get('revocable') else 0,
                    c.get('runs'), c.get('mints'), c.get('melts'), c.get('first'), c.get('last')))
    return out


def cat_detail_pair_sort_keys(base_ticker: str, pairs: list, cats: dict) -> list:
    """The sort values of the PAIRS tab rows, matching CAT_PAIRS_LEGEND"""
    out = []
    for p in pairs:
        quote = p['quote']
        quote_ticker = trading_ticker(quote, cats)
        counterparty = 'XCH' if quote == PRICE.XCH else ((cats.get(quote) or {}).get('name') or None)
        out.append((f"{base_ticker} / {quote_ticker}", counterparty, p['price'],
                    p['volume_24h'] or None, p.get('volume_30d') or None, p.get('volume_1y') or None,
                    p['trades'], p['last_timestamp'], ', '.join(p['venues']) or None,
                    None if quote == PRICE.XCH else quote))
    return out


def scopeAction_search_to_cats(scope: Scope, screenState: ScreenState, *args):
    """enter in the search of the CATs screen: into the table of the tab shown"""
    return scopeAction_search_to_table(scope.parent_scope.data.get('cats_table', 'known_cats'))(scope, screenState, *args)


def screen_cats(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """The CATs, a tab each: KNOWN, the CATs with a name in the name sources (CATNAME: Dexie and
    Spacescan today; checked: both sources give it the same ticker, the others in gray), enter
    opens the price screen; UNKNOWN, the CATs the TAIL scan found that have no name (their TAIL,
    price, runs), enter opens the price screen too. One search prompt for both"""

    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()

    title = 'CATs'
    win, main_win_size, pos = screen_win(stdscr, screenState, title)
    P_text = screenState.colorPairs["body"]
    data = main_scope.data
    page = CATS_PAGES[main_scope.cursor_x % len(CATS_PAGES)]
    data['cats_table'] = f"{page}_cats"
    screenState.help_notes.append(CAT_TRADES_HELP)
    if page == 'unknown':
        screenState.help_notes.append(TAIL_RUNS_HELP)
    if screenState.activeScope is main_scope:
        screenState.footer_text += "| switch page=←→ "

    # the names: from the names DB, read again when the updater saved new ones; opening the view
    # checks for an update (CATNAME.UPDATER: the sources are asked when the names are old)
    if view_entered(data):
        CATNAME.UPDATER.start()
    if data.get('cats_generation') != CATNAME.UPDATER.generation or 'cats' not in data:
        data['cats_generation'] = CATNAME.UPDATER.generation
        data['cats'] = CATNAME.load_cat_names()

    # the prices: from the price DB, in a thread, again every PRICES_RELOAD seconds
    reload_in_thread(screenState, data, 'CAT prices', lambda: {'prices': PRICE.cat_prices()}, PRICES_RELOAD,
                     ('prices_loading', 'prices_time', None))
    # the supplies: from the TAIL DB, in a thread, again every CATS_RELOAD seconds
    reload_in_thread(screenState, data, 'CAT supplies', lambda: {'supplies': SCAN.cat_supplies()}, CATS_RELOAD,
                     ('supplies_loading', 'supplies_time', None))

    cats = data['cats']
    job = CATNAME.UPDATER.job
    errors = dict(CATNAME.UPDATER.errors)

    # the CATs of the TAIL scan (the unknown tab): in a thread, again every CATS_RELOAD s
    def load_tail_cats():
        if not os.path.exists(CONF.DB_TAILS):
            return {'tail_cats': []}
        conn = SCAN.tail_connect()
        try:
            return {'tail_cats': SCAN.tail_cats(conn)}
        finally:
            conn.close()

    if page == 'unknown':
        reload_in_thread(screenState, data, 'the CATs of the TAIL scan', load_tail_cats, CATS_RELOAD,
                         ('tail_cats_loading', 'tail_cats_time', None), keep={'tail_cats': []})

    cats = data['cats']
    tail_cats = data.get('tail_cats')
    job = CATNAME.UPDATER.job
    errors = dict(CATNAME.UPDATER.errors)

    line = job or ' | '.join(f"{source} failed: {e}" for source, e in errors.items())
    if line:
        put_text(win, pos, line[:main_win_size.x - 3],
                 screenState.colorPairs["error_white"] if not job else P_text)
        pos += UIgraph.Point(0, 1)
    pos += UIgraph.Point(0, 1)

    # the search: the table follows the text while it is typed
    prompt_length = min(60, main_win_size.x - 4)
    search_scope = ELEMENTS.create_prompt(win, screenState, keyboardState, main_scope, 'cat_search', pos,
                                          "search: ", prompt_length, P_text, True, False,
                                          custom_scope_function=scopeAction_search_to_cats, search=True)
    search = search_scope.data.get('prompt', '')
    # the rows and the counts of a tab made once: again for other names, CATs, prices or supplies, or another search
    prices = data.get('prices')
    supplies = data.get('supplies')
    made_of, made = data.get(f'{page}_made') or (None, None)
    now_of = (cats, tail_cats, prices, supplies, search)
    fresh = made is None or any(a is not b for a, b in zip(made_of[:4], now_of)) or made_of[4] != search
    if page == 'known':
        widths = widths_between(KNOWN_CATS_WIDTHS, KNOWN_CATS_WIDTHS_WIDE, KNOWN_CATS_WIDE_FROM, main_win_size.x)
        legend, action = list(KNOWN_CATS_LEGEND), scopeAction_open_cat_detail
        empty = "no CAT found" if cats else (job or "no names yet")
        if fresh:
            rows, keys, checked = known_cat_rows(cats, search, prices, supplies)
            sort_keys = known_cat_sort_keys(rows, keys, cats, prices, supplies)
            # the counts in tags beside the title (rule 1)
            by_source = {}
            for c in cats.values():
                for source in c['sources']:
                    by_source[source] = by_source.get(source, 0) + 1
            tags = [f"{len(cats):,} CATs", f"{sum(c['checked'] for c in cats.values()):,} in 2 sources"] + \
                [f"{source} {n:,}" for source, n in by_source.items()]
    else:
        legend, widths, action = list(UNKNOWN_CATS_LEGEND), list(UNKNOWN_CATS_WIDTHS), scopeAction_open_cat_detail
        empty = "no CAT found" if tail_cats else "no CAT yet: run the TAIL scan in services, TAILS" \
            if tail_cats is not None else "loading..."
        if fresh:
            rows, keys = unknown_cat_rows(tail_cats or [], cats, search, prices, supplies)
            sort_keys = unknown_cat_sort_keys(rows, keys, tail_cats or [], prices, supplies)
            checked = [True] * len(rows)
            unnamed = [c['asset_id'] for c in tail_cats or [] if c['asset_id'] not in cats]
            priced = sum(1 for a in unnamed if ((prices or {}).get(a) or {}).get('price') is not None)
            tags = [f"{len(unnamed):,} CATs without a name", f"of {len(tail_cats):,} found by the TAIL scan",
                    f"{priced:,} with a price"] if tail_cats else []
    if fresh:
        colors = [[None if ok else screenState.colors["gray"]] * len(legend) for ok in checked]
        # the CAT of a row, for its price screen
        made = rows, keys, colors, sort_keys, tags, {k: cats[k] for k in keys if k in cats}
        data[f'{page}_made'] = (now_of, made)
    rows, keys, colors, sort_keys, tags, data['cat_of'] = made
    tags = list(tags)
    if search:
        tags.append(f"{len(rows):,} found")
    x = 1 + len(title) + 4
    for text in tags:
        if x + len(text) + 2 > main_win_size.x - 2:
            break
        x = ELEMENTS.create_tag(win, screenState, x, 1, text, 'value')
    data[f"{page}_cats_rows"] = len(rows)
    if screenState.activeScope is search_scope and rows:
        screenState.footer_text += "| results=enter "
    tabs_pos = pos + UIgraph.Point(0, 3)
    pos = tabs_pos + UIgraph.Point(0, 2)

    if not rows:  # an empty table says why in its first row (rule 20)
        rows, keys, sort_keys = [[empty] + [''] * (len(legend) - 1)], ['-'], None
        colors = fresh_table_colors(rows)

    tab_name = f"{page}_cats"
    full_name = f"{main_scope.id}_{tab_name}"
    if full_name in screenState.scopes:
        # the columns are sized on the rows: again when the search changes them
        tab_scope = screenState.scopes[full_name]
        if tab_scope.data.get('rows_search') != (search, len(rows)):
            tab_scope.data['rows_search'] = (search, len(rows))
            tab_scope.data['column_sizes'] = tab_scope.data['cached_data_table'] = None
            tab_scope.cursor = 0
        if screenState.activeScope is tab_scope:
            screenState.footer_text += "| details=enter "
    table_scope = ELEMENTS.create_table(win, screenState, main_scope, tab_name,
                                        ELEMENTS.TableSource(rows, keys, colors, fixed=True, sort_keys=sort_keys),
                                        ELEMENTS.TableLook(legend, widths), pos,
                                        UIgraph.Point(main_win_size.x - 2, max(main_win_size.y - pos.y - 2, 5)),
                                        keyboardState, action)
    # the tabs, after the table: the ▀ under the selected one is its top border (rule 2)
    cats_legend = [(None, '2 sources'), (screenState.colors["gray"], '1 source')] if page == 'known' else None
    ELEMENTS.create_tab_titles(win, screenState, main_scope, tabs_pos, [f" {p.upper()} " for p in CATS_PAGES],
                               main_scope.cursor_x, color_legend=cats_legend, table_scope=table_scope)
    if page == 'known':  # in the unknown tab every row has the same color
        screenState.help_notes.append("2 sources: both name sources agree on the ticker; gray: 1 source, differing "
                                      "ticker, or shared ticker (another CAT has it too)")
    save_cat_banner(win, screenState, keyboardState, screenState.scopes.get(full_name), keys, cats)


def save_cat_banner(win, screenState: ScreenState, keyboardState, tab_scope: Scope, keys: list, cats: dict):
    """w on a CAT of a table: the banner that saves it to the CAT watchlist, with a name (its
    ticker to start with) and notes, as w in the address viewer"""
    banner_name = 'save_CAT_banner'
    save_scope = screenState.scopes.get(banner_name)
    prefill = None
    if tab_scope is not None and screenState.activeScope is tab_scope and keys and keys[0] != '-':
        screenState.footer_text += "| save_to_watchlist=w "
        if 'w' in keyboardState.keys:
            asset_id = tab_scope.data.get('selected_key') or keys[tab_scope.cursor % len(keys)]
            tab_scope.main_scope.data['save_cat'] = asset_id
            prefill = (cats.get(asset_id) or {}).get('ticker') or ''
            screenState.activeScope = save_scope  # None the first time: the banner makes its scope
    if prefill is not None or (save_scope is not None and (screenState.activeScope is save_scope or
                                                           screenState.activeScope.name in save_scope.sub_scopes)):
        ELEMENTS.create_save_address_banner(win, screenState, tab_scope, tab_scope.main_scope.data['save_cat'],
                                            'CAT', ScopeActions.save_cat, prefill=prefill, notes=True,
                                            prefill_note='' if prefill is not None else None)


def cat_watchlist_rows(path, cats: dict, prices: dict) -> tuple:
    """(rows, keys, colors, entries) of the CAT watchlist CSV (asset id, name, notes), with the
    ticker of the name sources and the last price; key: the asset id (None for a line that is not
    an asset id, shown in the error color); entries: (asset id, name) as the file writes them, to
    delete a line"""
    if not path.exists():
        WDB.save_csv(path, [('#asset id', 'name', 'some notes')])
    rows, keys, colors, entries = [], [], [], []
    for line in WDB.load_csv_no_comments(path):
        if not line:
            continue
        asset_id, name, notes = (list(line) + ['', ''])[:3]
        entries.append((asset_id, name))
        asset_hex = asset_id.strip().removeprefix('0x').lower()
        valid = len(asset_hex) == 64 and all(c in '0123456789abcdef' for c in asset_hex)
        if not valid:
            rows.append([name, '', '', '', '', f"ERROR: not an asset id - {asset_id}", notes])
            keys.append(None)
            colors.append(['error_white'] * 7)
            continue
        price = prices.get(asset_hex) or {}
        rows.append([name, (cats.get(asset_hex) or {}).get('ticker') or '-', price_text(price.get('price')),
                     volume_text(price.get('volume_30d_xch')), volume_30d_cat_text(price, cats), asset_hex, notes])
        keys.append(asset_hex)
        colors.append([None] * 7)
    return rows, keys, colors, entries


CAT_WATCHLIST_LEGEND = ['name', 'ticker', 'price XCH', '30d XCH', '30d CAT', 'asset id', 'notes']
CAT_WATCHLIST_WIDTHS = [None, None, None, None, None, 64, None]  # the whole asset id


def screen_cat_watchlist(stdscr, keyboardState: KeyboardState, screenState: ScreenState, fullNodeState: FullNodeState, figlet=False):
    """The CATs saved in db/user/cat_watchlist.csv (w in all CATs), with their ticker and last price:
    enter opens the price screen, d deletes an entry"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()

    title = 'CAT watchlist'
    win, main_win_size, pos = screen_win(stdscr, screenState, title)
    data = main_scope.data
    if data.get('cats_generation') != CATNAME.UPDATER.generation or 'cats' not in data:
        data['cats_generation'] = CATNAME.UPDATER.generation
        data['cats'] = CATNAME.load_cat_names()
    # the prices: from the price DB, in a thread, again every PRICES_RELOAD seconds
    reload_in_thread(screenState, data, 'CAT prices', lambda: {'prices': PRICE.cat_prices()}, PRICES_RELOAD,
                     ('prices_loading', 'prices_time', None))
    # the supplies: from the TAIL DB, in a thread, again every CATS_RELOAD seconds
    reload_in_thread(screenState, data, 'CAT supplies', lambda: {'supplies': SCAN.cat_supplies()}, CATS_RELOAD,
                     ('supplies_loading', 'supplies_time', None))

    cats = data['cats']
    path = CONF.USER_CAT_WATCHLIST
    rows, keys, colors, entries = cat_watchlist_rows(path, cats, data.get('prices') or {})
    saved = sum(k is not None for k in keys)
    ELEMENTS.create_tag(win, screenState, 1 + len(title) + 4, 1, f"{saved:,} CAT{'s' if saved != 1 else ''}", 'value')
    colors = [[screenState.colorPairs[c] if c else None for c in row] for row in colors]
    if not rows:  # an empty table says why in its first row (rule 20)
        rows, keys, colors = [["no CAT yet: w on a CAT of all CATs saves it"] + [''] * 6], [None], [[None] * 7]
    data['cat_of'] = {k: cats[k] for k in keys if k in cats}

    # the table takes the keys when the screen opens; esc leaves the screen
    tab_name = "cat_watchlist"
    scope_name = f"{main_scope.id}_{tab_name}"
    if scope_name not in screenState.scopes:
        tab_scope = Scope(scope_name, main_scope.screen, screenState)
        tab_scope.parent_scope = main_scope
        tab_scope.main_scope = main_scope
        tab_scope.exec = ScopeActions.activate_scope
        tab_scope.exec_esc = TYPES.ScopeActions.exit_scope_N(2)
        tab_scope.exec_own = scopeAction_open_cat_detail
        main_scope.sub_scopes[tab_name] = tab_scope
        tab_scope.visible = True
    tab_scope = screenState.scopes[scope_name]
    if screenState.activeScope is main_scope:
        screenState.activeScope = tab_scope

    screenState.help_notes.append(f"CAT watchlist: the CATs of {path}; w in all CATs adds one, the file can be "
                                  f"edited too (asset id, name, notes)")
    if screenState.activeScope is tab_scope and entries:
        screenState.footer_text += "| details=enter | delete=d "
        # d (or delete): remove the selected entry, after a confirmation (rule 5)
        if keyboardState.delete:
            data['entry_to_delete'] = entries[tab_scope.cursor % len(entries)]
            banner_scope = ELEMENTS.confirm_banner_scope(screenState, tab_scope, 'delete_cat_banner')
            banner_scope.cursor_x = 1  # cancel is selected when the banner opens
            screenState.activeScope = banner_scope
    ELEMENTS.create_table(win, screenState, main_scope, tab_name,
                          ELEMENTS.TableSource(rows, keys, colors),
                          ELEMENTS.TableLook(list(CAT_WATCHLIST_LEGEND), list(CAT_WATCHLIST_WIDTHS)),
                          pos, UIgraph.Point(main_win_size.x - 2, max(main_win_size.y - pos.y - 2, 5)), keyboardState,
                          scopeAction_open_cat_detail, prepped_scope=tab_scope)
    entry = data.get('entry_to_delete')
    if entry is not None:
        lines = ["Delete this CAT from the watchlist?", f"{entry[1] or '(no name)'}  {entry[0]}",
                 "Only its line of the watchlist."]
        if ELEMENTS.create_confirm_banner(win, screenState, tab_scope, 'delete_cat_banner', lines, 'delete entry'):
            remove_watchlist_entry(path, *entry)
            data['entry_to_delete'] = None
            screenState.footer_message = 'entry deleted...'


def scopeAction_open_cat_price(scope: Scope, screenState: ScreenState, asset_id: str = None):
    """enter on a CAT (known or unknown): its price screen (not on the row of an empty table)"""
    if asset_id is None or asset_id == '-':
        return scope
    cat = scope.parent_scope.data.get('cat_of', {}).get(asset_id) or {}
    return open_child_screen(scope, screenState, f"cat_price_{asset_id}", screen_cat_price,
                             asset=asset_id, ticker=cat.get('ticker'), name=cat.get('name'))


# the tabs of the CAT price screen: (title, venue of the trades shown; None: all)
CAT_PRICE_VENUES = [(' ALL ', None), (' OFFERS ', 'offer'), (' TIBETSWAP ', 'tibet'), (' FORGE ', 'forge')]
CAT_PRICE_RELOAD = 60  # s between two reads of the trades (the live scanner adds the new ones)
CAT_PRICE_INFO_MIN = 14  # the columns the tabs leave to the value of the selection
CAT_TRADES_LEGEND = ['time', 'venue', 'side', 'amount', 'XCH', 'price XCH', 'height']
CAT_TRADES_WIDTHS = [19, 6, 5, 12, 11, 11, None]
CAT_TRADES_MIN_ROWS = 5
CAT_PRICE_POOLS_FROM_ROWS = 26  # the pools line from this terminal height  # the table's header takes 3 rows (create_tab)
VENUE_NAMES = {'offer': 'offer', 'tibet': 'tibet', 'forge': 'forge'}


def ago_text(timestamp) -> str:
    seconds = max(time.time() - timestamp, 0)
    for unit, size in (('d', 86400), ('h', 3600), ('min', 60)):
        if seconds >= size:
            return f"{int(seconds // size)}{unit} ago"
    return "now"


def amount_text(value: float) -> str:
    if value >= 1000:
        return f"{value:,.0f}"
    return f"{value:,.3f}".rstrip('0').rstrip('.') if value >= 1 else CANDLE.format_price(value, 3)


def cat_price_status(trades: list, now: float, quote_ticker: str = 'XCH', min_quote: float = PRICE.MIN_PRICE_XCH) -> list:
    """the parts of the status: the last price (worth min_quote or more), the quote traded in the
    last 24 h, the trades"""
    last = (next((t for t in reversed(trades) if t.quote_amount >= min_quote and not t.off_scale), None)
            or next((t for t in reversed(trades) if t.quote_amount >= min_quote), None))
    day = [t for t in trades if t.timestamp >= now - PRICE.DAY_SECONDS]
    out = [f"{len(trades):,} trades"]
    if last:
        out = [f"last {CANDLE.format_price(last.price)} {quote_ticker} ({last.venue}, {ago_text(last.timestamp)})",
               f"24h {volume_text(sum(t.quote_amount for t in day))} {quote_ticker}, {len(day):,} trades"] + out
    return out


def screen_cat_price(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """The price of a CAT in XCH (PRICE: the trades read from the chain): the last price and the
    pools on top, the venues as tabs, the candle graph, the trades of the selected candle"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()
    data = main_scope.data
    asset = data['asset']
    ticker = data.get('ticker') or asset[:8]
    quote = data.get('quote') or PRICE.XCH  # the pair: the CAT in XCH, or in another CAT (the pairs of the CAT view)
    quote_ticker = data.get('quote_ticker') or ('XCH' if quote == PRICE.XCH else quote[:8])
    min_quote = PRICE.MIN_PRICE_XCH if quote == PRICE.XCH else 0.0

    title = f"{ticker} price" if quote == PRICE.XCH else f"{ticker} / {quote_ticker} price"
    win, main_win_size, pos = screen_win(stdscr, screenState, title)
    P_text = screenState.colorPairs["body"]

    # the trades and the pools: from the price DB, in a thread, again every CAT_PRICE_RELOAD seconds
    def load():
        trades = PRICE.load_trades(asset, quote)
        CANDLE.mark_off_scale(trades, min_quote)  # on all the venues: the most trades around
        pools = PRICE.pool_prices(asset, quote)
        by_venue = {venue: [t for t in trades if venue is None or t.venue == venue] for _, venue in CAT_PRICE_VENUES}
        return dict(trades=trades, by_venue=by_venue, pools=pools)

    reload_in_thread(screenState, data, 'CAT price', load, CAT_PRICE_RELOAD, ('loading', 'loaded_at', 'error'),
                     error="trades not read: {e}")

    if 'by_venue' not in data:
        put_text(win, pos, data.get('error') or "reading the trades...", P_text, True)
        return
    with screenState.lock:
        by_venue, pools = data['by_venue'], data['pools']

    # status on the title row (rule 1), the pools under it
    title_end = 1 + len(title) + 4 + 2
    second = int(time.time())
    kept = data.get('status')  # (trades, second, parts): it goes through all the trades, once a second
    if kept is None or kept[0] is not by_venue[None] or kept[1] != second:
        kept = data['status'] = (by_venue[None], second,
                                 cat_price_status(by_venue[None], second, quote_ticker, min_quote))
    put_text(win, UIgraph.Point(title_end, 2),
             fit_parts(kept[2], main_win_size.x - 2 - title_end), P_text, True)
    # the pools: dropped in a small terminal (rule 7), the graph and the trades need the rows
    if main_win_size.y >= CAT_PRICE_POOLS_FROM_ROWS:
        texts = [f"{p['venue']} {CANDLE.format_price(p['price'])} ({volume_text(p.get('quote_reserve', p['xch']))} {quote_ticker}"
                 + ("" if p['exact'] else ", approx") + ")" for p in pools]
        put_text(win, pos, fit_parts(["pools: " + (texts[0] if texts else "none")] + texts[1:], main_win_size.x - 3)
                 .replace(' | ', ' · '), P_text)
        pos += UIgraph.Point(0, 2)
    else:
        pos += UIgraph.Point(0, 1)

    # the venue tabs right on the graph (rule 2); the graph's top bar on their row, at the right
    tab = main_scope.cursor_x % len(CAT_PRICE_VENUES)
    venue = CAT_PRICE_VENUES[tab][1]
    trades = by_venue[venue]
    pos_tabs = pos
    pos += UIgraph.Point(0, 3)
    left = main_win_size.y - pos.y - 2  # rule 7: the footer line stays free
    table_rows = max(CAT_TRADES_MIN_ROWS, int(left * 0.35))
    graph_rows = max(left - 1 - table_rows, 6)
    size = UIgraph.Point(main_win_size.x - 2, graph_rows)
    room = size.x - CANDLE.time_frames_width() - CANDLE.INFO_GAP - CAT_PRICE_INFO_MIN
    titles = [t for t, _ in CAT_PRICE_VENUES]
    tabs_end = ELEMENTS.create_tab_titles(win, screenState, main_scope, pos_tabs, titles, tab, max(room, 20))
    graph = CANDLE.create_candle_graph(win, screenState, keyboardState, main_scope, "candles", pos, size,
                                       trades, quote=quote_ticker, base=ticker, top_left=tabs_end + 2,
                                       min_quote=min_quote)

    # the trades of the selected candle, newest first
    pos += UIgraph.Point(0, graph_rows + 1)
    table_h = main_win_size.y - pos.y - 2
    candles = graph.data.get('candles') or []
    sel = graph.data.get('sel')
    candle = candles[sel] if candles and sel is not None and 0 <= sel < len(candles) else None
    if table_h < CAT_TRADES_MIN_ROWS:
        return
    if candle is None:
        put_text(win, pos, "no trades in the selected candle" if candles else "", P_text)
        return
    tf = CANDLE.TIME_FRAMES[graph.data['tf_idx']][1]
    kept = data.get('candle_rows')  # (trades, candle start, time frame, rows, keys, colors): made once
    if kept is None or kept[0] is not trades or kept[1:3] != (candle.start, tf):
        shown = [t for t in trades if candle.start <= t.timestamp < candle.start + tf][::-1]
        rows = [[UTILS.timestamp_to_date(t.timestamp), VENUE_NAMES.get(t.venue, t.venue or '-'), t.side or '-',
                 amount_text(t.base_amount), amount_text(t.quote_amount), CANDLE.format_price(t.price),
                 f"{t.height:,}" if t.height else '-'] for t in shown]
        keys = [str(k) for k in range(len(rows))]
        colors = fresh_table_colors(rows)
        for k, t in enumerate(shown):
            if min_quote and t.quote_amount < min_quote:  # dust: no part in the prices
                colors[k] = [screenState.colors["gray"]] * len(CAT_TRADES_LEGEND)
            elif t.off_scale:  # in the candle's prices only while it is selected (CANDLE.mark_off_scale)
                colors[k] = [screenState.colors["orange_ee"]] * len(CAT_TRADES_LEGEND)  # the second warning, as the graph
        kept = data['candle_rows'] = (trades, candle.start, tf, rows, keys, colors)
    rows, keys, colors = kept[3:]
    tab_name = 'cat_trades'
    full_name = f"{main_scope.id}_{tab_name}"
    if full_name in screenState.scopes:
        tab_scope = screenState.scopes[full_name]
        rows_key = (tab, candle.start, tf, len(rows))
        if tab_scope.data.get('rows_key') != rows_key:
            tab_scope.data['rows_key'] = rows_key
            tab_scope.data['column_sizes'] = tab_scope.data['cached_data_table'] = None
            tab_scope.cursor = 0
    legend = list(CAT_TRADES_LEGEND)
    legend[3] = ticker[:CAT_TRADES_WIDTHS[3]]
    legend[4] = quote_ticker[:CAT_TRADES_WIDTHS[4]]
    legend[5] = f"price {quote_ticker}"[:CAT_TRADES_WIDTHS[5]]
    ELEMENTS.create_table(win, screenState, main_scope, tab_name, ELEMENTS.TableSource(rows, keys, colors, fixed=True),
                          ELEMENTS.TableLook(legend, list(CAT_TRADES_WIDTHS)), pos,
                          UIgraph.Point(main_win_size.x - 2, table_h), keyboardState, scopeAction_nothing)


CAT_DETAIL_TABS = ['DETAIL', 'PAIRS']
CAT_PAIRS_LEGEND = ['pair', 'counterparty', 'last price', '24h volume', '30d volume', '1y volume', 'trades',
                    'last trade', 'venues', 'counterparty id']
CAT_PAIRS_WIDTHS = [14, 14, 14, 12, 12, 12, 8, 10, 14, 15]  # at 80 columns
CAT_PAIRS_WIDTHS_WIDE = [22, 24, 18, 16, 16, 16, 10, 12, 20, 64]  # from KNOWN_CATS_WIDE_FROM columns


def cat_sources_text(cat: dict) -> str:
    """How the name sources know a CAT: '2 sources', 'only dexie', 'differs: A / B', ', shared ticker'"""
    src = cat.get('sources') or {}
    if not src:
        return 'not in the name sources'
    if cat.get('checked'):
        text = '2 sources'
    elif len(src) == 1:
        text = f"only {next(iter(src))}"
    else:
        text = 'differs: ' + ' / '.join(t or '-' for t, _ in src.values())
    return text + (', shared ticker' if cat.get('shared_ticker') else '')


def cat_detail_rows(asset: str, cat: dict, tail_rows: list, pairs: list, pools: list, loading: bool = False,
                    supply: dict = None) -> list:
    """The rows [property, value] of the DETAIL tab of a CAT: what the name sources say, its TAIL (the
    TAIL scan), its supply, and its trading (the pairs and the pools in XCH)"""
    cat = cat or {}
    rows = [['ticker', cat.get('ticker') or '-'], ['name', cat.get('name') or '-'], ['asset id', asset],
            ['denom', str(cat['denom']) if cat.get('denom') else '-'], ['sources', cat_sources_text(cat)]]
    for source, (ticker, name) in (cat.get('sources') or {}).items():
        rows.append([f"  {source}", ' - '.join(x for x in (ticker, name) if x) or '-'])
    if tail_rows or supply:
        rows.append([TYPES.TableSection('TAIL'), ''])
        rows += [[k, str(v)] for k, v in tail_rows]
        if supply:
            rows.append(['total supply', exact_supply_text(supply['supply'])])
            if supply.get('melted'):
                rows.append(['minted', exact_supply_text(supply['minted'])])
                rows.append(['melted', exact_supply_text(supply['melted'])])
            by_v = supply.get('by_version') or {}
            if 1 in by_v and supply.get('cat_version') == 2:
                rows.append(['CAT1 supply', exact_supply_text(by_v[1]['supply'])])
    rows.append([TYPES.TableSection('trading'), ''])
    if loading and not pairs:
        rows.append(['pairs found', 'loading...'])
        return rows
    rows += [['pairs found', f"{len(pairs):,}"], ['trades', f"{sum(p['trades'] for p in pairs):,}"]]
    xch = next((p for p in pairs if p['quote'] == PRICE.XCH), None)
    if xch:
        rows += [['last price XCH', price_text(xch['price'])], ['24h volume XCH', volume_text(xch['volume_24h'])]]
        mcap = cat_market_cap(supply['supply'] if supply else None, xch['price'], xch.get('volume_30d'))
        if mcap is not None:
            rows.append(['market cap XCH', f"{mcap:,.2f}" if mcap >= 1 else CANDLE.format_price(mcap, 2)])
        elif supply and xch['price'] is not None:
            rows.append(['market cap XCH', '- (no trade in XCH in the last 30 days)'])
    if pools:
        rows.append(['pools (XCH)', ', '.join(f"{p['venue']} {CANDLE.format_price(p['price'])}" for p in pools)])
    return rows


def cat_detail_pair_rows(asset: str, base_ticker: str, pairs: list, cats: dict) -> tuple:
    """(rows, keys) of the PAIRS tab: a row for each asset the CAT traded against, the key is that asset"""
    rows, keys = [], []
    for p in pairs:
        quote = p['quote']
        quote_ticker = trading_ticker(quote, cats)
        rows.append([f"{base_ticker} / {quote_ticker}",
                     'XCH' if quote == PRICE.XCH else ((cats.get(quote) or {}).get('name') or '-'),
                     f"{price_text(p['price'])} {quote_ticker}" if p['price'] else '-',
                     f"{volume_text(p['volume_24h'])} {quote_ticker}" if p['volume_24h'] else '-',
                     f"{volume_text(p['volume_30d'])} {quote_ticker}" if p.get('volume_30d') else '-',
                     f"{volume_text(p['volume_1y'])} {quote_ticker}" if p.get('volume_1y') else '-',
                     f"{p['trades']:,}", ago_text(p['last_timestamp']) if p['last_timestamp'] else '-',
                     ', '.join(p['venues']) or '-', '-' if quote == PRICE.XCH else quote])
        keys.append(quote)
    return rows, keys


def scopeAction_open_cat_detail(scope: Scope, screenState: ScreenState, asset_id: str = None):
    """enter on a CAT (known or unknown): its detail screen (not on the row of an empty table)"""
    if asset_id is None or asset_id == '-':
        return scope
    cat = scope.parent_scope.data.get('cat_of', {}).get(asset_id) or {}
    return open_child_screen(scope, screenState, f"cat_detail_{asset_id}", screen_cat_detail,
                             asset=asset_id, ticker=cat.get('ticker'), name=cat.get('name'))


def scopeAction_open_cat_pair_price(scope: Scope, screenState: ScreenState, quote: str = None):
    """enter on a pair of the PAIRS tab: the price screen of the CAT against that asset"""
    if quote is None or quote == '-':
        return scope
    data = scope.parent_scope.data
    asset = data['asset']
    return open_child_screen(scope, screenState, f"cat_price_{asset}_{quote}", screen_cat_price,
                             asset=asset, ticker=data.get('ticker') or asset[:8], name=data.get('name'),
                             quote=quote, quote_ticker=trading_ticker(quote, data.get('cats') or {}))


def screen_cat_detail(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """One CAT, a tab each: DETAIL (what the name sources say, its TAIL, its trading) and PAIRS (every
    asset it traded against: enter opens the price screen of the pair)"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    data = main_scope.data
    asset = data['asset']
    tab = tab_from_arrows(main_scope, data, len(CAT_DETAIL_TABS))  # before update_2d, which clamps cursor_x
    main_scope.update_2d()
    data['cursor_x'] = main_scope.cursor_x

    title = 'CAT details'
    win, main_win_size, pos = screen_win(stdscr, screenState, title)
    if screenState.activeScope is main_scope:
        screenState.footer_text += "| switch tab=←→ "

    # the names, the TAIL, the pairs and the pools: in a thread, again every CAT_PRICE_RELOAD seconds
    def load():
        return dict(cats=CATNAME.load_cat_names(), tail_rows=SCAN.cat_tail_data(asset),
                    supply=SCAN.cat_tail_supply(asset), pairs=PRICE.cat_pairs(asset),
                    pools=PRICE.pool_prices(asset))

    reload_in_thread(screenState, data, 'CAT detail', load, CAT_PRICE_RELOAD, ('loading', 'loaded_at', 'error'),
                     error="CAT detail not read: {e}")
    cats = data.get('cats') or {}
    cat = cats.get(asset) or {}
    data['ticker'] = data.get('ticker') or cat.get('ticker')
    data['name'] = data.get('name') or cat.get('name')
    ticker = data.get('ticker') or asset[:8]
    pairs, loaded = data.get('pairs') or [], 'pairs' in data

    # the CAT and the counts in tags beside the title (rule 1)
    tags = [(ticker, 'type')]
    if data.get('name') and data['name'].casefold() != ticker.casefold():
        tags.append((data['name'], 'value'))
    if loaded:
        tags.append((f"{len(pairs):,} pair{'s' if len(pairs) != 1 else ''}", 'value'))
    x = 1 + len(title) + 4
    for text, kind in tags:
        if x + len(text) + 2 > main_win_size.x - 2:
            break
        x = ELEMENTS.create_tag(win, screenState, x, 1, text, kind)

    tabs_pos = pos + UIgraph.Point(0, 1)
    table_pos = tabs_pos + UIgraph.Point(0, 2)
    size = UIgraph.Point(main_win_size.x - 2, max(main_win_size.y - table_pos.y - 2, 5))
    if tab == 0:
        rows = cat_detail_rows(asset, cat, data.get('tail_rows') or [], pairs, data.get('pools') or [], not loaded,
                               supply=data.get('supply'))
        if data.get('error'):
            rows.append(['error', data['error']])
        ELEMENTS.create_table(win, screenState, main_scope, 'cat_detail',
                              ELEMENTS.TableSource(rows, [str(k) for k in range(len(rows))], None),
                              ELEMENTS.TableLook(['property', 'value'], [20, None]), table_pos, size,
                              keyboardState, scopeAction_nothing)
    else:
        rows, keys = cat_detail_pair_rows(asset, ticker, pairs, cats)
        sort_keys = cat_detail_pair_sort_keys(ticker, pairs, cats) if rows else None
        if not rows:  # an empty table says why in its first row (rule 20)
            empty = data.get('error') or ("loading..." if not loaded else "no trade of this CAT in the price scan")
            rows, keys = [[empty] + [''] * (len(CAT_PAIRS_LEGEND) - 1)], ['-']
        full_name = f"{main_scope.id}_cat_pairs"
        if full_name in screenState.scopes:
            tab_scope = screenState.scopes[full_name]
            if tab_scope.data.get('rows_key') != len(rows):
                tab_scope.data['rows_key'] = len(rows)
                tab_scope.data['column_sizes'] = tab_scope.data['cached_data_table'] = None
            if screenState.activeScope is tab_scope and keys != ['-']:
                screenState.footer_text += "| price graph=enter "
        ELEMENTS.create_table(win, screenState, main_scope, 'cat_pairs',
                              ELEMENTS.TableSource(rows, keys, None, sort_keys=sort_keys),
                              ELEMENTS.TableLook(list(CAT_PAIRS_LEGEND),
                                                 widths_between(CAT_PAIRS_WIDTHS, CAT_PAIRS_WIDTHS_WIDE,
                                                                KNOWN_CATS_WIDE_FROM, main_win_size.x)),
                              table_pos, size, keyboardState, scopeAction_open_cat_pair_price)
    # the titles after the table: the ▀ under the selected one is its top border (rule 2)
    ELEMENTS.create_tab_titles(win, screenState, main_scope, tabs_pos, [f" {t} " for t in CAT_DETAIL_TABS], tab,
                               main_win_size.x - 4)
    screenState.help_notes.append(CAT_TRADES_HELP)


def screen_trading_pair(stdscr, keyboardState, screenState: ScreenState, fullNodeState: FullNodeState,
                        figlet=False):
    """The candle graph for the selected CAT/XCH or CAT/CAT pair"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()
    data = main_scope.data
    base, quote = data['base'], data['quote']
    base_label, quote_label = data['base_label'], data['quote_label']
    min_quote = PRICE.MIN_PRICE_XCH if quote == PRICE.XCH else 0.0

    def load():
        trades = PRICE.load_trades(base, quote)
        CANDLE.mark_off_scale(trades, min_quote)
        return {'trades': trades}

    reload_in_thread(screenState, data, 'trading pair', load, CAT_PRICE_RELOAD,
                     ('trades_loading', 'trades_time', 'trades_error'))

    with screenState.lock:
        trades = list(data.get('trades', []))
        loading = data.get('trades_loading', False)
        error = data.get('trades_error')

    win, main_win_size, pos = screen_win(stdscr, screenState, 'trading')
    P_text = screenState.colorPairs["body"]
    pair_name = f"{base_label} / {quote_label}"
    last = next((trade for trade in reversed(trades) if trade.quote_amount >= min_quote), None)
    status = pair_name
    if trades:
        status += f" | {len(trades):,} trades"
    if last:
        status += f" | last {CANDLE.format_price(last.price)} {quote_label} per {base_label}"
    elif loading:
        status += " | reading trades..."
    elif error:
        status += f" | {error}"

    title_end = 1 + len('trading') + 4 + 2
    if title_end + len(status) <= main_win_size.x - 2:
        put_text(win, UIgraph.Point(title_end, 2), status, P_text, True)
    else:
        put_text(win, pos, fit_text(status, main_win_size.x - 3),
                 screenState.colorPairs["error"] if error and not trades else P_text, True)
        pos += UIgraph.Point(0, 1)
    pos += UIgraph.Point(0, 1)

    graph_pos = pos + UIgraph.Point(0, 3)
    graph_size = UIgraph.Point(main_win_size.x - 2, max(main_win_size.y - graph_pos.y - 2, 5))
    CANDLE.create_candle_graph(win, screenState, keyboardState, main_scope, "trading_candles",
                               graph_pos, graph_size, trades, quote=quote_label, base=base_label,
                               min_quote=min_quote)


# --- the services screen (EXPLORING: services, internal/services.md) ---------------------------------
# Submenu grouping every job that runs beside the screens: overview, network services (Splash,
# node scout), chain scanners (puzzles, TAILs, prices), catalog & index, and the 2-page setup wizard.

def services_menu_items() -> list:
    """The items of the services submenu."""
    return [
        ('overview', screen_services_overview),
        ('network services', screen_services_network),
        ('chain scanners', screen_services_scanners),
        ('catalog & index', screen_services_index),
        ('setup wizard', screen_services_setup),
    ]


def screen_services(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """The services submenu: overview, network services, chain scanners, catalog & index, setup wizard."""
    submenu(stdscr, keyboardState, screenState, fullNodeState, services_menu_items())


def _tabbed_services_screen(stdscr, keyboardState, screenState, title: str, tabs: list):
    """Shared tabbed screen for services groups: ←→ switch tabs (or buttons on a row), ↑↓ navigate."""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    data = main_scope.data
    if 'initial_tab' in data:
        data['tab'] = data.pop('initial_tab')
    tab = tab_from_arrows(main_scope, data, len(tabs))
    main_scope.update_2d()  # the buttons of a row side by side (rule 4)
    data['cursor_x'] = main_scope.cursor_x

    win, main_win_size, pos = screen_win(stdscr, screenState, title)
    tab_title, section = tabs[tab]
    pos_tabs = pos + UIgraph.Point(0, 1)  # an empty line under the title (rule 7)
    banner = section(win, screenState, keyboardState, main_scope, data.setdefault(tab_title, {}),
                     pos_tabs + UIgraph.Point(0, 2), main_win_size)
    # the titles after the content (rule 2)
    ELEMENTS.create_tab_titles(win, screenState, main_scope, pos_tabs, [t for t, _ in tabs], tab,
                               main_win_size.x - 2)
    if banner is not None:  # over the titles too
        banner()


def screen_services_network(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """Network services: Splash and node scout."""
    _tabbed_services_screen(stdscr, keyboardState, screenState, 'network services',
                            [('SPLASH', splash_section), ('NODE SCOUT', scout_section)])


def screen_services_scanners(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """Historical & live chain scanners: puzzles, TAILs, prices."""
    _tabbed_services_screen(stdscr, keyboardState, screenState, 'chain scanners',
                            [('PUZZLES', puzzle_scanner_section), ('TAILS', tail_scanner_section),
                             ('PRICES', price_scanner_section)])


def screen_services_index(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """Catalog, puzzle index/cache, and CAT names."""
    _tabbed_services_screen(stdscr, keyboardState, screenState, 'catalog & index',
                            [('CATALOG', catalog_section), ('PUZZLE INDEX', puzzle_index_section),
                             ('CATS', cat_names_section)])


def _service_buttons(win, screenState: ScreenState, main_scope: Scope, pos: UIgraph.Point,
                     main_win_size: UIgraph.Point, buttons: list, gap: int = 3) -> UIgraph.Point:
    """Draw a fixed row of action buttons that stay visible and gray out when inactive.
    Each entry is (label, enabled, on_press) or (label, enabled, on_press, open_exec)."""
    widths = [len(entry[0]) + 8 for entry in buttons]
    places = flow_places(widths, pos, main_win_size.x - 2, gap=gap)
    for entry, place in zip(buttons, places):
        if place.y + 2 >= main_win_size.y - 1:
            continue
        label, enabled, on_press = entry[0], entry[1], entry[2]
        exec_fn = entry[3] if len(entry) > 3 else ScopeActions.press_enter
        btn = ELEMENTS.create_button(win, screenState, main_scope, label, place,
                                     custom_scope_function=exec_fn, button_type='execution',
                                     disabled=not enabled,
                                     **_button_colors(screenState, _button_tone(label)))
        if enabled and on_press is not None and btn.data.pop('pressed_enter', False):
            on_press()
    return UIgraph.Point(pos.x, places[-1].y + 4)


def _service_note(win, screenState: ScreenState, pos: UIgraph.Point,
                  main_win_size: UIgraph.Point, text: str) -> UIgraph.Point:
    """White note/warning right under a services button row (not in a table)."""
    P_white = UIgraph.addCustomColorTuple((screenState.colors["white"], screenState.colors["background"]),
                                          screenState.cursesColors)
    lines = textwrap.wrap(text, max(20, main_win_size.x - pos.x - 3))
    drawn = 0
    for i, line in enumerate(lines):
        if pos.y + i >= main_win_size.y - 2:
            break
        put_text(win, pos + UIgraph.Point(0, i), line, P_white)
        drawn += 1
    return pos + UIgraph.Point(0, drawn + 1) if drawn else pos


def tab_from_arrows(main_scope: Scope, data: dict, n_tabs: int) -> int:
    """The tab of a screen with tabs and a 2d selection (update_2d, ui-rules 2 and 4), call it
    before update_2d: ←→ on the main scope switch the tab when the selected row has one element;
    on a row of buttons they move between them. The tab is kept in data['tab']"""
    rows = {}
    for sub_scope in main_scope.sub_scopes.values():
        if sub_scope.visible:
            rows.setdefault(sub_scope.base_point.y, []).append(sub_scope)
    row = [rows[y] for y in sorted(rows)][main_scope.cursor % len(rows)] if rows else []
    moved = main_scope.cursor_x - data.get('cursor_x', main_scope.cursor_x)
    if moved and len(row) <= 1:
        data['tab'] = data.get('tab', 0) + moved
        main_scope.cursor_x = 0
    return data.get('tab', 0) % n_tabs


# the meaning of the PRICES tab, in the keys banner (?)
PRICE_TAB_MEANING = [
    "the CAT trades read from the chain: the offers and the swaps of the known liquidity pools "
    "(TibetSwap, Forge); the CAT prices are made from them",
    "the singletons table: the singletons spent with an offer that are no known pool; a new liquidity pool "
    "shows up there, its trades missing until it is added to the known pools by hand; most rows are "
    "not pools (a bridge, a vault, a router)",
]


def price_scanner_section(win, screenState: ScreenState, keyboardState, main_scope: Scope, data: dict,
                          pos: UIgraph.Point, main_win_size: UIgraph.Point):
    """The PRICES tab of the services screen: the scans of the CAT trades (PRICE): how much of the
    chain is read, the full scan (start, stop, resume), the live scanner (a table of properties),
    the singletons spent with an offer that are no known pool"""
    screenState.help_notes.extend(PRICE_TAB_MEANING)

    # coverage, counts, full scan state: DB queries, in a thread every few seconds
    def load_coverage():
        tip = SCAN.chain_tip()
        conn = PRICE.connect()
        try:
            cov = PRICE.coverage(conn, tip)
            cov['counts'] = PRICE.db_counts(conn)
            cov['singletons'] = PRICE.singleton_counts(conn)
        finally:
            conn.close()
        cov['full'] = PRICE.FULL_SCAN.state()
        return {'coverage': cov}

    reload_in_thread(screenState, data, 'price coverage', load_coverage, 5, COVERAGE_KEYS,
                     error="coverage not read: {e}")

    cov = data.get('coverage')
    rows = [['error', data['coverage_error']]] if data.get('coverage_error') else []
    if cov is None:
        tab_properties(win, screenState, keyboardState, main_scope, 'price_scan_state',
                       rows + [['coverage', 'loading...']], pos, main_win_size)
        return
    counts, full, gaps = cov['counts'], cov['full'], cov['gaps']
    heights = max(cov['heights'], 1)
    live = cov['live'] or {}
    rows += [['coverage', f"{cov['covered']:,} of {heights:,} heights ({cov['covered'] / heights:.2%}), from {cov['first']:,}"],
             ['trades', f"{counts['trades']:,}"], ['pools', f"{counts['pools']:,}"],
             ['last trade', UTILS.timestamp_to_date(counts['last_trade']) if counts['last_trade'] else '-'],
             ['not scanned', gaps_text(gaps)]]
    if cov['errors']:
        rows.append(['blocks not read', f"{cov['errors']:,}"])
    rows += [['full scan', full_scan_text(full, cov['first'], not gaps or gaps[0][0] >= (full['end'] or 0))],
             ['live scan', PRICE.LIVE_SCANNER.status + (f" | from height {live['start']:,}" if live.get('start') is not None else '')],
             ['singletons, no pool', f"{len(cov['singletons']):,}"]]
    rows += scan_job_rows(data, data.get('scan_job_message') or PRICE.FULL_SCAN.message)
    pos = tab_properties(win, screenState, keyboardState, main_scope, 'price_scan_state', rows, pos, main_win_size)

    busy = bool(data.get('scan_job'))

    def open_price_banner():
        banner_scope = ELEMENTS.confirm_banner_scope(screenState, main_scope, 'price_scan_banner')
        banner_scope.cursor_x = 1  # cancel is selected when the banner opens
        screenState.activeScope = banner_scope

    pos = _service_buttons(win, screenState, main_scope, pos, main_win_size, [
        ('resume', not busy and not full['running'] and bool(gaps),
         lambda: start_scan_job(screenState, data, 'starting the price scan', PRICE.FULL_SCAN.start,
                                False, CONF.PUZZLE_SCAN_WORKERS)),
        ('stop', not busy and full['running'],
         lambda: start_scan_job(screenState, data, 'stopping the price scan', PRICE.FULL_SCAN.stop)),
        ('rescan all', not busy and not full['running'], open_price_banner),
    ])
    pos = _service_note(win, screenState, pos, main_win_size,
                        "full scan: ~1-2 hours (~400-600 MB, high CPU) | live scan: ~10-30 MB/mo")

    # the singletons spent with an offer that are no known pool: a pool of a new version would
    # be one of them (its trades would be missing); their count is in the table above
    singletons = cov['singletons']
    table_h = main_win_size.y - pos.y - 2
    if singletons and table_h >= 5:
        rows = [[(SCAN.catalog_label(fp)[0] or 'unknown'), f"{n:,}", f"{h:,}", fp] for fp, n, h in singletons]
        ELEMENTS.create_table(win, screenState, main_scope, 'price_singletons',
                              ELEMENTS.TableSource(rows, [fp for fp, _, _ in singletons], fresh_table_colors(rows)),
                              ELEMENTS.TableLook(['singletons with an offer, no pool', 'offers', 'last height', 'fingerprint'],
                                                 widths=[34, 8, 11, None]),
                              pos, UIgraph.Point(main_win_size.x - 2, table_h), keyboardState, None)

    counts_text = f"{counts['trades']:,} trades, {counts['actions']:,} actions and the pool states"
    lines = ["Read all the CAT trades again?",
             f"The {counts_text} of the price DB are deleted and read again from height {cov['first']:,} to "
             f"{cov['tip']:,}, with {CONF.PUZZLE_SCAN_WORKERS} worker processes: it takes one or two hours.",
             "Use it after a change of how the blocks are read; resume reads only the heights not read yet."]
    if ELEMENTS.create_confirm_banner(win, screenState, main_scope, 'price_scan_banner', lines, 'scan everything'):
        start_scan_job(screenState, data, 'starting the price scan', PRICE.FULL_SCAN.start,
                       True, CONF.PUZZLE_SCAN_WORKERS)


# EXPLORING: TAILs (internal/tails.md)
# the meaning of the TAILS tab, in the keys banner (?)
TAIL_TAB_MEANING = [
    "every TAIL that ran on chain: the program a CAT runs to mint or melt, its hash is the asset id; "
    "a TAIL is found at the first spend of its CAT (the eve spend): a CAT whose first coin was never "
    "spent is not found",
    "the TAIL kinds table: the TAILs by kind (their mod in the catalog) and issuance, who can mint and "
    "melt; an unknown kind is a TAIL mod that is not in the catalog yet",
]
TAIL_KINDS_LEGEND = ['TAIL kind', 'issuance', 'CAT2', 'CAT1', 'revocable', 'TAIL runs', 'mints', 'melts',
                     'first run', 'last run']
TAIL_KINDS_WIDTHS = [26, 20, None, None, None, None, None, None, None, None]  # the numbers: as wide as they are


def tail_scanner_section(win, screenState: ScreenState, keyboardState, main_scope: Scope, data: dict,
                         pos: UIgraph.Point, main_win_size: UIgraph.Point):
    """The TAILS tab of the services screen: the scan of the TAILs (SCAN.TailFullScanJob,
    SCAN.TAIL_LIVE_SCANNER): how much of the chain is read, the full scan (start, stop, resume),
    the live scanner (a table of properties), the TAILs by kind"""
    screenState.help_notes.extend(TAIL_TAB_MEANING)
    screenState.help_notes.append(TAIL_RUNS_HELP)

    # coverage, counts, kinds, full scan state: DB queries, in a thread every few seconds
    def load_coverage():
        tip = SCAN.chain_tip()
        conn = SCAN.tail_connect()
        try:
            cov = SCAN.tail_coverage(conn, tip)
            cov['counts'] = SCAN.tail_counts(conn)
            cov['kinds'] = SCAN.tail_kinds(conn)
        finally:
            conn.close()
        cov['full'] = SCAN.TAIL_FULL_SCAN.state()
        return {'coverage': cov}

    reload_in_thread(screenState, data, 'TAIL coverage', load_coverage, 5, COVERAGE_KEYS,
                     error="coverage not read: {e}")

    cov = data.get('coverage')
    rows = [['error', data['coverage_error']]] if data.get('coverage_error') else []
    if cov is None:
        tab_properties(win, screenState, keyboardState, main_scope, 'tail_scan_state',
                       rows + [['coverage', 'loading...']], pos, main_win_size)
        return
    counts, full, gaps = cov['counts'], cov['full'], cov['gaps']
    heights = max(cov['heights'], 1)
    live = cov['live'] or {}
    rows += [['coverage', f"{cov['covered']:,} of {heights:,} heights ({cov['covered'] / heights:.2%}), from {cov['first']:,}"],
             ['CATs', f"{counts['cat2']:,} CAT2, {counts['cat1']:,} CAT1, {counts['revocable']:,} revocable"],
             ['TAIL runs', f"{counts['runs']:,}" + (f", the last at {counts['last']:,}" if counts['last'] else '')],
             ['not scanned', gaps_text(gaps)]]
    if cov['errors']:
        rows.append(['blocks not read', f"{cov['errors']:,}"])
    rows += [['full scan', full_scan_text(full, cov['first'], not gaps or gaps[0][0] >= (full['end'] or 0))],
             ['live scan', SCAN.TAIL_LIVE_SCANNER.status + (f" | from height {live['start']:,}" if live.get('start') is not None else '')],
             ['TAIL kinds', f"{len(cov['kinds']):,}"]]
    rows += scan_job_rows(data, data.get('scan_job_message') or SCAN.TAIL_FULL_SCAN.message)
    pos = tab_properties(win, screenState, keyboardState, main_scope, 'tail_scan_state', rows, pos, main_win_size)

    busy = bool(data.get('scan_job'))

    def open_tail_banner():
        banner_scope = ELEMENTS.confirm_banner_scope(screenState, main_scope, 'tail_scan_banner')
        banner_scope.cursor_x = 1  # cancel is selected when the banner opens
        screenState.activeScope = banner_scope

    pos = _service_buttons(win, screenState, main_scope, pos, main_win_size, [
        ('resume', not busy and not full['running'] and bool(gaps),
         lambda: start_scan_job(screenState, data, 'starting the TAIL scan', SCAN.TAIL_FULL_SCAN.start,
                                False, CONF.PUZZLE_SCAN_WORKERS)),
        ('stop', not busy and full['running'],
         lambda: start_scan_job(screenState, data, 'stopping the TAIL scan', SCAN.TAIL_FULL_SCAN.stop)),
        ('rescan all', not busy and not full['running'], open_tail_banner),
    ])
    pos = _service_note(win, screenState, pos, main_win_size,
                        "full scan: ~30-60 min (~15-30 MB) | live scan: <2 MB/mo")

    # the TAILs by kind, the most CATs first; their count is in the table above
    kinds = cov['kinds']
    table_h = main_win_size.y - pos.y - 2
    if kinds and table_h >= 5:
        rows = [[k['label'], PUZ.value_label('issuance', k['issuance']), f"{k['cat2']:,}", f"{k['cat1']:,}",
                 f"{k['revocable']:,}", f"{k['runs']:,}", f"{k['mints']:,}", f"{k['melts']:,}", f"{k['first']:,}",
                 f"{k['last']:,}"] for k in kinds]
        ELEMENTS.create_table(win, screenState, main_scope, 'tail_kinds',
                              ELEMENTS.TableSource(rows, [k['fingerprint'] for k in kinds], fresh_table_colors(rows)),
                              ELEMENTS.TableLook(list(TAIL_KINDS_LEGEND), widths=list(TAIL_KINDS_WIDTHS)),
                              pos, UIgraph.Point(main_win_size.x - 2, table_h), keyboardState, None)

    total = counts['cat1'] + counts['cat2']
    lines = ["Read all the TAILs again?",
             f"The {total:,} TAILs and {counts['runs']:,} TAIL runs of the TAIL DB are deleted and read again from "
             f"height {cov['first']:,} to {cov['tip']:,}, with {CONF.PUZZLE_SCAN_WORKERS} worker processes.",
             "Use it after a change of how the spends are read; resume reads only the heights not read yet."]
    if ELEMENTS.create_confirm_banner(win, screenState, main_scope, 'tail_scan_banner', lines, 'scan everything'):
        start_scan_job(screenState, data, 'starting the TAIL scan', SCAN.TAIL_FULL_SCAN.start,
                       True, CONF.PUZZLE_SCAN_WORKERS)


# the meaning of the CATS tab, in the keys banner (?)
CAT_NAMES_TAB_MEANING = [
    "the new CATs: the TAIL scan finds every CAT in the block that mints it (its eve spend runs its TAIL); "
    "their names come from the token lists (Dexie, Spacescan), asked again after an hour; "
    "check names asks them now",
]
NEW_CATS_LEGEND = ['first run', 'asset id', 'name', 'TAIL', 'issuance', 'TAIL runs', 'mints', 'melts']
NEW_CATS_WIDTHS = [None, 64, 30, 30, None, None, None, None]
CAT_NAMES_RELOAD = 10  # s between two reads of the TAIL DB and the names DB


def cat_names_section(win, screenState: ScreenState, keyboardState, main_scope: Scope, data: dict,
                      pos: UIgraph.Point, main_win_size: UIgraph.Point):
    """The CATS tab of the services screen: the CATs the TAIL scan found (SCAN.tail_cats), how
    many have a name and how many are new, the name sources (CATNAME: when each was asked, the
    last error), check names (CATNAME.UPDATER, forced), the newest CATs first"""
    screenState.help_notes.extend(CAT_NAMES_TAB_MEANING)
    screenState.help_notes.append(TAIL_RUNS_HELP)
    if not data.get('asked'):
        data['asked'] = True
        CATNAME.UPDATER.start()  # asks only the sources not asked for an hour

    # the CATs, the names, the heights of a day and a week ago: DB queries, in a thread
    generation = CATNAME.UPDATER.generation

    def load():
        tail_cats = []
        if os.path.exists(CONF.DB_TAILS):
            conn = SCAN.tail_connect()
            try:
                tail_cats = SCAN.tail_cats(conn)
            finally:
                conn.close()
        conn = CATNAME.connect()
        try:
            updated = CATNAME.last_update(conn)
        finally:
            conn.close()
        names = CATNAME.load_cat_names()
        display = CATNAME.display_names(names)
        newest = sorted(tail_cats, key=lambda c: -c['first'])
        # the lines and the counts here, not in every frame
        rows = [[f"{c['first']:,}", c['asset_id'], display.get(c['asset_id']) or '-', c['tail'],
                 PUZ.value_label('issuance', c['issuance']) or '-', f"{c['runs']:,}", f"{c['mints']:,}",
                 f"{c['melts']:,}"] for c in newest] \
            or [['no CAT yet: run the TAIL scan (the TAILS tab)'] + [''] * (len(NEW_CATS_LEGEND) - 1)]
        new_counts = []
        for label, since in (('new, last day', SCAN.height_since(SCAN.DAY)),
                             ('new, last week', SCAN.height_since(7 * SCAN.DAY))):
            if since is not None:
                new = [c for c in tail_cats if c['first'] >= since]
                new_counts.append([label, f"{len(new):,} CATs, {sum(c['asset_id'] in names for c in new):,} with a name"])
        by_source = {}
        for c in names.values():
            for source in c['sources']:
                by_source[source] = by_source.get(source, 0) + 1
        return {'state': dict(found=len(tail_cats), named=sum(c['asset_id'] in names for c in tail_cats),
                              updated=updated, rows=rows, keys=[c['asset_id'] for c in newest] or ['-'],
                              new_counts=new_counts, by_source=by_source,
                              full_running=SCAN.TAIL_FULL_SCAN.state()['running'])}

    # new CAT names: read again now
    if reload_in_thread(screenState, data, 'the CATs and their names', load, CAT_NAMES_RELOAD,
                        ('loading', 'time', 'error'), error="not read: {e}", due=data.get('generation') != generation):
        data['generation'] = generation

    state = data.get('state')
    rows = [['error', data['error']]] if data.get('error') else []
    if state is None:
        tab_properties(win, screenState, keyboardState, main_scope, 'cat_names_state',
                       rows + [['CATs', 'loading...']], pos, main_win_size)
        return
    found, named, by_source = state['found'], state['named'], state['by_source']
    rows.append(['CATs on chain', f"{found:,} found by the TAIL scan" +
                 (" (its full scan is running: not all of them yet)" if state['full_running'] else '')])
    rows.append(['names', f"{named:,} with a name, {found - named:,} without one"])
    rows += state['new_counts']
    errors = dict(CATNAME.UPDATER.errors)
    for source in CATNAME.SOURCES:
        asked = state['updated'].get(source)
        text = f"{by_source.get(source, 0):,} CATs, asked {ago_text(asked)}" if asked else 'never asked'
        if source in errors:
            text += f" | last ask failed: {errors[source]}"
        rows.append([source, text])
    rows.append(['name check', CATNAME.UPDATER.job or 'idle: the sources are asked again after an hour'])
    rows.append(['live TAIL scan', SCAN.TAIL_LIVE_SCANNER.status])
    pos = tab_properties(win, screenState, keyboardState, main_scope, 'cat_names_state', rows, pos, main_win_size)

    pos = _service_buttons(win, screenState, main_scope, pos, main_win_size, [
        ('refresh', not CATNAME.UPDATER.job, lambda: CATNAME.UPDATER.start(force=True)),
    ])
    pos = _service_note(win, screenState, pos, main_win_size,
                        "space & time: <1 MB/mo | refreshes every 1 h from Dexie and Spacescan (HTTPS).")

    # the newest CATs first
    table_h = main_win_size.y - pos.y - 2
    if table_h >= 5:
        ELEMENTS.create_table(win, screenState, main_scope, 'new_cats',
                              ELEMENTS.TableSource(state['rows'], state['keys'], fixed=True),
                              ELEMENTS.TableLook(list(NEW_CATS_LEGEND), widths=list(NEW_CATS_WIDTHS)),
                              pos, UIgraph.Point(main_win_size.x - 2, table_h), keyboardState, None)


def fit_parts(parts: list, width: int) -> str:
    """The parts joined by ' | ', as many as fit in width (the first one always, cut)"""
    out = parts[0]
    for part in parts[1:]:
        if len(out) + 3 + len(part) > width:
            break
        out += ' | ' + part
    return out[:width]


def start_scan_job(screenState: ScreenState, data: dict, job: str, fn, *args):
    """Run fn (start or stop a full scan: prices, TAILs, puzzles) in a thread; the scanner view shows
    the job while it runs, then reads the coverage again"""
    def run():
        fn(*args)  # no message when it works
    _start_data_job(screenState, data, job, run, ('scan_job', 'scan_job_message', 'coverage_time'), "SCAN JOB")


def screen_win(stdscr, screenState: ScreenState, title: str):
    """The window of a view with its title; returns (win, main_win_size, pos under the title)"""
    win = createFullSubWin(stdscr, screenState, screenState.screen_size.y, screenState.screen_size.x)
    win.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))
    main_win_size = UIgraph.Point(win.getmaxyx()[1], win.getmaxyx()[0])
    pos = UIgraph.Point(1, 1)
    ELEMENTS.create_text_double_space(win, screenState, pos, title, screenState.colorPairs["xch"],
                                      screenState.colors["background"], 3, True, inv_color=False)
    return win, main_win_size, pos + UIgraph.Point(0, 3)


def format_duration(seconds: float) -> str:
    minutes = int(seconds // 60)
    return f"{minutes // 60}h {minutes % 60:02d}m" if minutes >= 60 else f"{minutes} min"


def puzzle_scanner_section(win, screenState: ScreenState, keyboardState, main_scope: Scope, data: dict,
                           pos: UIgraph.Point, main_win_size: UIgraph.Point):
    """The PUZZLES tab of the services screen: the scans of the puzzles: how much of the chain is
    counted, the full scan (start, stop, resume), the live and mempool scanners (a table of
    properties)"""
    screenState.help_notes.append("the puzzles counted on chain: the full scan counts the heights before the live "
                                  "scanner started, the live scanner every new block")

    # coverage and full scan state: DB queries, in a thread every few seconds
    def load_coverage():
        tip = SCAN.CHAIN_SCANNER.tip
        if tip is None:
            tip = SCAN.chain_tip()
        return {'coverage': SCAN.coverage(SCAN.CATALOG, tip)}

    reload_in_thread(screenState, data, 'puzzle coverage', load_coverage, 5, COVERAGE_KEYS,
                     error="coverage not read: {e}")

    cov = data.get('coverage')
    rows = [['error', data['coverage_error']]] if data.get('coverage_error') else []
    if cov is None:
        tab_properties(win, screenState, keyboardState, main_scope, 'puzzle_scan_state',
                       rows + [['coverage', 'loading...']], pos, main_win_size)
        return
    tip, full = cov['tip'], cov['full']
    heights = tip + 1
    live = cov['live'] or {}
    if full['end'] is None:
        full_text = 'never run'
    else:
        info = full['info']
        state = 'running' if full['running'] else ('done' if full['chunks_done'] >= full['chunks_total'] else 'stopped')
        full_text = (f"{state} | chunks {full['chunks_done']}/{full['chunks_total']} | heights 0-{full['end'] - 1:,} | "
                     f"{info.get('workers', '?')} workers | started {UTILS.timestamp_to_date(info.get('started_at', 0))}")
        if full['eta'] is not None:
            full_text += f" | time left ~{format_duration(full['eta'])}"
        elif state == 'done' and full['last_done']:
            full_text += f" | finished {UTILS.timestamp_to_date(full['last_done'])}"
    rows += [['coverage', f"{cov['covered']:,} of {heights:,} heights ({cov['covered'] / heights:.2%})"],
             ['spends counted', f"{cov['spends']:,}"], ['puzzles', f"{cov['puzzles']:,}"],
             ['not scanned', gaps_text(cov['gaps'])], ['full scan', full_text],
             ['live scan', SCAN.CHAIN_SCANNER.status
              + (f" | from height {live['start_height']:,}" if live.get('start_height') is not None else '')],
             ['mempool scan', f"{SCAN.MEMPOOL_SCANNER.status} | transactions {len(SCAN.MEMPOOL_SCANNER.txs):,}"]]
    rows += scan_job_rows(data, data.get('scan_job_message') or SCAN.FULL_SCAN.message)
    pos = tab_properties(win, screenState, keyboardState, main_scope, 'puzzle_scan_state', rows, pos, main_win_size)

    busy = bool(data.get('scan_job'))
    has_gaps = full['end'] is not None and full['chunks_done'] < full['chunks_total']

    def open_puzzle_banner():
        banner_scope = ELEMENTS.confirm_banner_scope(screenState, main_scope, 'scan_everything_banner')
        banner_scope.cursor_x = 1  # cancel is selected when the banner opens
        screenState.activeScope = banner_scope

    pos = _service_buttons(win, screenState, main_scope, pos, main_win_size, [
        ('resume', not busy and not full['running'] and has_gaps,
         lambda: start_scan_job(screenState, data, 'starting the full scan', SCAN.FULL_SCAN.start,
                                SCAN.CATALOG, False, CONF.PUZZLE_SCAN_WORKERS)),
        ('stop', not busy and full['running'],
         lambda: start_scan_job(screenState, data, 'stopping the full scan', SCAN.FULL_SCAN.stop, SCAN.CATALOG)),
        ('rescan all', not busy and not full['running'], open_puzzle_banner),
    ])
    _service_note(win, screenState, pos, main_win_size,
                  "full scan: ~1-2 hours (~250-350 MB, high CPU) | live scan: ~150-300 MB/mo (with mempool)")

    lines = ["Scan the whole chain again?",
             f"The counts of {cov['puzzles']:,} puzzles ({cov['spends']:,} spends) are deleted and counted again from "
             f"height 0 to {tip:,}, with {CONF.PUZZLE_SCAN_WORKERS} worker processes: it takes one or two hours.",
             "The names and the catalog files are kept; the live scan goes on from the tip meanwhile."]
    if ELEMENTS.create_confirm_banner(win, screenState, main_scope, 'scan_everything_banner', lines, 'scan everything'):
        start_scan_job(screenState, data, 'starting the full scan', SCAN.FULL_SCAN.start,
                       SCAN.CATALOG, True, CONF.PUZZLE_SCAN_WORKERS)


# the filters of the all puzzles view: (field, label). A list field keeps an id; a text field
# keeps the text searched (lowercase)
PUZZLE_FILTER_FIELDS = [('family', 'family'), ('puzzle_type', 'puzzle type'), ('custody', 'custody'),
                        ('project', 'project'), ('status', 'status'), ('behaviour', 'spend output'),
                        ('name', 'name contains'),
                        ('layers', 'layers contain'), ('fingerprint', 'fingerprint contains')]
PUZZLE_TEXT_FILTERS = ('name', 'layers', 'fingerprint')
PUZZLE_STATUSES = [s.value for s in TYPES.PuzzleStatus]


def puzzle_filter_values(field: str) -> list:
    """(id, label) of the values a list field can be filtered on"""
    if field == 'status':
        return [(v, v) for v in PUZZLE_STATUSES]
    if field == 'behaviour':
        return [(v, v) for v in SCAN.BEHAVIOUR_CLASSES + [SCAN.BEHAVIOUR_NOT_RUN]]
    return [(v, PUZ.value_label(field, v)) for v in PUZ.field_values(field)]


def puzzle_filter_text(field: str, value: str) -> str:
    label = dict(PUZZLE_FILTER_FIELDS)[field]
    if field in PUZZLE_TEXT_FILTERS:
        return f"{label} '{value}'"
    return f"{label} = {value if field in ('status', 'behaviour') else PUZ.value_label(field, value)}"


BEHAVIOUR_TEMPLATE_ROWS = 3  # the modes of the template shown on the puzzle detail screen


def behaviour_rows(layered_puzzle_fingerprint: str, custody: str, outputs: bool = True) -> list:
    """The behaviour hint of the puzzle detail view (docs/classification.md, step 4): what the
    spends of the fingerprint output once run. A hint, never saved. [field, value] rows"""
    h = SCAN.BEHAVIOUR_HINTS.get(layered_puzzle_fingerprint)
    if h is None:
        return [['spend output', SCAN.BEHAVIOUR_NOT_RUN]]
    rows = [['spend output', f"{h['custody_hint']} ({h['runs']:,} {'spend' if h['runs'] == 1 else 'spends'} run)"]]
    suggest = SCAN.behaviour_custody_hint(layered_puzzle_fingerprint, custody)
    if suggest:
        rows.append(['custody hint', ' or '.join(PUZ.value_label('custody', v) or v for v in suggest)])
    if h['behaves_like']:
        rows.append(['like', ', '.join(f"{label} {s:.0%}" for label, s, _ in h['behaves_like'])])
    if h['disagrees']:
        rows.append(['disagrees', f"with the catalog: {h['disagrees']}"])
    t = h['template']
    if t['same']:
        rows.append(['same template', f"{t['same']:,} other {'puzzle' if t['same'] == 1 else 'puzzles'}"])
    if outputs:
        # the template (behaviour.py, step 6): a row per mode, its core then [the optional kinds]
        modes = t['modes'][:BEHAVIOUR_TEMPLATE_ROWS]
        rows += [['template' if i == 0 else '', SCAN.template_mode_text(m)] for i, m in enumerate(modes)]
        more = len(t['modes']) - len(modes)
        if more or t['rare']:
            rows.append(['', ' | '.join(([f"{more} more {'mode' if more == 1 else 'modes'}"] if more else [])
                                        + ([f"rare: {'<1%' if t['rare'] < 0.005 else format(t['rare'], '.0%')}"] if t['rare'] else []))])
    return rows


def puzzle_matches(entry, c: dict, layers: str, filters: list, revealed: str = '') -> bool:
    """The filters of the same field are alternatives (any), the fields must all match. revealed: the names of
    what its spends revealed, found by the name too"""
    by_field = {}
    for field, value in filters:
        by_field.setdefault(field, []).append(value)
    for field, values in by_field.items():
        if field == 'status':
            ok = c['status'] in values
        elif field == 'behaviour':
            ok = SCAN.behaviour_class(entry.layered_puzzle_fingerprint) in values
        elif field == 'project':
            projects = set((c['project'][0] or '').split(' + ')) | set(c['project_dependencies'][0])
            ok = any(v in projects for v in values)
        elif field == 'name':
            ok = any(v in (c['label'] or '').lower() or v in revealed for v in values)
        elif field == 'layers':
            ok = any(v in layers for v in values)
        elif field == 'fingerprint':
            ok = any(v in entry.layered_puzzle_fingerprint for v in values)
        else:
            ok = c[field][0] in values
        if not ok:
            return False
    return True


REVEALED_ROW = ' spend path'  # the end of the key of a sub-row of the all puzzles view, after the fingerprint


def revealed_sub_rows(fingerprint: str, revealed: list, columns: int) -> tuple:
    """The sub-rows of a puzzle split by its solutions (SCAN.RevealCounts): one for each thing they say,
    `└ [partial offer fill]` and its spends. Returns (rows, keys)"""
    rows = []
    for n, (label, spends) in enumerate(revealed):
        row = [f"{'└' if n == len(revealed) - 1 else '├'} [{label}]"] + [''] * (columns - 1)
        row[8] = f"{spends:,}"
        rows.append(row)
    return rows, [fingerprint + REVEALED_ROW] * len(rows)


def puzzles_all_row_colors(keys: list, columns: int, white) -> list:
    """The text color of each row in all puzzles: spend paths in white, puzzles default"""
    return [[white] * columns if k.endswith(REVEALED_ROW) else [None] * columns for k in keys]


def scopeAction_open_puzzle_row(scope: Scope, screenState: ScreenState, key: str = None):
    """enter on a row of the all puzzles view: the puzzle detail, on SPEND PATHS from a sub-row"""
    if key is None or not key.endswith(REVEALED_ROW):
        return scopeAction_open_puzzle(scope, screenState, key)
    new_scope = scopeAction_open_puzzle(scope, screenState, key.removesuffix(REVEALED_ROW))
    if new_scope is not scope:
        new_scope.cursor_x = len(PUZZLE_DETAIL_PAGES)
    return new_scope


def screen_puzzles_all(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """Every puzzle seen, with the spends in a time window, filtered by its fields. Under a puzzle
    split by its solutions (SCAN.splits_puzzle), a sub-row for each thing they say"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update_2d()
    data = main_scope.data
    filters = data.setdefault('filters', [])
    # c clears the filters, but not while typing a filter value
    if filters and screenState.activeScope.mode != TYPES.ScopeMode.INSERT:
        if keyboardState.key == 'c':
            filters.clear()
        else:
            screenState.footer_text += "| clear filters=c "

    title = 'all puzzles'
    win, main_win_size, pos = screen_win(stdscr, screenState, title)
    P_text = screenState.colorPairs["body"]
    # the counts go next to the title, on its text row
    status_pos = UIgraph.Point(1 + len(title) + 2 + 3, 2)

    entries, version = SCAN.CATALOG.snapshot()
    windows = list(SCAN.TIME_WINDOWS)

    # controls: the time window, under it the filters button with the filters in use; with the
    # filters on, a panel under them with the buttons to add one
    menus = []  # drawn last: an open list goes over the rest
    draw_window = lambda only_init, pos=pos: ELEMENTS.create_button_menu(win, screenState, main_scope, 'time window',
                                                                         windows, pos, only_init, value_width=3)
    window_scope = draw_window(True)
    menus.append(draw_window)
    window = windows[window_scope.cursor]
    pos += UIgraph.Point(0, 3)
    filters_button = ELEMENTS.create_button(win, screenState, main_scope, 'filters', pos,
                                            custom_scope_function=ScopeActions.press_enter, button_type='boolean')
    if filters_button.data.get('pressed_enter'):
        filters_button.data['pressed_enter'] = False
        data['show_filters'] = not data.get('show_filters')
    filters_button.bool = bool(data.get('show_filters'))
    # the filters in use: a strip in the color of the button, after a gap, as long as its text
    # and one column (before it)
    filters_text = ' · '.join(puzzle_filter_text(f, v) for f, v in filters)
    strip_x = pos.x + len('filters') + 4 + 3 + 3
    P_strip = UIgraph.addCustomColorTuple((screenState.colors["chia_green"], screenState.colors["dark_green"]),
                                          screenState.cursesColors)
    put_text(win, UIgraph.Point(strip_x, pos.y + 1), f" {filters_text or 'no filters'}", P_strip, bold=True)
    pos += UIgraph.Point(0, 3)

    if data.get('show_filters'):
        pos = _draw_filter_panel(win, stdscr, screenState, keyboardState, main_scope, pos, main_win_size,
                                 filters_button, filters, PUZZLE_FILTER_FIELDS, PUZZLE_TEXT_FILTERS,
                                 puzzle_filter_values, menus)
    pos += UIgraph.Point(0, 1)

    # the rows: cached until the catalog, the window, the filters or the counts change
    counts = SCAN.WINDOW_COUNTS.get(window) if window != 'all' else None
    reveals = SCAN.REVEAL_COUNTS.get(window)  # None while it is counted: no sub-rows yet
    key = (version, PUZ.catalog_generation(), SCAN.BEHAVIOUR_GENERATION, window, tuple(filters), id(counts), id(reveals))
    working = None  # what is being computed, at the top right; the table is empty meanwhile
    classes = None
    if data.get('rows_key') != key:
        classes = SCAN.CATALOG.classifications_ready(entries, screenState.running_threads, screenState.lock)
        if classes is None:
            working = f"classifying the puzzles: {SCAN.CATALOG.classifications_progress():,} of {len(entries):,}"
        elif window != 'all' and counts is None:
            working = f"counting the spends in the last {window}..."
    if data.get('rows_key') != key and working is None:
        found = []
        for e in entries:
            c = classes[e.layered_puzzle_fingerprint]
            layers = ' > '.join(e.sub_puzzle_names())
            revealed = (reveals or {}).get(e.layered_puzzle_fingerprint, [])
            if filters and not puzzle_matches(e, c, layers.lower(), filters, ' | '.join(label for label, _ in revealed).lower()):
                continue
            n = e.seen_count if window == 'all' else counts.get(e.layered_puzzle_fingerprint, 0)
            if window != 'all' and n == 0:
                continue
            found.append((n, e, c, layers, revealed))
        found.sort(key=lambda r: -r[0])
        rows, row_keys = [], []
        for n, e, c, layers, revealed in found:
            rows.append([
                 c['label'] or '-',
                 # the auto name: what the layers alone give, '=' when it is the name
                 '=' if c['auto_label'] == c['label'] else c['auto_label'] or '-',
                 PUZ.value_label('family', c['family'][0]) or '-',
                 PUZ.value_label('puzzle_type', c['puzzle_type'][0]) or '-',
                 PUZ.value_label('custody', c['custody'][0]) or '-',
                 PUZ.project_label(c['project'][0]) or '-',
                 layers, str(c['depth'] or '-'), f"{n:,}", UTILS.timestamp_to_date(e.last_seen) if e.last_seen else '-',
                 c['status']])
            row_keys.append(e.layered_puzzle_fingerprint)
            if revealed:
                sub_rows, sub_keys = revealed_sub_rows(e.layered_puzzle_fingerprint, revealed, len(rows[-1]))
                rows += sub_rows
                row_keys += sub_keys
        colors = puzzles_all_row_colors(row_keys, len(rows[0]) if rows else 0, screenState.colors["white"])
        data['rows'], data['row_keys'], data['row_colors'], data['rows_key'] = rows, row_keys, colors, key
        data['rows_puzzles'] = len(found)
        data['rows_spends'] = sum(r[0] for r in found)
    ready = data.get('rows_key') == key
    rows, keys, colors = (data.get('rows', []), data.get('row_keys', []), data.get('row_colors', [])) if ready \
        else ([], [], [])

    # the counts in tags beside the title (rule 1); the classifying and the counting in the
    # window run in threads: the loading line of the header shows them
    window_text = 'all time' if window == 'all' else f"the last {window}"
    tags = ([f"{data.get('rows_puzzles', 0):,} of {len(entries):,} puzzles", f"{data.get('rows_spends', 0):,} spends in {window_text}"]
            if ready else [f"{len(entries):,} puzzles"])
    x = status_pos.x - 1
    for text in tags:
        if x + len(text) + 2 > main_win_size.x - 2:
            break
        x = ELEMENTS.create_tag(win, screenState, x, 1, text, 'value')

    legend = ['name', 'auto name', 'family', 'puzzle type', 'custody', 'project', 'layers', 'depth',
              f'spends {window}', 'last seen', 'status']
    column_widths = [28, 28, 9, 14, 9, 16, 29, None, None, None, None]
    if rows or (entries and not ready):
        tab_scope = screenState.scopes.get(f"{main_scope.id}_all_puzzles")
        if tab_scope is not None and tab_scope.data.get('rows_key') != data.get('rows_key'):
            # new rows: create_tab compares only the first and the last row with its cache
            tab_scope.data['cached_data_table'] = tab_scope.data['column_sizes'] = None
            tab_scope.data['rows_key'] = data.get('rows_key')
        tab_size = UIgraph.Point(main_win_size.x - 2, main_win_size.y - pos.y - 2)
        table_scope = ELEMENTS.create_tab(win, screenState, main_scope, 'all_puzzles', rows, keys,
                                          colors if rows else fresh_table_colors(rows),
                                          False, pos, tab_size, keyboardState, scopeAction_open_puzzle_row, True, False,
                                          legend, column_widths)
        ELEMENTS.create_table_color_legend(win, screenState, table_scope,
                                           [(None, 'puzzle'), (screenState.colors["white"], 'spend path')])
        screenState.help_notes.append("spend path: split by the solution (enter opens SPEND PATHS)")
    else:
        put_text(win, pos + UIgraph.Point(0, 1),
                 "no puzzles: scan the chain in services, PUZZLES" if not entries else "no puzzles match", P_text)

    for draw in sorted(menus, key=lambda draw: draw(True) is screenState.activeScope):
        draw(False)


def scopeAction_open_puzzle_tree(scope: Scope, screenState: ScreenState, layered_puzzle_fingerprint: str = None):
    """enter on a layered puzzle of the unknown puzzle mods view: the puzzle detail on its TREE page"""
    new_scope = scopeAction_open_puzzle(scope, screenState, layered_puzzle_fingerprint)
    if new_scope is not scope:
        new_scope.cursor_x = PUZZLE_DETAIL_PAGES.index('tree')
    return new_scope


# EXPLORING: tree system (internal/tree-system.md), classification (internal/classification.md,
# "Guesses")
UNKNOWN_MODS_ALL = 'curried values'  # the button that shows the mods with values curried in too
# the mods table: what was measured, then (past the right edge, for the search) what each way
# of recognizing a mod says (SCAN.unknown_mod_views); the table over it shows it for the mod selected
UNKNOWN_MODS_LEGEND = ['puzzle mod', 'layered puzzles', 'spends', 'bytes', 'first seen', 'last spend', 'mod hash',
                       'closest', 'also close', 'code guess', 'recognizer', 'rule', 'spend output', 'analysts']
# the whole hash: the columns after it start past the right edge on a wide screen
UNKNOWN_MODS_WIDTHS = [None, None, None, None, None, None, 64, 40, 60, 30, None, 60, None, 40]
UNKNOWN_MODS_FOCUS_ROWS = 9  # the rows of the table of the selected mod: its height does not change
UNKNOWN_MODS_LIST_MIN = 7  # the lines the list of the mods needs (3 rows) to have the selected mod's table above it


def mod_match_texts(matches, subtrees: int) -> list:
    """The code matches [(catalog puzzle, share, jaccard)] of a mod as the screens show them
    (PUZ.code_match_text), the most telling first, each text once ('too small' once)"""
    return list(dict.fromkeys(PUZ.code_match_text(m[0], m[1], m[2], subtrees)
                              for m in PUZ.code_matches_ordered(matches, subtrees)))


def scopeAction_open_unknown_mod(scope: Scope, screenState: ScreenState, mod_hash: str = None):
    """enter on a row of the unknown puzzle mods view: the puzzle mod detail"""
    if mod_hash is None:
        return scope
    return open_child_screen(scope, screenState, f"puzzle_mod_{mod_hash}", screen_unknown_mod_detail,
                             mod_hash=mod_hash)


def custody_cell(custody) -> str:
    return (PUZ.value_label('custody', custody) or custody).lower() if custody else '-'


def reader_guess_cell(g: dict) -> str:
    """an analyst's custody, with ? when it was not sure"""
    return custody_cell(g.get('custody')) + ('' if g.get('sure') else '?')


def unknown_mod_view_texts(view) -> list:
    """What the strategies say about a mod, as texts for the search: the code guess, the
    recognizer's custody, rule and reasons, the behaviour hint, the analysts' custodies and notes"""
    if not view:
        return []
    texts = [CONF.KNOWN_PUZZLES.get(view['code_guess'], {}).get('name', '')] if view['code_guess'] else []
    rec = view['recognizer']
    if rec:
        texts += [custody_cell(rec['custody']), rec['summary'], *rec.get('reasons', [])]
    if view['behaviour']:
        texts.append(view['behaviour']['custody_hint'] or '')
    for reader, g in view['readers'].items():
        texts += [reader, custody_cell(g.get('custody')), g.get('note') or '']
    return texts


def unknown_mod_row(m: dict, view) -> list:
    """A row of the unknown puzzle mods view (UNKNOWN_MODS_LEGEND): what was measured, then what
    each strategy says (view: SCAN.unknown_mod_views, None while it is read)"""
    close = mod_match_texts(m['matches'], m['subtrees'])
    row = [PUZ.label_name(m['mod_hash']), f"{m['layered']:,}", f"{m['spends']:,}", f"{m['size']:,}",
           f"{m['first_height']:,}" if m['first_height'] is not None else '-',
           f"{m['last_height']:,}" if m['last_height'] is not None else '-', m['mod_hash'],
           close[0] if close else 'no match', ', '.join(close[1:]) or '-']
    if view is None:
        return row + ['-'] * 5
    guess = view['code_guess']
    rec = view['recognizer']
    readers = ', '.join(f"{r} {reader_guess_cell(g)}" for r, g in sorted(view['readers'].items())) or '-'
    return row + [CONF.KNOWN_PUZZLES.get(guess, {}).get('name', '-') if guess else '-',
                  custody_cell(rec['custody']) if rec else '-', rec['summary'] if rec else '-',
                  (view['behaviour'] or {}).get('custody_hint') or '-', readers]


def screen_puzzles_unknown_mods(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """The puzzle mods in the trees of the puzzles DB that are not in the catalog. At the top the
    time window (the mods spent in it), curried values (the mods with values curried in too) and the
    search. In the middle, what each strategy says about the mod selected below
    (SCAN.unknown_mod_views: code guess, recognizer, behaviour, the analysts' guesses). Below, the
    mods, one row each, the most spent first: what was measured, then past the right edge what
    the strategies say, for the search. Enter opens one; r reads the index again"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update_2d()
    data = main_scope.data

    title = 'unknown puzzle mods'
    win, main_win_size, pos = screen_win(stdscr, screenState, title)
    P_text = screenState.colorPairs["body"]
    P_error = screenState.colorPairs["error"]
    status_pos = UIgraph.Point(1 + len(title) + 2 + 3, 2)

    # the index (puzzles DB), in a thread, once, again with r (rule 6)
    if (keyboardState.key == 'r' and screenState.activeScope.mode != TYPES.ScopeMode.INSERT
            and data.get('mods') is not None):
        data.pop('mods')
        data.pop('views', None)
    if 'mods' not in data:
        data['mods'] = None

        def load():
            try:
                data['mods'] = SCAN.unknown_mods()
            except Exception as e:
                logging(debug_logger, "DEBUG", f"UNKNOWN PUZZLE MODS: {e}")
                data['mods'] = {'error': str(e), 'mods': []}
        _start_screen_thread(screenState, 'unknown puzzle mods', load)

    # the filters on the first row: the time window (the mods spent in it), curried values
    menus = []
    windows = list(SCAN.TIME_WINDOWS)
    draw_window = lambda only_init, pos=pos: ELEMENTS.create_button_menu(win, screenState, main_scope, 'time window',
                                                                         windows, pos, only_init, value_width=3)
    window = windows[draw_window(True).cursor % len(windows)]
    menus.append(draw_window)
    # the mods with values curried in (SCAN.unknown_mod_curried) are hidden unless this button
    # is on: the mod under their values is in the view on its own, most often with the same match
    x = pos.x + len('time window') + 2 + 3 + 7 + 2
    all_button = ELEMENTS.create_button(win, screenState, main_scope, UNKNOWN_MODS_ALL, UIgraph.Point(x, pos.y),
                                        custom_scope_function=ScopeActions.press_enter, button_type='boolean')
    if all_button.data.pop('pressed_enter', False):
        data['show_all'] = not data.get('show_all')
    show_all = bool(data.get('show_all'))
    all_button.bool = show_all
    explainer_pos = UIgraph.Point(x + len(UNKNOWN_MODS_ALL) + 4 + 3 + 2, pos.y + 1)
    pos += UIgraph.Point(0, 4)  # an empty row between the buttons and the search
    # the second row: the search, in every column of the mods (also the ones past the right
    # edge: what the strategies say) and in the analysts' notes and the recognizer's reasons
    prompt_length = min(60, max(20, main_win_size.x - 30))
    search_scope = ELEMENTS.create_prompt(win, screenState, keyboardState, main_scope, 'unknown_mods_search', pos,
                                          "search: ", prompt_length, P_text, True, False,
                                          custom_scope_function=scopeAction_search_to_table('unknown_mods'),
                                          search=True)
    search = search_scope.data.get('prompt', '')
    pos += UIgraph.Point(0, 3)

    loaded = data['mods']
    if loaded is not None:
        screenState.footer_text += "| reload=r "
        if loaded.get('error'):
            put_text(win, pos + UIgraph.Point(0, 1), loaded['error'], P_error, bold=True)
    # what each strategy says, in a thread once the mods are read (rule 6)
    if loaded and not loaded.get('error') and 'views' not in data:
        data['views'] = None

        def load_views(mods=loaded['mods']):
            try:
                data['views'] = SCAN.unknown_mod_views(mods)
            except Exception as e:
                logging(debug_logger, "DEBUG", f"UNKNOWN PUZZLE MODS views: {e}")
                data['views'] = {}
        _start_screen_thread(screenState, 'the guesses of the unknown mods', load_views)
    views = data.get('views')
    # the first height of the time window, once per window (block_times of the puzzles DB)
    since_cache = data.setdefault('window_since', {})
    if window not in since_cache:
        try:
            since_cache[window] = SCAN.height_since(SCAN.TIME_WINDOWS[window]) if SCAN.TIME_WINDOWS[window] else None
        except Exception as e:
            logging(debug_logger, "DEBUG", f"UNKNOWN PUZZLE MODS window: {e}")
            since_cache[window] = None
    since = since_cache[window]
    key = (window, show_all, id(loaded), search, id(views))
    if loaded and not loaded.get('error') and data.get('rows_key') != key:
        groups = ELEMENTS.parse_filter(search)
        found = []
        for m in loaded['mods']:
            if m['curried'] == 'values' and not show_all:
                continue
            if since is not None and (m['last_height'] is None or m['last_height'] < since):
                continue
            view = (views or {}).get(m['mod_hash'])
            row = unknown_mod_row(m, view)
            # the search finds the analysts' notes and the recognizer's reasons too
            if groups and not ELEMENTS.filter_match(groups, row + unknown_mod_view_texts(view)):
                continue
            found.append((row, m['mod_hash'], m['spends']))
        data['rows'], data['row_keys'] = [r[0] for r in found], [r[1] for r in found]
        data['rows_spends'], data['rows_key'] = sum(r[2] for r in found), key
        data['unknown_mods_rows'] = len(found)
        data['values_mods'] = sum(m['curried'] == 'values' for m in loaded['mods'])
        data['mods_by_hash'] = {m['mod_hash']: m for m in loaded['mods']}
    ready = data.get('rows_key') == key
    rows, keys = (data['rows'], data['row_keys']) if ready else ([], [])

    # the counts in tags beside the title (rule 1); the work in the background is in the loading
    # line of the header (its threads), not here
    tags = ([(f"{len(rows):,} of {len(loaded['mods']):,} puzzle mods", 'value'),
             (f"{data['rows_spends']:,} spends", 'value')] if ready else [])
    x = status_pos.x - 1
    for text, kind in tags:
        if x + len(text) + 2 > main_win_size.x - 2:
            break
        x = ELEMENTS.create_tag(win, screenState, x, 1, text, kind)
    if ready:
        # what the button changes, next to it (in the colors of the filters strip of the all
        # puzzles view): the most telling parts that fit
        values_mods = data['values_mods']
        parts = [f"{values_mods:,} {'shown' if show_all else 'hidden'}: values curried in",
                 "the mod under the values has a row of its own"]
        P_strip = UIgraph.addCustomColorTuple((screenState.colors["chia_green"], screenState.colors["dark_green"]),
                                              screenState.cursesColors)
        width = main_win_size.x - explainer_pos.x - 2
        if width > 10:
            put_text(win, explainer_pos, f" {fit_parts(parts, width - 2)} ", P_strip, bold=True)

    screenState.help_notes.append(UNKNOWN_MOD_STRATEGIES_HELP)
    screenState.help_notes.extend(UNKNOWN_MODS_NOTES)
    # in the middle, what each strategy says about the mod selected below; a fixed height, so the
    # table below does not move
    tab_scope = screenState.scopes.get(f"{main_scope.id}_unknown_mods")
    focus_height = max(min(UNKNOWN_MODS_FOCUS_ROWS + 4, (main_win_size.y - pos.y - 2) // 2), 5)
    selected = (keys[tab_scope.cursor % len(keys)] if tab_scope is not None else keys[0]) if keys else None
    # a low terminal (24 rows): only the list; enter opens the mod, its STRATEGIES page says the same
    show_focus = main_win_size.y - pos.y - 2 >= 1 + focus_height + 1 + UNKNOWN_MODS_LIST_MIN
    if selected is None:
        focus_rows = [['-', '-', 'no puzzle mod selected']]
    elif views is None:
        focus_rows = [['-', '-', 'not read yet']]
    else:
        m = data['mods_by_hash'][selected]
        focus_rows = unknown_mod_strategy_detail_rows(dict(views=views.get(selected), matches=m['matches'],
                                                           subtrees=m['subtrees']))
    # its label on the row over it (rule 2, as the live log): which mod it is about (the work in
    # the background is in the tags beside the title)
    if show_focus:
        labels_pos, pos = pos, pos + UIgraph.Point(0, 1)
        ELEMENTS.create_tab(win, screenState, main_scope, 'unknown_mods_focus', focus_rows,
                            [str(n) for n in range(len(focus_rows))], fresh_table_colors(focus_rows), False, pos,
                            UIgraph.Point(main_win_size.x - 2, focus_height), keyboardState,
                            scopeAction_nothing, True, False, UNKNOWN_MOD_STRATEGIES_LEGEND,
                            unknown_mod_strategies_widths(main_win_size.x - 2), no_cache=True)
        table_labels(win, screenState, labels_pos, main_win_size.x - 2, None, None,
                     f"the guesses about {PUZ.label_name(selected)}" if selected else None)
        pos += UIgraph.Point(0, focus_height + 1)

    # below, the mods: what was measured, then past the right edge what the strategies say (for
    # the search, and → shows it)
    if rows:
        if tab_scope is not None and tab_scope.data.get('rows_key') != data.get('rows_key'):
            # new rows: create_tab compares only the first and the last row with its cache
            tab_scope.data['cached_data_table'] = tab_scope.data['column_sizes'] = None
            tab_scope.data['rows_key'] = data.get('rows_key')
            tab_scope.cursor = 0
        tab_size = UIgraph.Point(main_win_size.x - 2, max(main_win_size.y - pos.y - 2, 5))
        ELEMENTS.create_tab(win, screenState, main_scope, 'unknown_mods', rows, keys, fresh_table_colors(rows),
                            False, pos, tab_size, keyboardState, scopeAction_open_unknown_mod, True, False,
                            UNKNOWN_MODS_LEGEND, UNKNOWN_MODS_WIDTHS)
    elif ready:
        put_text(win, pos + UIgraph.Point(0, 1), "no puzzle mods like this", P_text, bold=True)

    for draw in menus:
        draw(False)


UNKNOWN_MOD_PAGES = ['code', 'layered puzzles', 'closest', 'strategies']


def scopeAction_compare_mod_with(scope: Scope, screenState: ScreenState, catalog_puzzle: str = None):
    """enter on a row of the CLOSEST page of a puzzle mod: its code is shown under the mod's own,
    on the CODE page"""
    main_scope = scope.main_scope
    if catalog_puzzle is not None:
        main_scope.data['compare_with'] = catalog_puzzle
        main_scope.cursor_x = UNKNOWN_MOD_PAGES.index('code')
    screenState.activeScope = main_scope
    return main_scope


# under the table of the STRATEGIES page: how each strategy tries to tell what a mod is or does
# [strategy, what it reads, how it decides, what it answers]
UNKNOWN_MOD_STRATEGY_HOW = [
    ['code guess', "its code tree against every catalog puzzle", "a build: match kind match, share 50% or more",
     "the catalog puzzle (~name); no custody"],
    ['recognizer', "its code, uncurried, in its most spent tree",
     "rules on signatures, announcements, coins, keys, layer", "a custody and the rule that decided"],
    ['spend output', "what its spends output on chain, run again", "kind of conditions: signed, open, by announcement...",
     "a hint and the custodies it fits; never contract"],
    ['analysts', "a sheet: layers, matches, curried values, spends, code", "an agent or a person reads the code",
     "a custody, sure or not, branches, a note"],
]
UNKNOWN_MOD_STRATEGY_HOW_LEGEND = ['strategy', 'what it reads', 'how it decides', 'what it guesses']


# the keys banner (?) of the unknown puzzle mods view and of the STRATEGIES page: what each
# strategy reads, a legend (ui-rules 3)
UNKNOWN_MOD_STRATEGIES_LEGEND = ['strategy', 'guess', 'why']
# fixed, so the columns do not move from a mod to the next: strategy holds 'analyst ' and an
# analyst id (up to 64 characters, about 30 so far), guess a catalog puzzle name (up to about 90,
# 9 in 10 under 62) or a custody; a longer text is cut. why takes the room left
UNKNOWN_MOD_STRATEGIES_WIDTHS = [38, 30]
UNKNOWN_MOD_STRATEGIES_WIDTHS_NARROW = [24, 16]  # under UNKNOWN_MOD_STRATEGIES_WIDE_FROM: room for why
UNKNOWN_MOD_STRATEGIES_WIDE_FROM = 140


def unknown_mod_strategies_widths(table_width: int) -> list:
    """The widths of a table of the strategies (UNKNOWN_MOD_STRATEGIES_LEGEND): fixed, why the room left"""
    return widths_with_rest(UNKNOWN_MOD_STRATEGIES_WIDTHS if table_width >= UNKNOWN_MOD_STRATEGIES_WIDE_FROM
                            else UNKNOWN_MOD_STRATEGIES_WIDTHS_NARROW, table_width)
READER_ROW_PREFIX = 'analyst '  # before an analyst's id in the rows of the strategies: opus -> analyst opus
UNKNOWN_MOD_STRATEGIES_HELP = TYPES.HelpTable('the strategies', [
    ('code guess', "its code against the catalog's: the catalog puzzle it is a build of, no custody"),
    ('recognizer', "rules on what its code can do (signatures, announcements, coins, keys, layer): a "
                   "custody; └ why: what made its rule fire"),
    ('spend output', "what its spends output on chain, run again: a hint and the custodies it fits"),
    ('analysts', "an agent or a person read its code (an analyst pack): a custody, sure or not, a note"),
    ('?', "after an analyst's guess: it was not sure"),
])
UNKNOWN_MODS_NOTES = [
    "time window: the mods spent in it (their last spend)",
    "columns past the right edge: what the strategies say, for the search; → shows them",
]


def unknown_mod_strategy_detail_rows(detail: dict) -> list:
    """The STRATEGIES page of a puzzle mod: [strategy, guess, why], a row per strategy
    (SCAN.unknown_mod_views), the analysts last (? when not sure)"""
    view = detail.get('views')
    if not view:
        return [['-', '-', 'the strategies were not read']]
    guess = view['code_guess']
    close = mod_match_texts(detail['matches'], detail['subtrees'])
    rows = [['code guess', CONF.KNOWN_PUZZLES.get(guess, {}).get('name', '-') if guess else '-',
             f"closest: {close[0]}" if close else 'no catalog puzzle has code in common with it']]
    rec = view['recognizer']
    rows.append(['recognizer', custody_cell(rec and rec['custody']),
                 rec['summary'] if rec else 'the code could not be read'])
    for reason in (rec or {}).get('reasons', []):  # what made its rule fire, a row each
        rows.append(['  └ why', '', reason])
    beh = view['behaviour']
    fits = SCAN.BEHAVIOUR_FITS.get(beh['custody_hint']) if beh else None
    rows.append(['spend output', beh['custody_hint'] if beh else '-',
                 (f"{beh['runs']:,} spends run" + (f", fits {', '.join(custody_cell(c) for c in fits)}" if fits else
                                                   ", tells no custody")) if beh else 'no spend run'])
    for reader, g in sorted(view['readers'].items()):
        says = [g.get('note') or '']
        if g.get('branches'):
            says.append('branches: ' + '; '.join(g['branches']))
        if g.get('effective'):
            says.append(f"effective: {g['effective']}")
        if g.get('secret'):
            says.append('a secret gates it')
        rows.append([READER_ROW_PREFIX + reader, reader_guess_cell(g), ' | '.join(says)])
    if not view['readers']:
        rows.append(['analysts', '-', 'no analyst answered'])
    return rows


def screen_unknown_mod_detail(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """One puzzle mod of the unknown puzzle mods view: what it is on the title row, and a page for
    each tab (UNKNOWN_MOD_PAGES, ←→ on the screen): its code, the layered puzzles it is in (enter
    opens one on its TREE page), the catalog puzzles its code is shared with
    (SCAN.unknown_mod_detail)"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    # ←→ switch the page (cursor_x), ↑↓ go through the elements of the page
    main_scope.update()
    data = main_scope.data
    mod_hash = data['mod_hash']

    title = 'puzzle mod'
    win, main_win_size, pos = screen_win(stdscr, screenState, title)
    P_text = screenState.colorPairs["body"]
    P_error = screenState.colorPairs["error"]
    P_title = screenState.colorPairs["xch"]
    C_background = screenState.colors["background"]

    # the index in the puzzles DB, in a thread, once (rule 6)
    if 'detail' not in data:
        data['detail'] = None

        def load():
            try:
                detail = SCAN.unknown_mod_detail(mod_hash)
                if not detail.get('error'):  # what each strategy says (the STRATEGIES page)
                    mod = dict(mod_hash=mod_hash, matches=detail['matches'], subtrees=detail['subtrees'])
                    detail['views'] = SCAN.unknown_mod_views([mod]).get(mod_hash)
                data['detail'] = detail
            except Exception as e:
                logging(debug_logger, "DEBUG", f"PUZZLE MOD detail: {e}")
                data['detail'] = {'error': str(e)}
        _start_screen_thread(screenState, 'puzzle mod', load)
    detail = data['detail']

    ##### what the puzzle mod is, on the title row (rule 1)
    info = [PUZ.label_name(mod_hash)]
    if detail and not detail.get('error'):
        close = mod_match_texts(detail['matches'], detail['subtrees'])
        first = f"{detail['first_height']:,}" if detail['first_height'] is not None else '-'
        info += ["closest: " + (close[0] if close else 'no catalog puzzle'),
                 f"{detail['size']:,} bytes", f"first seen at height {first}"]
    info_x = 1 + len(title) + 4
    put_text(win, UIgraph.Point(info_x, 2), fit_parts(info, main_win_size.x - info_x - 2), P_text)
    pos += UIgraph.Point(0, 1)
    if detail is None:
        put_text(win, pos + UIgraph.Point(0, 1), "reading the index...", P_text, bold=True)
        return
    if detail.get('error'):
        put_text(win, pos + UIgraph.Point(0, 1), detail['error'], P_error, bold=True)
        return

    page = UNKNOWN_MOD_PAGES[main_scope.cursor_x % len(UNKNOWN_MOD_PAGES)]
    if screenState.activeScope is main_scope:
        screenState.footer_text += "| switch page=←→ "
    table_pos = pos + UIgraph.Point(0, 2)
    # as tall as its rows, at most to the footer (rule 7)
    sized = lambda rows: UIgraph.Point(main_win_size.x - 2, max(min(len(rows) + 4, main_win_size.y - table_pos.y - 2), 6))
    size = sized([])
    wide = main_win_size.x >= KNOWN_CATS_WIDE_FROM
    match page:
        case 'code':
            # its code, and under it the code of a catalog puzzle it shares code with (the closest,
            # or the one chosen on the CLOSEST page), laid out the same way to read them together.
            # The width of the tables less the line numbers, the separators, the scroll bar and
            # the frame (20)
            width = max(size.x - 20, 20)
            # the most telling match first, as on the title row, then the ones under CODE_MATCH_MIN
            ordered = PUZ.code_matches_ordered(detail['matches'], detail['subtrees'])
            matches = [m for m in ordered + [m for m in detail['matches'] if m not in ordered]
                       if m[0] in detail['catalog_code']]
            compare = None
            if matches:
                compare = matches[0]
                if data.get('compare_with') in [m[0] for m in matches]:
                    compare = next(m for m in matches if m[0] == data['compare_with'])
            # laid out in a thread (half a second for a long code), again for another width or another
            # puzzle to compare: the ones before stay on the screen
            laid = data.get('code_laid')  # (key, rows and keys of the code, rows and keys of the other)
            if (laid is None or laid[0] != (width, compare)) and not data.get('code_laying'):
                data['code_laying'] = True

                def lay(key=(width, compare)):
                    try:
                        tables = [([[str(n + 1), line] for n, line in enumerate(lines)], [str(n) for n in range(len(lines))])
                                  for lines in (PUZ.clvm_lines(detail['code'], width),
                                                PUZ.clvm_lines(detail['catalog_code'][compare[0]], width) if compare else [])]
                        data['code_laid'] = (key, *tables)
                    except Exception as e:
                        logging(debug_logger, "DEBUG", f"PUZZLE MOD code not laid out: {e!r}")
                        data['code_laid'] = (key, ([['1', f"the code was not laid out: {e}"]], ['0']), ([], []))
                    finally:
                        data['code_laying'] = False
                _start_screen_thread(screenState, 'puzzle mod code', lay)
            if laid is None:
                laid = ((width, compare), ([['', 'laying out the code...']], ['0']), ([['', 'laying out the code...']], ['0']))
            (rows, keys), (compare_rows, compare_keys) = laid[1:]
            compare = laid[0][1]  # the one these lines are of
            count = lambda n: f"{n:,} line" + ('' if n == 1 else 's')
            # the space to the footer, shared: half each, less for a table with fewer rows
            space = main_win_size.y - table_pos.y - 2
            top = max(min(len(rows) + 4, space if not compare else (space - 1) // 2), 6)
            ELEMENTS.create_table(win, screenState, main_scope, 'mod_code', ELEMENTS.TableSource(rows, keys, fixed=True),
                                  ELEMENTS.TableLook(['#', fit_text(f"{PUZ.label_name(mod_hash)}, {count(len(rows))}", width)],
                                                     [None, width]),
                                  table_pos, UIgraph.Point(size.x, top), keyboardState, scopeAction_nothing)
            compare_pos = table_pos + UIgraph.Point(0, top + 1)
            if compare and space - top - 1 >= 6:
                # the legend in the column: a longer one widens it, and the table drops it when it does not fit
                legend = ['#', fit_text(f"{compare[1]:.0%} shared with {PUZ.label_project_name(compare[0])}, "
                                        f"{count(len(compare_rows))}", width)]
                ELEMENTS.create_table(win, screenState, main_scope, 'mod_compare',
                                      ELEMENTS.TableSource(compare_rows, compare_keys, fixed=True),
                                      ELEMENTS.TableLook(legend, [None, width]), compare_pos,
                                      UIgraph.Point(size.x, max(min(len(compare_rows) + 4, space - top - 1), 6)),
                                      keyboardState, scopeAction_nothing)
            elif not compare:
                put_text(win, compare_pos, "no catalog puzzle has code in common with it", P_text)
        case 'layered puzzles':
            rows, keys = [], []
            for u in detail['uses']:
                name = u['label'] or u['collapsed']
                rows.append([name, u['status'], ', '.join(dict.fromkeys(u['roles'])), f"{u['spends']:,}",
                             f"{u['last_height']:,}" if u['last_height'] is not None else '-',
                             u['layered_puzzle_fingerprint'], u['tree_fingerprint']])
                # enter opens the puzzle detail: only a fingerprint the main puzzles DB has
                keys.append(u['layered_puzzle_fingerprint']
                            if SCAN.CATALOG.get(u['layered_puzzle_fingerprint']) is not None else None)
            if rows:
                ELEMENTS.create_tab(win, screenState, main_scope, 'mod_uses', rows, keys, fresh_table_colors(rows),
                                    False, table_pos, sized(rows), keyboardState, scopeAction_open_puzzle_tree, True, False,
                                    ['layered puzzle', 'status', 'where the mod is', 'spends', 'last height',
                                     'fingerprint', 'tree fingerprint'],
                                    column_widths=[30, None, 34, None, None, 14, 14] if wide else [18, None, 22, None, None, 12, 12])
            else:
                put_text(win, table_pos + UIgraph.Point(0, 1), "it is in no puzzle's tree", P_text)
        case 'closest':
            if screenState.activeScope.name.endswith('_mod_matches'):
                screenState.footer_text += "| compare its code=enter "
            rows = [[str(n + 1), PUZ.label_project_name(other), f"{share:.0%}", f"{jaccard:.0%}",
                     PUZ.code_match_kind(share, jaccard, detail['subtrees']) or 'no: code most puzzles have',
                     CONF.KNOWN_PUZZLES.get(other, {}).get('name', '-'), other]
                    for n, (other, share, jaccard) in enumerate(detail['matches'])]
            if rows:
                ELEMENTS.create_tab(win, screenState, main_scope, 'mod_matches', rows,
                                    [other for other, _, _ in detail['matches']],
                                    fresh_table_colors(rows), False, table_pos, sized(rows), keyboardState,
                                    scopeAction_compare_mod_with, True, False,
                                    ['#', 'catalog puzzle', 'of its code', 'jaccard', 'match kind', 'catalog name',
                                     'puzzle hash'],
                                    column_widths=[None, 42 if wide else 26, None, None, None, 40 if wide else 20, 12])
            else:
                put_text(win, table_pos + UIgraph.Point(0, 1), "no catalog puzzle has code in common with it", P_text)

        case 'strategies':
            # EXPLORING: classification: what each way of recognizing it says, the analysts last
            screenState.help_notes.append(UNKNOWN_MOD_STRATEGIES_HELP)
            rows = unknown_mod_strategy_detail_rows(detail)
            ELEMENTS.create_tab(win, screenState, main_scope, 'mod_strategies', rows, [str(n) for n in range(len(rows))],
                                fresh_table_colors(rows), False, table_pos, sized(rows), keyboardState,
                                scopeAction_nothing, True, False, UNKNOWN_MOD_STRATEGIES_LEGEND,
                                column_widths=unknown_mod_strategies_widths(sized(rows).x))
            # under it, how each strategy works, in the room left
            how_pos = table_pos + UIgraph.Point(0, sized(rows).y + 1)
            how_height = min(len(UNKNOWN_MOD_STRATEGY_HOW) + 4, main_win_size.y - how_pos.y - 2)
            if how_height >= 5:
                ELEMENTS.create_tab(win, screenState, main_scope, 'mod_strategies_how', UNKNOWN_MOD_STRATEGY_HOW,
                                    [r[0] for r in UNKNOWN_MOD_STRATEGY_HOW],
                                    fresh_table_colors(UNKNOWN_MOD_STRATEGY_HOW), False, how_pos,
                                    UIgraph.Point(main_win_size.x - 2, how_height), keyboardState,
                                    scopeAction_nothing, True, False, UNKNOWN_MOD_STRATEGY_HOW_LEGEND,
                                    column_widths=[None, None, None, None])

    ##### the tabs, after the page: the ▀ under the selected one is the top border of the table (rule 2)
    P_tab_title = screenState.colorPairs["title"]
    P_tab_soft = screenState.colorPairs["tab_soft"]
    for name in UNKNOWN_MOD_PAGES:
        text = f" {name.upper()} "
        selected = name == page
        P_used = P_title if selected else P_tab_title
        ELEMENTS.create_text_double_space(win, screenState, pos, text, P_used, C_background, 3, True)
        underline = pos + UIgraph.Point(0, 2)
        ELEMENTS.create_text(win, underline, (u'▀' if selected else ' ') * (len(text) + 2),
                             P_tab_soft if selected else P_used, True)
        pos += UIgraph.Point(len(text) + 2, 0)


# EXPLORING: classification (internal/classification.md, "Guesses"): the name the unknown screen
# the tabs: (title, the kind of guess: the custody of unknown puzzle mods, or the issuance of
# unknown TAIL mods, what its analysts' column of values is)
NAME_UNKNOWN_TABS = [('puzzles', 'mods', 'custodies', 'custody'), ('TAILs', 'tails', 'issuances', 'issuance'),
                     ('spend paths', 'actions', None, None)]  # spend paths: unknown_actions_tab, no packs
READER_PACK_NEW = 'not guessed yet'  # only the mods no analyst guessed yet (guess.py pack --new)
READERS_LEGEND = ['analyst', 'model', 'guesses', 'sure', '{values}', 'packs', 'last guess', 'file']
READERS_WIDTHS = [None, None, None, None, 60, 40, None, None]
READER_PACKS_LEGEND = ['pack', 'status', 'made', 'size', 'sheets', 'analysts', 'prompt']
READER_PACK_PROMPT = "Read {instructions} and follow it."
# the prompt is fixed (not dropped as a text wider than 2/3 of the table) and small: the room
# the other columns leave widens it up to its whole text
READER_PACKS_WIDTHS = [None] * (len(READER_PACKS_LEGEND) - 1) + [30]


def pack_analysts(pack: dict) -> str:
    """The analysts of a pack (SCAN.analyst_packs), the most answers first: how many of its mods
    each answered, of its size"""
    return ', '.join(f"{a['analyst']} {a['answered']:,}/{pack['mods']:,}" for a in pack['answers']) or '-'
# the status of a pack, from the analysts' guess files of it: (status, the color of its text:
# None the text of the table; ui-rules 15: gray not available yet, yellow something to look at)
PACK_NOT_ANALYSED = ('not analysed', 'gray')  # no guess of its mods yet
PACK_IN_PROGRESS = ('in progress', 'yellow_bee')  # guesses of some of its mods: no analyst answered all
PACK_ANALYSED = ('analysed', None)  # an analyst answered all of it


def pack_status(pack: dict) -> tuple:
    """The status of a known-unknown pack (SCAN.analyst_packs): PACK_NOT_ANALYSED,
    PACK_IN_PROGRESS or PACK_ANALYSED"""
    if not pack['answers']:
        return PACK_NOT_ANALYSED
    return PACK_ANALYSED if any(a['answered'] >= pack['mods'] for a in pack['answers']) else PACK_IN_PROGRESS


READERS_HELP = TYPES.HelpTable('name the unknown', [
    ('puzzles, TAILs', 'the tabs: guess the custody of unknown puzzle mods, or the issuance of unknown TAIL mods'),
    ('analysts', 'an LLM or a person: the guess files in resources/puzzles/guesses, one per analyst and pack, '
                 '<analyst id>_<pack>.json, written by the analyst'),
    ('sure', 'the guesses the analyst was sure of'),
    ('pack', 'a folder of resources/puzzles/guesses/packs for an analyst: INSTRUCTIONS.md (all it needs), '
             'the sheets of unknowns, answers.json (the guess file to copy and fill)'),
    (READER_PACK_NEW, 'only the unknowns no analyst guessed yet; off: all of them'),
    ('known-unknown packs', 'the packs of the tab: still unknown, the answers are only guesses'),
    ('status', f"{PACK_NOT_ANALYSED[0]} (gray): no guess of it yet; {PACK_IN_PROGRESS[0]} (yellow): guesses of "
               f"some of its mods; {PACK_ANALYSED[0]}: an analyst answered all of it"),
    ('analysts', "of a pack: how many of its mods each analyst answered, read again every 10 s: an analyst's "
                 "file shows while it writes it"),
    ('prompt', 'what to give the analyst (an LLM) with the pack: y, then the prompt cell, copies it'),
    ('guess.py check', 'the analyst checks its guess file with it before it says it is done')])


NAME_UNKNOWN_RELOAD = 10  # s between two reads of the analysts and the packs of name the unknown


UNKNOWN_ACTIONS_LEGEND = ['puzzle', 'spend path', 'spends', 'in sample', 'last seen', 'it outputs']
UNKNOWN_ACTIONS_HELP = TYPES.HelpTable('unknown spend paths', [
    ('unknown spend path', 'spends of a puzzle that can do several things, when we have no name for what they did'),
    ('a row', 'the spends of a puzzle that output the same kinds of conditions: probably one spend path'),
    ('spends', 'all the spends of the puzzle with this spend path, the other rows with the same one included'),
    ('in sample', f'the spends of the row among the ones looked at, in up to {SCAN.UNKNOWN_ACTION_BLOCKS} blocks'),
    ('it outputs', 'without REMARK and the checks of the coin itself (ASSERT_MY_...)'),
    ('spends read', 'of the puzzles that can do several things: the service reads the old ones, the newest first; until '
                    'it ends there can be more unknown spend paths')])


def unknown_actions_rows(spends: list, groups: dict) -> tuple:
    """(rows, links) of the actions tab: a row for each group (SCAN.group_unknown_actions), enter opens the
    block of its newest spend, on the coin"""
    rows, links = [], []
    for fingerprint, key, n, last in spends:
        found = groups.get((fingerprint, key))
        name = [SCAN.CATALOG.label(fingerprint)[0] or 'unknown', f"[{SCAN.split_label(key)}]", f"{n:,}"]
        if found is None:
            rows.append(name + ['...', f"{last:,}", 'reading...'])
            links.append(None)
        looked = sum(g['spends'] for g in found or [])
        for g in found or []:
            rows.append(name + [f"{g['spends']:,} of {looked:,}", f"{g['last']:,}", ', '.join(g['conditions']) or 'nothing'])
            links.append(('block', g['last'], 'block_coins_removed', g['coin']))
    return rows, links


def unknown_actions_tab(win, screenState: ScreenState, keyboardState, main_scope: Scope, data: dict,
                        pos: UIgraph.Point, main_win_size: UIgraph.Point, tab: int):
    """The actions tab of name the unknown: the unknown actions (SCAN.UNKNOWN_ACTIONS), grouped by what the
    spends output, and under them how much was read. r reads them again"""
    job = SCAN.UNKNOWN_ACTIONS
    screenState.help_notes.append(UNKNOWN_ACTIONS_HELP)
    screenState.footer_text += "| read again=r "
    again = keyboardState.key == 'r'
    if (view_entered(data) or again) and not data.get('loading'):
        data['loading'], data['error'] = True, None

        def load():
            try:
                job.load(again)
            except Exception as e:
                logging(debug_logger, "ERROR", f"UNKNOWN ACTIONS: {e}")
                data['error'] = str(e)
            finally:
                data['loading'], data['loaded'] = False, True
        _start_screen_thread(screenState, 'the unknown actions', load)

    # the rows, made again when a puzzle was read
    made_for = (id(job.spends), job.version, id(job.groups), data.get('loading'), data.get('error'))
    if data.get('made_for') != made_for:
        data['made_for'] = made_for
        data['rows'] = unknown_actions_rows(job.spends, dict(job.groups))
    rows, links = data['rows']
    if rows:
        x = 1 + len('name the unknown') + 4
        puzzles = len({fingerprint for fingerprint, *_ in job.spends})
        for text in (f"{len(rows):,} unknown action{'' if len(rows) == 1 else 's'}", f"{puzzles:,} puzzle{'' if puzzles == 1 else 's'}"):
            if x + len(text) + 2 > main_win_size.x - 2:
                break
            x = ELEMENTS.create_tag(win, screenState, x, 1, text, 'value')
    else:
        rows, links = [[data.get('error') or ('loading...' if not data.get('loaded') else 'no unknown action in the spends read so far')]
                       + [''] * (len(UNKNOWN_ACTIONS_LEGEND) - 1)], [None]

    pos_tabs = pos + UIgraph.Point(0, 1)  # an empty line under the title (rule 7)
    pos = pos_tabs + UIgraph.Point(0, 2)
    state = [['spends read', f"{job.read:,} of {job.total:,} ({job.read / job.total:.0%})" if job.total else 'loading...']]
    if job.left:
        state.append(['job', f"looking at the spends: {job.left:,} to read..."])
    room = main_win_size.y - pos.y - 2
    state_height = len(state) + 5  # with the empty line over it
    height = max(min(len(rows) + 4, room - state_height), 5)
    ELEMENTS.create_table(win, screenState, main_scope, 'unknown_actions', ELEMENTS.TableSource(rows, links, None),
                          ELEMENTS.TableLook(UNKNOWN_ACTIONS_LEGEND, widths=[34, 26, None, None, None, 100]),
                          pos, UIgraph.Point(main_win_size.x - 2, height), keyboardState, open_link)
    link_footer(screenState, f"{main_scope.id}_unknown_actions", links)
    ELEMENTS.create_tab_titles(win, screenState, main_scope, pos_tabs, [t[0] for t in NAME_UNKNOWN_TABS], tab, main_win_size.x - 2)
    if room - height >= 6:
        tab_properties(win, screenState, keyboardState, main_scope, 'unknown_actions_state', state,
                       pos + UIgraph.Point(0, height + 1), main_win_size)


def screen_name_the_unknown(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """Name the unknown: a tab each for the unknown puzzle mods (their custody), the unknown
    TAIL mods (their issuance) and the unknown actions (unknown_actions_tab). In the first two: the analysts' guess files of it; create a pack of the
    unknowns for an LLM (a folder with INSTRUCTIONS.md, its prompt is to read it); the
    known-unknown packs of the tab, the newest first, with how much of each the analysts
    answered: an analyst writes its guess file itself (<analyst id>_<pack>.json), nothing to
    import. The message of a job is on the panel of the buttons (ui-rules 20). guess.py pack
    runs in its own process. The analysts and the packs are read again when the view opens, every NAME_UNKNOWN_RELOAD s, after a job and with r"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    data = main_scope.data
    tab = tab_from_arrows(main_scope, data, len(NAME_UNKNOWN_TABS))
    main_scope.update_2d()  # the buttons of a row side by side (rule 4)
    data['cursor_x'] = main_scope.cursor_x
    tab_title, kind, values_title, field = NAME_UNKNOWN_TABS[tab]
    noun = 'TAILs' if kind == 'tails' else 'puzzles'

    title = 'name the unknown'
    win, main_win_size, pos = screen_win(stdscr, screenState, title)
    if screenState.activeScope is main_scope:
        screenState.footer_text += "| switch page=←→ "
    if kind == 'actions':
        unknown_actions_tab(win, screenState, keyboardState, main_scope, data.setdefault('actions', {}), pos, main_win_size, tab)
        return
    screenState.help_notes.append(READERS_HELP)
    jobs = data.setdefault('jobs', {})  # the job of each tab (kind): its messages only on its panels
    job = jobs.get(kind)
    running = job is not None and not job['done']
    width = main_win_size.x - 2

    # the analysts and the packs, in a thread (rule 6): when the view opens or is back, every
    # NAME_UNKNOWN_RELOAD s (an analyst writes its answers file in a pack while the view is open),
    # after a job and with r. The old ones stay shown while they are read
    reload = view_entered(data) or time.time() - data.get('packs_time', 0) > NAME_UNKNOWN_RELOAD
    if keyboardState.key == 'r' and screenState.activeScope.mode != TYPES.ScopeMode.INSERT:
        reload = True
    for done_job in jobs.values():  # the packs again after the job of either tab
        if done_job['done'] and not done_job.get('reloaded'):
            done_job['reloaded'] = True
            reload = True
    if reload and data.get('packs_loading'):
        data['packs_again'] = True  # asked while a read runs: one more after it
    elif reload or data.get('packs_again'):
        data['packs_loading'], data['packs_again'] = True, False

        def load():
            try:
                readers, packs = SCAN.analyst_files(), SCAN.analyst_packs()
                with screenState.lock:
                    data.update(readers=readers, packs=packs)
            except Exception as e:
                logging(debug_logger, "DEBUG", f"NAME THE UNKNOWN: {e}")
                data.setdefault('packs', [])
            finally:
                data['packs_time'] = time.time()
                data['packs_loading'] = False
        _start_screen_thread(screenState, 'the analysts and their packs', load)
    all_packs = data.get('packs')
    packs = [p for p in all_packs or [] if p['kind'] == kind]
    readers = [r for r in data.get('readers') or [] if r['kind'] == kind and r['guesses']]

    # the counts of the tab in tags beside the title (rule 1)
    if all_packs is not None:
        x = 1 + len(title) + 4
        n_guesses = sum(r['guesses'] for r in readers)
        n_analysts = len({r['analyst'] for r in readers})
        for text in (f"{n_analysts:,} analyst{'' if n_analysts == 1 else 's'}",
                     f"{n_guesses:,} guess{'' if n_guesses == 1 else 'es'}",
                     f"{len(packs):,} pack{'' if len(packs) == 1 else 's'}"):
            if x + len(text) + 2 > width:
                break
            x = ELEMENTS.create_tag(win, screenState, x, 1, text, 'value')

    # the analysts of the tab, under the tab titles (rule 2)
    pos_tabs = pos + UIgraph.Point(0, 1)  # an empty line under the title (rule 7)
    pos = pos_tabs + UIgraph.Point(0, 2)
    rows = [[r['analyst'], r['model'] or '-', f"{r['guesses']:,}", f"{r['sure']:,}",
             ', '.join(f"{PUZ.value_label(field, c) or c} {n}" for c, n in
                       sorted(r['values'].items(), key=lambda cn: -cn[1])),
             ', '.join(r['reviews']) or '-', r['last'] or '-', r['file'].name] for r in readers] \
        or [[f"no guess of {noun} yet" if all_packs is not None else 'loading...']
            + [''] * (len(READERS_LEGEND) - 1)]
    legend = [values_title if c == '{values}' else c for c in READERS_LEGEND]
    # under it: an empty line, a label, the buttons (3), an empty line, a label, the packs (5 at least).
    # A low terminal (24 rows): without the empty lines and the label of the buttons
    room = main_win_size.y - pos.y - 1
    compact = room < 5 + 12
    height = max(min(len(rows) + 4, 9, room - (9 if compact else 12)), 5)
    ELEMENTS.create_tab(win, screenState, main_scope, f"readers_{kind}", rows, [r[-1] or r[0] for r in rows],
                        fresh_table_colors(rows), False, pos, UIgraph.Point(width, height), keyboardState,
                        scopeAction_nothing, True, False, legend, list(READERS_WIDTHS), no_cache=True)
    ELEMENTS.create_tab_titles(win, screenState, main_scope, pos_tabs, [t[0] for t in NAME_UNKNOWN_TABS], tab, width)
    pos += UIgraph.Point(0, height + (0 if compact else 1))

    def start_job(what: str, runs: list, new_pack: str = None):
        """runs: the argument lists of guess.py, one after the other. new_pack: the pack it makes,
        kept out of the table until it is ready, then selected"""
        job = dict(what=what, lines=[], done=False, code=None, new_pack=new_pack)
        jobs[kind] = job

        def work():
            try:
                for args in runs:
                    job['lines'].append(f"guess.py {' '.join(str(a) for a in args)}")
                    job['code'] = SCAN.run_guess_script(args, job['lines'])
                    if job['code'] != 0:
                        break
            except Exception as e:
                job['lines'].append(f"error: {e}")
                job['code'] = -1
            if job['code'] != 0:  # the whole output only in the log: the panel shows its last line
                logging(debug_logger, "DEBUG", f"NAME THE UNKNOWN: {what} failed:\n" + '\n'.join(job['lines']))
            job['done'] = True
        _start_screen_thread(screenState, 'name the unknown job', work)

    def job_message():
        """the message of the last job of this tab, None without one"""
        job = jobs.get(kind)
        if not job:
            return None
        if not job['done']:
            return f"{job['what']}..."
        # the line that says what went wrong (an error), else the last one; the folders of its paths cut
        lines = [line for line in job['lines'] if line.strip()]
        last = next((line for line in lines if line.startswith('error')), lines[-1] if lines else '')
        last = re.sub(r'\S*/', '', last.strip())
        if job['code'] == 0:
            return job.get('done_text') or f"{job['what']}: done{': ' + last if last else ''}"
        return f"{job['what']}: failed ({job['code']}){': ' + last if last else ''}"

    C_panel = screenState.colors["dark_green"]
    panel_buttons = dict(C_background=C_panel, C_button=screenState.colors["chia_green"],
                         C_text=screenState.colors["white"], C_selection=screenState.colors["gray"])
    P_panel = UIgraph.addCustomColorTuple((screenState.colors["chia_green"], C_panel), screenState.cursesColors)
    P_message = UIgraph.addCustomColorTuple((screenState.colors["white"], C_panel), screenState.cursesColors)

    def panel(at: UIgraph.Point, items: list, message: str = None) -> dict:
        """A group of buttons on a panel (rule 22), its message on it (the job its buttons start, not
        a table): beside the buttons when it fits, else on a row of the panel under them. Draws the
        panel; returns the places of the buttons by name and, as 'next', the point under it"""
        places = flow_places([w for _, w in items], at + UIgraph.Point(2, 0), at.x + width - 2)
        height = (places[-1].y - at.y) // 3 * 3 + 3
        right = max(p.x + w for p, (_, w) in zip(places, items))
        message_at = None
        if message:
            beside = places[-1].x + items[-1][1] + 3
            if beside + min(len(message), 30) <= at.x + width - 2:
                message_at = UIgraph.Point(beside, places[-1].y + 1)
            else:
                message_at = UIgraph.Point(at.x + 2, at.y + height)
                height += 2
            message = fit_text(message, at.x + width - 2 - message_at.x)
            right = max(right, message_at.x + len(message))
        panel_width = min(right + 2, at.x + width) - at.x
        for i in range(height):
            put_text(win, at + UIgraph.Point(0, i), ' ' * panel_width, P_panel)
        if message_at:
            put_text(win, message_at, message, P_message, True)
        return dict(zip([name for name, _ in items], places), next=at + UIgraph.Point(0, height + (0 if compact else 1)))

    # the packs: their buttons on a panel (rule 22), only the new ones and create pack; the message
    # of the tab's job on it, beside them (not a table)
    table_id = f"reader_packs_{kind}"
    tab_scope = screenState.scopes.get(f"{main_scope.id}_{table_id}")
    if not compact:
        table_labels(win, screenState, pos, width, None, None, f"create a pack of unknown {noun}")
        pos += UIgraph.Point(0, 1)
    items = [(name, len(name) + 9) for name in (READER_PACK_NEW, 'create pack')]  # as drawn
    place = panel(pos, items, job_message())
    new_button = ELEMENTS.create_button(win, screenState, main_scope, READER_PACK_NEW, place[READER_PACK_NEW],
                                        custom_scope_function=ScopeActions.press_enter, button_type='boolean',
                                        **panel_buttons)
    if new_button.data.pop('pressed_enter', False):
        data['only_new'] = not data.get('only_new', True)
    only_new = bool(data.get('only_new', True))
    new_button.bool = only_new
    create_button = ELEMENTS.create_button(win, screenState, main_scope, 'create pack', place['create pack'],
                                           custom_scope_function=ScopeActions.press_enter, button_type='execution',
                                           **panel_buttons)
    if create_button.data.pop('pressed_enter', False) and not running:
        name = SCAN.next_pack_name(datetime.now().date().isoformat(), kind)
        start_job(f"creating {name}", [['pack', '--name', name] + (['--tails'] if kind == 'tails' else [])
                                       + (['--new'] if only_new else [])], new_pack=name)
        jobs[kind]['done_text'] = f"{name} is ready: give its prompt to an analyst"
    pos = place['next']

    # the known-unknown packs of the tab, the newest first: the pack a job makes only once it is
    # ready, then selected. The analysts write their guess files themselves: a pack shows how much
    # of it each one answered (read again every NAME_UNKNOWN_RELOAD s)
    job = jobs.get(kind)
    if job and job.get('new_pack') and not job['done']:
        packs = [p for p in packs if p['name'] != job['new_pack']]  # still being written
    elif job and job.get('new_pack') and all_packs is not None and tab_scope is not None:
        names = [p['name'] for p in packs]
        if job['new_pack'] in names:
            tab_scope.cursor = names.index(job['new_pack'])
            job['new_pack'] = None
    rows = [[p['name'], pack_status(p)[0], p['made'], f"{p['mods']:,}", f"{len(p['sheets']):,}", pack_analysts(p),
             READER_PACK_PROMPT.format(instructions=p['instructions']) if p.get('instructions') else '-']
            for p in packs]
    keys = [p['name'] for p in packs]
    colors = fresh_table_colors(rows)
    for row_colors, p in zip(colors, packs):
        color = pack_status(p)[1]
        row_colors[1] = screenState.colors[color] if color else None
    if not packs:
        rows = [[f"no pack of {noun} yet: create pack writes one in resources/puzzles/guesses/packs"
                 if all_packs is not None else 'loading...'] + [''] * (len(READER_PACKS_LEGEND) - 1)]
        keys = ['-']
        colors = fresh_table_colors(rows)
    height = max(min(len(rows) + 4, 10), 5)
    table_labels(win, screenState, pos, width, None, None, 'known-unknown packs')
    pos += UIgraph.Point(0, 1)
    ELEMENTS.create_tab(win, screenState, main_scope, table_id, rows, keys, colors, False,
                        pos, UIgraph.Point(width, height), keyboardState, scopeAction_nothing, True, False,
                        READER_PACKS_LEGEND, READER_PACKS_WIDTHS, no_cache=True)


# the classification screen: read only, what the catalog and the recognition are made of, a tab
# each (docs/classification.md). The lists come from catalog/overrides/taxonomy_overrides.json
PUZZLE_LISTS = {'families': 'family', 'puzzle types': 'puzzle_type', 'custodies': 'custody',
                'issuances': 'issuance', 'projects': 'project'}
CLASSIFICATION_PAGES = ['flow', 'fields', *PUZZLE_LISTS, 'spend paths']
# from a puzzle seen on chain to its label (docs/classification.md, "the whole flow"):
# [part, step, what it does, who runs it, when]; the part only on the first row of its steps
CLASSIFICATION_FLOW = [
    ['catalog', '1. build the catalog',
     "every compiled build of every source, by puzzle hash, plus overrides (layer fields, subtype, reveals, spend path rules)",
     'PUZZLECATALOGiller.py', 'by hand, when a source has new code'],
    ['chain scan', '2. scan the chain',
     "each spend's puzzle peeled into layers -> layered_puzzle_fingerprint (what the coin is, independent of its solution)",
     'full scan, live scanner, mempool', 'always'],
    ['', '2.1 split spend paths',
     "for puzzles with a 'reveals' layer (1_of_n, m_of_n, revocation) or spend_path_overrides rules, read each spend's solution to record its spend path",
     'full scan, live scanner', 'always (old blocks backfilled by the service)'],
    ['', '3. refingerprint',
     "recompute fingerprints from each puzzle's example reveal and merge duplicates",
     'the service', 'when the catalog changed'],
    ['recognition', '4. tree index',
     "puzzle trees, unknown mods, and the catalog code they share",
     'tree_index job', 'after 3, or new unknown mods'],
    ['naming', '5. classify and name',
     "combine layer fields + overrides into family, puzzle type, custody, project, held by, asset and label; layer 'subtype' ( · 1 of n, · v2r) is appended here",
     'screens + puzzle_cache job', 'when shown / cached'],
    ['overrides', '6. human or LLM overrides',
     "name layers (puzzle_overrides), puzzles (layered_puzzle_overrides), and spend paths (spend_path_overrides); only a person sets checked -> verified",
     'a person or an LLM (never checked)', 'by hand'],
    ['', '6.1 hints',
     "where layers say little: spend output, code match, custody recognizer, LLM analysts",
     'behaviour.py, tree index, guess.py', 'never saved as verified: hints only'],
]
CLASSIFICATION_FIELDS_LIST = {'family': 'family', 'puzzle type': 'puzzle_type', 'custody': 'custody',
                              'project': 'project'}
def classification_list_rows(field: str, seen: dict) -> list:
    """The values of a list, read only: label, id, description (role, sources for a project),
    catalog entries, puzzles seen (seen: value -> count, {} while the puzzles are classified)"""
    entries_by_id = PUZ.field_entries(field)
    rows = []
    for v in PUZ.field_values(field):
        e = entries_by_id.get(v) or {}
        row = [e.get('label', v), v, e.get('description', '')]
        if field == 'project':
            row += [e.get('role', 'app'), ', '.join(e.get('sources', []))]
        row += [f"{PUZ.value_uses(field, v):,}", f"{seen[v]:,}" if v in seen else ('-' if not seen else '0'),
                'code' if v in PUZ.CODE_VALUES.get(field, ()) else '']
        rows.append(row)
    return rows


CLASSIFICATION_SPEND_PATHS = [
    [TYPES.TableSection('what spend paths are'), '', ''],
    ['definition',
     'one puzzle can be spent in several ways depending on its solution (e.g. a pool swap vs add liquidity, a '
     'vault key vs recovery); a spend path says which way a spend took',
     'shown in [...] in white'],
    ['vs puzzle / subtype',
     'the puzzle and its subtype are fixed when the coin is created; the spend path is chosen later in the '
     'solution, so spends of the same puzzle take different spend paths',
     'subtype: static · spend path: per spend'],
    ['where shown',
     'white sub-rows under multi-path puzzles in all puzzles, the SPEND PATHS tab in puzzle detail, spend '
     'bundles, and name the unknown',
     'all puzzles, puzzle detail, spend bundles'],
    [TYPES.TableSection('how they are detected'), '', ''],
    ['1. reveals layer',
     'a layer marked "reveals" in puzzle_overrides.json (1_of_n, m_of_n, revocation) tells the scanner to '
     'extract and verify the hidden inner puzzle from the solution',
     'p2_1_of_n, mips 1_of_n / m_of_n, revocation'],
    ['2. spend path rules',
     'rules in spend_path_overrides.json match a puzzle\'s layers plus a program hash found in its solution '
     'to name a contract spend path',
     'Forge, Circuit, Julia DID'],
    ['3. auto match',
     'when a puzzle has spend path rules, no rule matches, and the solution holds a known catalog puzzle '
     '(>= 32 bytes, not ignored), it is labeled automatically',
     '[<catalog name> (auto)]'],
    ['when it runs',
     'recorded live on every block and during the full scan; when rules change, the service backfills old '
     'blocks (newest first)',
     'services -> PUZZLES'],
    [TYPES.TableSection('labels you can see'), '', ''],
    ['[<name>]',
     'a named spend path from a rule or known revealed puzzle; multiple paths in one spend join with +',
     '[swap], [clawback claim], [collect fees + swap]'],
    ['[revoked: ...] / [normal: ...]',
     'a revocable CAT spent via its revocation layer, either revoked by the issuer or spent normally',
     "[normal: owner's direct spend]"],
    ['[<name> (auto)]',
     'unconfigured spend path whose solution contained a known catalog puzzle',
     '[forge_swap (auto)]'],
    ['[?<8 hex>]',
     'a revealed puzzle whose mod hash is not in the catalog yet',
     '[?58006121]'],
    ['[no known action]',
     'a spend of a multi-path puzzle that matched no rule and revealed no known catalog puzzle',
     'reviewed in name the unknown -> SPEND PATHS'],
    ['[unreadable]',
     'the solution could not be parsed or failed Merkle proof / hash verification',
     'SPEND PATHS tab'],
    ['not yet scanned',
     'spends from older blocks still waiting for the service to backfill spend paths',
     'SPEND PATHS tab'],
]


def selected_classification_row(rows: list, cursor: int):
    """The selected non-section row for the detail box under a classification table"""
    if not rows:
        return None
    n = cursor % len(rows)
    for _ in range(len(rows)):
        if not isinstance(rows[n][0], TYPES.TableSection):
            return rows[n]
        n = (n + 1) % len(rows)
    return None


def draw_wrapped_detail(win, pos: UIgraph.Point, max_y: int, max_x: int, title: str, text: str, extra: str, P_text):
    """Show the full text of the selected row under a table, word-wrapped cleanly inside [pos.y, max_y)"""
    width = max(max_x - pos.x - 2, 10)
    if pos.y >= max_y:
        return
    put_text(win, pos, fit_text(title, width), P_text, bold=True)
    y = pos.y + 1
    for line in textwrap.wrap(text or '', width):
        if y >= max_y:
            return
        put_text(win, UIgraph.Point(pos.x, y), line, P_text)
        y += 1
    if extra and y < max_y:
        for line in textwrap.wrap(f"example / screen: {extra}", width):
            if y >= max_y:
                return
            put_text(win, UIgraph.Point(pos.x, y), line, P_text)
            y += 1


def screen_puzzle_classification(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """Reference on how puzzles are classified and recognized, read only, a tab each: the flow from
    the catalog to the label, the fields (including subtype, reveals, and spend paths), the taxonomy
    lists (taxonomy_overrides.json), and how spend paths work"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    data = main_scope.data
    tab = tab_from_arrows(main_scope, data, len(CLASSIFICATION_PAGES))
    main_scope.update_2d()
    data['cursor_x'] = main_scope.cursor_x

    title = 'classification'
    win, main_win_size, pos = screen_win(stdscr, screenState, title)
    entries, _ = SCAN.CATALOG.snapshot()
    x = 1 + len(title) + 4
    for text in (f"{len(CONF.KNOWN_PUZZLES):,} catalog puzzles", f"{len(entries):,} puzzles seen"):
        if x + len(text) + 2 > main_win_size.x - 2:
            break
        x = ELEMENTS.create_tag(win, screenState, x, 1, text, 'value')
    pos += UIgraph.Point(0, 1)

    page = CLASSIFICATION_PAGES[tab]
    if screenState.activeScope is main_scope:
        screenState.footer_text += "| switch page=←→ "
    screenState.help_notes.append("copy: press y on any row to view or copy its full text")
    table_pos = pos + UIgraph.Point(0, 2)
    height = lambda rows: max(min(len(rows) + 4, main_win_size.y - table_pos.y - 2), 5)
    size = lambda rows: UIgraph.Point(main_win_size.x - 2, height(rows))

    def table(name, rows, legend, widths, at=table_pos, max_h=None):
        h = height(rows) if max_h is None else max(min(len(rows) + 4, max_h), 5)
        return ELEMENTS.create_table(win, screenState, main_scope, name,
                                     ELEMENTS.TableSource(rows, [str(n) for n in range(len(rows))], None),
                                     ELEMENTS.TableLook(legend, widths=widths), at,
                                     UIgraph.Point(main_win_size.x - 2, h), keyboardState,
                                     scopeAction_nothing, no_cache=True), h

    match page:
        case 'flow':
            table('classification_flow', CLASSIFICATION_FLOW,
                  ['part', 'step', 'what it does', 'who runs it', 'when'],
                  widths_between([11, 20, 34, 18, 18], [12, 22, 74, 28, 34], 180, main_win_size.x))
        case 'fields':
            rows = [[keyword, meaning, f"{len(PUZ.field_values(CLASSIFICATION_FIELDS_LIST[keyword])):,} values"
                     if keyword in CLASSIFICATION_FIELDS_LIST else 'code only']
                    for keyword, meaning in CLASSIFICATION_FIELDS.rows]
            rows.append(['status', 'how sure: verified (checked by a person), recognized (known layers), unknown',
                         f"{len(PUZZLE_STATUSES):,} values"])
            rows.append(['subtype', 'static label on a puzzle mod ( · 1 of n, · pool member, · v2r) appended to the '
                                    'auto name so similar mods do not collide; display only, never from the solution',
                         'puzzle_overrides.json'])
            rows.append(['reveals', 'marks a layer (1_of_n, m_of_n, revocation) whose solution reveals a hidden '
                                    'inner puzzle; tells the scanner to extract spend paths from its solutions',
                         'puzzle_overrides.json'])
            rows.append(['spend paths', 'which branch or contract path one spend took, read from its solution '
                                        '(see the SPEND PATHS tab)', 'spend_path_overrides.json'])
            table('classification_fields', rows, ['field', 'what it says', 'where / list'],
                  widths_between([12, 42, 18], [14, 96, 30], 180, main_win_size.x))
        case 'spend paths':
            space = main_win_size.y - table_pos.y - 2
            detail_reserve = 6 if space >= 12 else 0
            tab_scope, tab_h = table('classification_spend_paths', CLASSIFICATION_SPEND_PATHS,
                                     ['topic', 'explanation', 'example / screen'],
                                     widths_between([18, 38, 18], [28, 94, 42], 180, main_win_size.x),
                                     max_h=space - detail_reserve if detail_reserve else space)
            if detail_reserve:
                row = selected_classification_row(CLASSIFICATION_SPEND_PATHS, tab_scope.cursor)
                if row is not None:
                    draw_wrapped_detail(win, table_pos + UIgraph.Point(0, tab_h + 2), main_win_size.y - 1,
                                        main_win_size.x, row[0], row[1], row[2], screenState.colorPairs["body"])
        case _:
            field = PUZZLE_LISTS[page]
            # the puzzles seen of each value: classified in a thread the first time (the loading line)
            classes = SCAN.CATALOG.classifications_ready(entries, screenState.running_threads, screenState.lock)
            seen = {}
            for c in (classes or {}).values():
                if field not in c:  # issuance: a value of the catalog, not of a puzzle seen
                    continue
                for v in (set((c['project'][0] or '').split(' + ')) if field == 'project' else {c[field][0]}):
                    seen[v] = seen.get(v, 0) + 1
            legend = ['label', 'id', 'description'] + (['role', 'sources'] if field == 'project' else []) + \
                     ['catalog entries', 'puzzles seen', 'used by']
            widths = [24, None, 60] + ([None, 40] if field == 'project' else []) + [None, None, None]
            table(f"classification_{field}", classification_list_rows(field, seen), legend, widths)

    # the tabs, after the page: the ▀ under the selected one is the top border of the table (rule 2)
    ELEMENTS.create_tab_titles(win, screenState, main_scope, pos, [f" {p.upper()} " for p in CLASSIFICATION_PAGES],
                               tab, main_win_size.x - 4)


# EXPLORING: UI tests (internal/ui-tests.md): the lists, to edit them (rule 11)
NEW_LIST_VALUE = '(new)'


def screen_puzzle_lists(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """The lists that classify the puzzles, one view each, to edit them. EXPLORING: UI tests
    (internal/ui-tests.md): in the main menu as 'lists test', the puzzles menu has the read-only
    classification screen"""
    submenu(stdscr, keyboardState, screenState, fullNodeState,
            [(name, lambda *args, field=field, **kwargs: screen_puzzle_list(field, *args, **kwargs))
             for name, field in PUZZLE_LISTS.items()])


LIST_EDIT_ACTIONS = ('save', 'cancel')


def press_list_row(scope: Scope, screenState: ScreenState, *args):
    """enter on a row of a list table: the screen reads data['pressed'] (modify or delete it)"""
    scope.data['pressed'] = True
    return scope


def list_value_lock(field: str, value: str, seen: int):
    """Why the value can not be deleted, None if it can"""
    if value == NEW_LIST_VALUE:
        return "it is not saved yet"
    if value in PUZ.CODE_VALUES.get(field, ()):
        return "the code uses it"
    uses = PUZ.value_uses(field, value)
    if uses:
        return f"{uses:,} catalog entries use it" if uses > 1 else "a catalog entry uses it"
    if seen:
        return f"{seen:,} puzzles seen are classified with it" if seen > 1 else "a puzzle seen is classified with it"
    if value not in PUZ.field_entries(field):
        return "it is a source of the catalog, not a value of the list"
    return None


def screen_puzzle_list(field: str, stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """A list of taxonomy_overrides.json: the new value and delete buttons, the values in a table, a
    strip under it (what happens, save / cancel of an edit). Enter on a row opens it in the
    table (an empty line above and below it): ←→ choose a cell (a frame on it), enter edits it,
    ↓ goes to save / cancel, esc cancels. delete goes into the table with a red selection: enter
    on a row asks to delete it. A value used by the code, the catalog or the puzzles seen can
    not be deleted (gray)"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update_2d()
    data = main_scope.data
    title = next(name for name, f in PUZZLE_LISTS.items() if f == field)

    win, main_win_size, pos = screen_win(stdscr, screenState, title)

    entries_by_id = PUZ.field_entries(field)
    values = PUZ.field_values(field)  # projects: also the ones only named by the sources
    entries, _ = SCAN.CATALOG.snapshot()
    # the puzzles seen of each value (and so if it can be deleted): the table waits for them
    classes = SCAN.CATALOG.classifications_ready(entries, screenState.running_threads, screenState.lock)
    working = None if classes is not None else \
        f"classifying the puzzles: {SCAN.CATALOG.classifications_progress():,} of {len(entries):,}"
    if working:
        put_text(win, UIgraph.Point(main_win_size.x - len(working) - 3, 2), working,
                 screenState.colorPairs["body"], bold=True)
        values = []
        data['edit'] = None
    seen = {}
    for c in (classes or {}).values():
        if field == 'project':
            for p in set((c['project'][0] or '').split(' + ')):
                seen[p] = seen.get(p, 0) + 1
        else:
            seen[c[field][0]] = seen.get(c[field][0], 0) + 1

    cells = ['label', 'description'] + (['role', 'sources'] if field == 'project' else [])
    legend = cells + ['catalog entries', 'puzzles seen', 'used by']
    column_widths = [24, 60] + ([10, 40] if field == 'project' else []) + [None, None, None]

    def cell_texts(v):
        e = {} if v == NEW_LIST_VALUE else (entries_by_id.get(v) or {})
        return {'label': e.get('label', '' if v == NEW_LIST_VALUE else v), 'description': e.get('description', ''),
                'role': e.get('role', 'app'), 'sources': ', '.join(e.get('sources', []))}

    # the scopes: the new value and delete buttons and the table, elements of the screen; the
    # edit of a row, a child of the table: esc goes back to it
    tab_name = f'list_{field}'
    if f"{main_scope.id}_{tab_name}" not in screenState.scopes:
        scope = Scope(f"{main_scope.id}_{tab_name}", main_scope.screen, screenState)
        scope.parent_scope = scope.main_scope = main_scope
        scope.exec = ScopeActions.activate_scope
        scope.exec_own = press_list_row
        scope.base_point = pos + UIgraph.Point(0, 3)
        main_scope.sub_scopes[scope.name] = scope
    tab_scope = screenState.scopes[f"{main_scope.id}_{tab_name}"]
    edit_scope = ELEMENTS.action_strip_scope(screenState, tab_scope, 'edit')
    # enter runs its own action, never a sub scope (the cell prompt is one)
    edit_scope.sub_scope_selected = None
    banner_scope = ELEMENTS.confirm_banner_scope(screenState, main_scope, 'delete_value_banner')
    typing_scope = screenState.scopes.get(f"{edit_scope.id}_cell")

    edit = data.get('edit')  # {'value': id or NEW_LIST_VALUE, 'draft': {cell: text}, 'typing': cell or None}
    active = screenState.activeScope
    if edit and active not in (edit_scope, typing_scope) and active.parent_scope is not typing_scope:
        # esc out of the edit: nothing is saved
        data['edit'] = edit = None
    if data.get('delete_mode') and active is not tab_scope and banner_scope not in (active, active.parent_scope):
        data['delete_mode'] = False  # esc out of the table, or the banner closed
    delete_mode = data.get('delete_mode', False)

    def message(text, error=False):
        data['list_message'], data['list_error'] = text, error

    def current_value():
        if edit:
            return edit['value']
        n = len(values) + (1 if edit and edit['value'] == NEW_LIST_VALUE else 0)
        if not n:
            return None
        return NEW_LIST_VALUE if tab_scope.cursor % n == len(values) else values[tab_scope.cursor % n]

    # enter on a row: open it for an edit, or (delete mode) ask to delete it
    current = current_value()
    if tab_scope.data.pop('pressed', False) and current is not None and not edit:
        message('')
        if not delete_mode:
            data['edit'] = edit = dict(value=current, draft=cell_texts(current), typing=None)
            edit_scope.cursor, edit_scope.cursor_x = 0, 0
            screenState.activeScope = edit_scope
        elif (lock := list_value_lock(field, current, seen.get(current, 0))):
            message(f"can not delete it: {lock}", True)
        else:
            data['delete_value'] = current
            banner_scope.cursor_x = 1  # cancel is selected when the banner opens
            screenState.activeScope = banner_scope

    # the buttons above the table: new value (a new row at the end of the table, in edit),
    # delete (into the table, enter deletes the row)
    new_button = ELEMENTS.create_button(win, screenState, main_scope, 'new value', pos,
                                        custom_scope_function=ScopeActions.press_enter, button_type='execution')
    delete_button = ELEMENTS.create_button(win, screenState, main_scope, 'delete',
                                           pos + UIgraph.Point(len('new value') + 9 + 2, 0),
                                           custom_scope_function=ScopeActions.press_enter, button_type='execution')
    pos += UIgraph.Point(0, 3)
    if new_button.data.pop('pressed_enter', False) and not working:
        message('')
        data['edit'] = edit = dict(value=NEW_LIST_VALUE, draft=cell_texts(NEW_LIST_VALUE), typing='label')
        edit_scope.cursor, edit_scope.cursor_x = 0, 0
        screenState.activeScope = edit_scope
    if delete_button.data.pop('pressed_enter', False) and not working:
        message('')
        data['delete_mode'] = delete_mode = True
        main_scope.select_sub_scope_2d(tab_scope)  # the table is the selected element: its frame
        main_scope.update_2d()
        screenState.activeScope = tab_scope

    # the edit: row 0 the cells of the row, row 1 save / cancel in the strip
    if edit:
        if typing_scope is not None and typing_scope.data.pop('pressed_enter', False):
            edit['draft'][edit['typing']] = typing_scope.data['prompt']
            edit['typing'] = edit['typing_open'] = None
            if edit['value'] == NEW_LIST_VALUE:
                # a new value is filled cell after cell: the next one (a role is not typed: the
                # frame goes on it), after the last one save
                if edit_scope.cursor_x + 1 < len(cells):
                    edit_scope.cursor_x += 1
                    if cells[edit_scope.cursor_x] != 'role':
                        edit['typing'] = cells[edit_scope.cursor_x]
                else:
                    edit_scope.cursor = 1
        elif edit['typing'] and edit.get('typing_open') and screenState.activeScope is edit_scope:
            edit['typing'] = edit['typing_open'] = None  # esc in the cell: its new text is not kept
        edit_scope.cursor %= 2
        if edit.get('row') != edit_scope.cursor:
            # the strip starts at save, the cells at the cell left there
            edit['row'], edit['cell'] = edit_scope.cursor, edit_scope.cursor_x if edit_scope.cursor == 1 else edit.get('cell', 0)
            edit_scope.cursor_x = 0 if edit_scope.cursor == 1 else edit['cell']
        n = len(cells) if edit_scope.cursor == 0 else len(LIST_EDIT_ACTIONS)
        edit_scope.cursor_x = max(0, min(edit_scope.cursor_x, n - 1))
        if edit_scope.data.pop('pressed', False):
            if edit_scope.cursor == 0:
                cell = cells[edit_scope.cursor_x]
                if cell == 'role':
                    roles = list(PUZ.PROJECT_ROLES)
                    edit['draft']['role'] = roles[(roles.index(edit['draft']['role']) + 1) % len(roles)]
                else:
                    edit['typing'] = cell
            elif LIST_EDIT_ACTIONS[edit_scope.cursor_x] == 'cancel':
                data['edit'] = edit = None
                screenState.activeScope = tab_scope
            else:
                d = edit['draft']
                sources = [x.strip() for x in d['sources'].split(',') if x.strip()] if field == 'project' else None
                try:
                    value = PUZ.save_list_value(field, None if edit['value'] == NEW_LIST_VALUE else edit['value'],
                                                d['label'], d['description'],
                                                d['role'] if field == 'project' else None, sources)
                    message(f"saved in taxonomy_overrides.json: {PUZ.value_label(field, value)}")
                    data['edit'] = edit = None
                    entries_by_id, values = PUZ.field_entries(field), PUZ.field_values(field)
                    if value in values:
                        data['edit_was_open'] = values.index(value)
                    screenState.activeScope = tab_scope
                except ValueError as e:
                    message(f"not saved: {e}", True)

    if not edit and 'edit_was_open' in data:
        # the edit closed: the cursor back on the row (the empty line above it is gone)
        tab_scope.cursor = data.pop('edit_was_open')

    # a message is about the row it was given on
    current = current_value()
    if data.get('message_row') != current:
        data['message_row'] = current
        message('')

    rows, keys = [], []
    for v in values + ([NEW_LIST_VALUE] if edit and edit['value'] == NEW_LIST_VALUE else []):
        texts = dict(cell_texts(v), **(edit['draft'] if edit and edit['value'] == v else {}))
        row = [texts[c] for c in cells] + \
              ['' if v == NEW_LIST_VALUE else f"{PUZ.value_uses(field, v):,}",
               '' if v == NEW_LIST_VALUE else f"{seen.get(v, 0):,}",
               'code' if v in PUZ.CODE_VALUES.get(field, ()) else '']
        if edit and edit['value'] == v:
            # the row in edit opens: an empty line above and below it, the cursor on it
            empty = [''] * len(row)
            rows += [empty, row, empty]
            keys += [None, v, None]
            tab_scope.cursor = len(rows) - 2
        else:
            rows.append(row)
            keys.append(v)
    if edit:
        data['edit_was_open'] = values.index(edit['value']) if edit['value'] in values else max(0, len(values) - 1)

    # the table leaves 2 lines: its selection line and the strip
    tab_pos = pos
    tab_size = UIgraph.Point(main_win_size.x - 2, max(6, min(len(rows) + 4, main_win_size.y - pos.y - 4)))
    colors = fresh_table_colors(rows)
    background_like = None
    if edit:
        # the opened row on the background of its empty lines (the other one: the rows
        # alternate), the columns it can not change gray
        open_idx = tab_scope.cursor
        background_like = {open_idx: open_idx + 1}
        for j in range(len(cells), len(legend)):
            colors[open_idx][j] = screenState.colors["gray"]
    if delete_mode:
        # the rows that can not be deleted are gray
        for i, v in enumerate(keys):
            if v is not None and list_value_lock(field, v, seen.get(v, 0)):
                colors[i] = [screenState.colors["gray"]] * len(legend)
    if tab_scope.data.get('rows_shape') != (working is None, len(rows)):
        # the columns are sized on the rows: again when they arrive (empty while classifying)
        tab_scope.data['rows_shape'] = (working is None, len(rows))
        tab_scope.data['column_sizes'] = tab_scope.data['cached_data_table'] = None
    ELEMENTS.create_tab(win, screenState, main_scope, tab_name, rows, keys, colors,
                        False, tab_pos, tab_size, keyboardState, press_list_row, True, False,
                        legend, column_widths, no_cache=True, background_like=background_like,
                        P_frame=screenState.colorPairs["error"] if delete_mode else None,
                        P_row_select=screenState.colorPairs["error_white"] if delete_mode else None)

    # the opened row: its cells are text fields (the color of the prompts), a frame
    # on the selected one, the text field of create_prompt while it is edited
    x_starts = (tab_scope.data.get('column_sizes') or (None, None, None))[1]
    line = 3 + tab_scope.cursor - tab_scope.data.get('idx_first_element', 0)  # 3: the legend
    row_y = tab_pos.y + line
    if edit and x_starts and len(x_starts) >= len(cells) and tab_pos.y + 3 <= row_y < tab_pos.y + tab_size.y:
        soft_row = line % 2 == 1  # the rows alternate from the soft background (before the inversion)
        C_row = screenState.colors["tab_dark" if soft_row else "tab_soft"]
        # the cells that can be changed: the text field of the prompts (not typed in: green on dark green)
        P_cell = screenState.colorPairs["text_field"]

        # the opened row is wider than the table's columns: each column 2 more (grow) and moved
        # 1 + grow * its index to the right, less if the last column would go past the right edge
        n_cols = len(x_starts)
        row_texts = [str(t) for t in rows[tab_scope.cursor]] if tab_scope.cursor < len(rows) else [''] * n_cols
        table_end = tab_size.x - 2  # the last column of the table before its scroll bar
        room = table_end - (x_starts[-1] + len(row_texts[-1]) + 1)
        grow = max(0, min(2, (room - 1) // max(1, n_cols - 1)))

        def cell_box(c):
            x = tab_pos.x + x_starts[c] + 1 + grow * c
            end = tab_pos.x + (x_starts[c + 1] + 1 + grow * (c + 1) if c + 1 < n_cols else table_end)
            return UIgraph.Point(x, row_y), max(4, end - x - 2)

        # the row drawn again with the wider columns: the background, the columns that can not
        # be changed in gray, then the fields
        P_row = UIgraph.addCustomColorTuple((screenState.colors["chia_green"], C_row), screenState.cursesColors)
        P_row_gray = UIgraph.addCustomColorTuple((screenState.colors["gray"], C_row), screenState.cursesColors)
        ELEMENTS.create_text(win, UIgraph.Point(tab_pos.x, row_y), ' ' * (table_end + 1), P_row)
        for c in range(len(cells), min(n_cols, len(row_texts))):
            cell_pos, width = cell_box(c)
            ELEMENTS.create_text(win, cell_pos, ' ' + row_texts[c][:width - 1], P_row_gray)

        for c, cell in enumerate(cells):
            if cell == edit['typing'] and edit_scope.cursor == 0 and c == edit_scope.cursor_x:
                continue  # create_prompt draws it
            cell_pos, width = cell_box(c)
            text = edit['draft'][cell]
            text = text if len(text) < width else text[:width - 4] + '...'
            ELEMENTS.create_text(win, cell_pos, ' ' + text.ljust(width - 1), P_cell, True)
        if edit_scope.cursor == 0 and edit_scope.cursor_x < len(cells):
            cell_pos, width = cell_box(edit_scope.cursor_x)
            if edit['typing']:
                # the text field of the other prompts (e.g. the search of the full node view): it
                # is drawn as selected (only for this frame: enter on the edit is not sent to it)
                typing_scope = screenState.scopes.get(f"{edit_scope.id}_cell")
                edit_scope.sub_scope_selected = typing_scope
                typing_scope = ELEMENTS.create_prompt(win, screenState, keyboardState, edit_scope, 'cell',
                                                      cell_pos + UIgraph.Point(1, 0), '', width - 1, P_cell,
                                                      False, False, custom_scope_function=ScopeActions.press_enter)
                edit_scope.sub_scope_selected = typing_scope
                # the column before the field (the text of the other cells starts after a space)
                win.addstr(cell_pos.y, cell_pos.x, ' ',
                           curses.color_pair(screenState.colorPairs["text_field"]) | curses.A_REVERSE)
                typing_scope.main_scope = main_scope  # create_prompt makes its parent the main scope
                if screenState.activeScope is not typing_scope:
                    typing_scope.data['prompt'] = edit['draft'][edit['typing']]
                    typing_scope.data['cursor'] = len(typing_scope.data['prompt'])
                    typing_scope.mode = TYPES.ScopeMode.INSERT  # the next key is already text
                    screenState.activeScope = typing_scope
                    edit['typing_open'] = True
            ELEMENTS.draw_cell_frame(win, screenState, cell_pos, width, bool(edit['typing']), C_row)

    # the strip under the table
    strip_pos = tab_pos + UIgraph.Point(0, tab_size.y + 1)
    active = screenState.activeScope
    info, info_error = data.get('list_message') or '', data.get('list_error', False)
    if edit:
        selected = edit_scope.cursor_x if active is edit_scope and edit_scope.cursor == 1 else None
        if not info:
            what = 'new value' if edit['value'] == NEW_LIST_VALUE else 'modify'
            info = f"{what}: {edit['draft']['label'] or '(no label yet)'}"
        ELEMENTS.create_action_strip(win, screenState, strip_pos, tab_size.x, LIST_EDIT_ACTIONS, selected,
                                     info=info, info_error=info_error)
        if active is edit_scope:
            if edit_scope.cursor == 0:
                screenState.footer_text += "| next role=enter " if cells[edit_scope.cursor_x] == 'role' \
                    else "| edit cell=enter "
                screenState.footer_text += "| save=↓ "
            screenState.footer_text += "| cancel=esc "
        elif active is typing_scope:
            screenState.footer_text += "| keep=enter | undo=esc "
    else:
        if delete_mode and not info and current is not None:
            label = PUZ.value_label(field, current)
            lock = list_value_lock(field, current, seen.get(current, 0))
            info = f"{label}: can not be deleted, {lock}" if lock else f"{label}: not used, it can be deleted"
        ELEMENTS.create_action_strip(win, screenState, strip_pos, tab_size.x, (), info=info, info_error=info_error)
        if active is tab_scope:
            screenState.footer_text += "| delete=enter | stop deleting=esc " if delete_mode else "| modify=enter "

    value = data.get('delete_value')
    if value is not None:
        lines = [f"Delete \"{PUZ.value_label(field, value)}\" from the {title}?",
                 "It is removed from catalog/overrides/taxonomy_overrides.json: no code, catalog entry or puzzle seen uses it."]
        if ELEMENTS.create_confirm_banner(win, screenState, main_scope, 'delete_value_banner', lines, 'delete it'):
            try:
                label = PUZ.value_label(field, value)
                PUZ.delete_list_value(field, value)
                message(f"deleted: {label}")
                values = PUZ.field_values(field)
                tab_scope.cursor = min(tab_scope.cursor, max(0, len(values) - 1))
                data['message_row'] = values[tab_scope.cursor] if values else None
            except ValueError as e:
                message(f"not deleted: {e}", True)
            data['delete_value'] = None
            screenState.activeScope = main_scope


PUZZLE_DETAIL_TITLE = 'puzzle detail'
PUZZLE_DETAIL_PAGES = ['structure', 'tree', 'spends', 'example spend']
PUZZLE_REVEALED_PAGE = 'spend paths'  # after them, only for a puzzle split by its solutions (SCAN.splits_puzzle)


def screen_puzzle_detail(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """One layered puzzle fingerprint: what it is on the title row, and a page for each tab
    (PUZZLE_DETAIL_PAGES, ←→ on the screen): the layers, the tree, the spends, the example
    spend run"""

    height = screenState.screen_size.y
    width = screenState.screen_size.x

    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    # ←→ switch the page (cursor_x), ↑↓ go through the elements of the page
    main_scope.update()

    win = createFullSubWin(stdscr, screenState, height, width)
    win.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))
    main_win_size = UIgraph.Point(win.getmaxyx()[1], win.getmaxyx()[0])

    C_background = screenState.colors["background"]
    P_text = screenState.colorPairs["body"]
    P_title = screenState.colorPairs["xch"]

    layered_puzzle_fingerprint = main_scope.data['layered_puzzle_fingerprint']
    entry = SCAN.CATALOG.get(layered_puzzle_fingerprint)
    if entry is None:
        # the counts were deleted (scan everything) since the view was opened
        put_text(win, UIgraph.Point(1, 1), "this puzzle is not in the catalog any more: go back (esc)", P_text)
        return
    c = entry.classification()
    puzzle_detail_load(screenState, main_scope, entry)

    ##### title, and what the puzzle is on its row (rule 1)
    pos = UIgraph.Point(1, 1)
    ELEMENTS.create_text_double_space(win, screenState, pos, PUZZLE_DETAIL_TITLE, P_title, C_background,
                                      3, True, inv_color=False)
    values = ' · '.join(PUZ.value_label(field, c[field][0]) or '-'
                        for field in ('family', 'puzzle_type', 'custody', 'project'))
    if c.get('held_by', (None,))[0]:
        values += f" · held by {PUZ.value_label('held_by', c['held_by'][0])}"
    put_text(win, pos + UIgraph.Point(len(PUZZLE_DETAIL_TITLE) + 4, 1), f"{c['label']} | {c['status']} | {values}", P_text)
    pos += UIgraph.Point(0, 4)

    pages = PUZZLE_DETAIL_PAGES + [PUZZLE_REVEALED_PAGE] * SCAN.splits_puzzle(layered_puzzle_fingerprint)
    page = pages[main_scope.cursor_x % len(pages)]
    pos_tab_title = pos
    if screenState.activeScope is main_scope:
        screenState.footer_text += "| switch page=←→ "
    tabs_w = tabs_width(f" {name.upper()} " for name in pages)
    match page:
        case 'structure':
            puzzle_detail_layers(win, screenState, keyboardState, main_scope, entry, pos + UIgraph.Point(0, 2), main_win_size)
        case 'tree':
            puzzle_detail_tree(win, screenState, keyboardState, main_scope, entry, pos + UIgraph.Point(0, 2), main_win_size)
        case 'spends':
            puzzle_detail_spends(win, screenState, keyboardState, main_scope, entry, c, pos, main_win_size,
                                 pos.x + tabs_w + HEAT_TOP_GAP)
        case 'example spend':
            puzzle_detail_example(win, screenState, keyboardState, main_scope, entry, pos + UIgraph.Point(0, 2), main_win_size)
        case 'spend paths':
            puzzle_detail_revealed(win, screenState, keyboardState, main_scope, entry, pos + UIgraph.Point(0, 2), main_win_size)

    ##### the tabs, after the page: the ▀ under the selected one is the top border of the table (rule 2)
    P_tab_title = screenState.colorPairs["title"]
    P_tab_soft = screenState.colorPairs["tab_soft"]
    pos = pos_tab_title
    for name in pages:
        text = f" {name.upper()} "
        selected = name == page
        P_used = P_title if selected else P_tab_title
        ELEMENTS.create_text_double_space(win, screenState, pos, text, P_used, C_background, 3, True)
        underline_pos = pos + UIgraph.Point(0, 2)
        if selected:
            ELEMENTS.create_text(win, underline_pos, u'▀' * (len(text) + 2), P_tab_soft, True)
        else:
            ELEMENTS.create_text(win, underline_pos, ' ' * (len(text) + 2), P_used, True)
        pos += UIgraph.Point(len(text) + 2, 0)

    # run copy/paste action or other pending stuffs (the copy banner of a table)
    if len(screenState.pending_action) > 0:
        for i, fn in screenState.pending_action:
            fn()
        screenState.pending_action = []


def field_pairs_table(win, screenState: ScreenState, keyboardState, main_scope: Scope, name: str,
                      left: list, right: list, legend: list, pos: UIgraph.Point, max_y: int) -> int:
    """A table of two field / value pairs a row ([field, value] rows on the left and on the
    right), the right pair from the middle; it scrolls when it is taller than max_y - pos.y.
    y copies a value of the selected row. Return its height"""
    rows = [(left[n] if n < len(left) else ['', '']) + (right[n] if n < len(right) else ['', ''])
            for n in range(max(len(left), len(right)))] or [['', '', '', '']]
    size = UIgraph.Point(win.getmaxyx()[1] - 2, min(len(rows) + 4, max(max_y - pos.y, 6)))
    # two field columns of 13, the values share the rest (the separators and the frame take 44).
    # create_tab shrinks a column to its text and gives the space left to all the columns: the
    # formatters pad the left value and the right field, so the right pair starts at the middle
    # (a formatter changes only the width, y copies the value without the spaces)
    left_width = max((size.x - 44) // 2, 10)
    right_width = max(size.x - 44 - left_width, 10)
    # the right value is padded too: short values would leave space to the other columns
    ELEMENTS.create_tab(win, screenState, main_scope, name, rows,
                        [str(n) for n in range(len(rows))], fresh_table_colors(rows), False,
                        pos, size, keyboardState, scopeAction_nothing, True, False, legend,
                        column_widths=[13, left_width, 13, right_width],
                        formatters=[None, lambda v: v.ljust(left_width), lambda v: v.ljust(13),
                                    lambda v: v.ljust(right_width)],
                        no_cache=True)
    return size.y


PUZZLE_SPENDS_STYLE = None  # count_style('spends'), made when the screen is first drawn


def puzzle_spends_series(fingerprint: str, first_seen: float):
    """The exact per-block spends of a fingerprint for the heat map: loaded from the zstd-compressed
    spend_series cache in DB_PUZZLE_CACHE (plus any newer live tail blocks) when available"""
    start = (first_seen // SCAN.DAY) * SCAN.DAY if first_seen else 0
    cached = SCAN.cached_spend_series(fingerprint)
    if cached is not None:
        times, sums, up_to_height = cached
        conn = SCAN.CATALOG.connection()
        try:
            tail_rows = conn.execute(
                "SELECT t.timestamp, b.spends FROM puzzles p JOIN puzzle_spends_blocks b ON b.puzzle_id = p.id "
                "JOIN block_times t ON t.height = b.height WHERE p.layered_puzzle_fingerprint = ? AND b.height > ?",
                (fingerprint, up_to_height)).fetchall()
        finally:
            conn.close()
        return HEAT.CountSeries.from_arrays(times, sums, tail_rows, start)
    conn = SCAN.CATALOG.connection()
    try:
        pairs = conn.execute(
            "SELECT t.timestamp, b.spends FROM puzzles p JOIN puzzle_spends_blocks b ON b.puzzle_id = p.id "
            "JOIN block_times t ON t.height = b.height WHERE p.layered_puzzle_fingerprint = ?",
            (fingerprint,)).fetchall()
    finally:
        conn.close()
    # before the first spend there is nothing to count: no data
    return HEAT.CountSeries(pairs, start)


def puzzle_detail_spends(win, screenState: ScreenState, keyboardState, main_scope: Scope, entry, c: dict,
                         pos: UIgraph.Point, main_win_size: UIgraph.Point, top_left: int):
    """The spends page: the spends in time (a heat map right under the tabs, rule 10), then the
    counts and the behaviour of its spends"""
    global PUZZLE_SPENDS_STYLE
    P_text = screenState.colorPairs["body"]
    P_error = screenState.colorPairs["error"]
    data = main_scope.data

    left = [['spent', f"{entry.seen_count:,} times"],
            ['first seen in', entry.source],
            ['first seen', UTILS.timestamp_to_date(entry.first_seen)],
            ['last seen', UTILS.timestamp_to_date(entry.last_seen)]]
    if entry.first_height is not None:
        left.append(['heights', f"{entry.first_height:,}-{entry.last_height:,}"])
    left += [['example coin', f"0x{entry.example_coin_id}"],
             ['example spend', f"at height {entry.example_height:,}" if entry.example_height else 'seen in the mempool'],
             ['fingerprint', entry.layered_puzzle_fingerprint]]
    right = behaviour_rows(entry.layered_puzzle_fingerprint, c['custody'][0])
    table_rows = max(len(left), len(right)) + 4

    # the graph gets the rows the table does not need, at least GRAPH_MIN; the table scrolls
    GRAPH_MIN = 8
    graph_top = pos.y + 3  # the tab titles, then the half line
    space = main_win_size.y - graph_top - 2  # the footer, and the line between the two
    table_h = min(table_rows, max(space - GRAPH_MIN - 1, 6))
    graph_h = space - table_h - 1

    if graph_h >= 4:
        # the half line under the tabs goes on to the right end of the graph, which starts right under it
        put_text(win, UIgraph.Point(pos.x, graph_top - 1), '▀' * (main_win_size.x - 2), screenState.colorPairs["tab_dark_bg"])
        graph_pos = UIgraph.Point(pos.x, graph_top)
        series = data['spends_series']
        if series is not None:
            if PUZZLE_SPENDS_STYLE is None:
                PUZZLE_SPENDS_STYLE = count_style('spends')
            view = data.setdefault('spends_view', HEAT.HeatmapView(HEAT.SCALE_INDEX['24h']))
            ELEMENTS.create_time_heatmap(win, screenState, keyboardState, main_scope, "puzzle_spends_graph",
                                         graph_pos, UIgraph.Point(main_win_size.x - 2, graph_h),
                                         series, view, PUZZLE_SPENDS_STYLE, top_left=top_left)
        elif data['spends_error']:
            put_text(win, graph_pos + UIgraph.Point(0, 1), f"the spends were not read: {data['spends_error']}", P_error, bold=True)
        else:
            put_text(win, graph_pos + UIgraph.Point(0, 1), "reading the spends...", P_text, bold=True)
        table_pos = UIgraph.Point(pos.x, graph_top + graph_h + 1)
    else:
        table_pos = UIgraph.Point(pos.x, pos.y + 2)  # no room for the graph: the table under the tabs
    field_pairs_table(win, screenState, keyboardState, main_scope, "puzzle_spends_info", left, right,
                      ['spends', '', 'spend output', ''], table_pos, main_win_size.y - 2)


def revealed_table(revealed: list, spends: int) -> list:
    """The rows of the spend paths page (SCAN.revealed_rows): what the solutions revealed, the spends, their
    share, the heights and the hashes; last, the spends not yet scanned for revealed puzzles"""
    rows = [[f"[{label}]", f"{n:,}", f"{n / max(spends, 1):.1%}", f"{first:,}", f"{last:,}", ', '.join(hashes)]
            for label, n, first, last, hashes in revealed]
    left = spends - sum(r[1] for r in revealed)
    if left > 0:
        rows.append(['not yet scanned', f"{left:,}", f"{left / max(spends, 1):.1%}", '', '', ''])
    return rows


def puzzle_detail_revealed(win, screenState: ScreenState, keyboardState, main_scope: Scope, entry,
                           pos: UIgraph.Point, main_win_size: UIgraph.Point):
    """The spend paths page: the spends by the puzzle their solution revealed"""
    revealed = main_scope.data['revealed']
    if revealed is None:
        put_text(win, pos + UIgraph.Point(0, 1), "reading the revealed puzzles...", screenState.colorPairs["body"], bold=True)
        return
    rows = revealed_table(revealed, entry.seen_count) or [['no spend yet'] + [''] * 5]
    legend = ['spend path', 'spends', 'share', 'first height', 'last height', 'revealed puzzle']
    if not PUZ.hides_puzzle(entry.layered_puzzle_fingerprint):  # solution actions: their ids say no more than their names
        legend, rows = legend[:-1], [row[:-1] for row in rows]
    ELEMENTS.create_table(win, screenState, main_scope, "puzzle_revealed",
                          ELEMENTS.TableSource(rows, [str(n) for n in range(len(rows))], fresh_table_colors(rows)),
                          ELEMENTS.TableLook(legend, widths=[40] + [None] * (len(legend) - 1)), pos,
                          UIgraph.Point(main_win_size.x - 2, max(main_win_size.y - pos.y - 2, 6)), keyboardState,
                          scopeAction_nothing)


def whole_value(win, pos: UIgraph.Point, name: str, detail: str, value: str, P_text):
    """The selected row of a table whole, under it: its name, its detail, its value on the lines left"""
    max_x, max_y = win.getmaxyx()[1], win.getmaxyx()[0] - 1
    width = max(max_x - pos.x - 3, 10)
    if pos.y < max_y:
        put_text(win, pos, f"{name} ({len(value):,} chars):", P_text, bold=True)
    pos += UIgraph.Point(0, 1)
    for text in (detail, value):
        for i in range(0, len(text), width):
            if pos.y >= max_y:
                return
            put_text(win, pos, text[i:i + width], P_text)
            pos += UIgraph.Point(0, 1)


EXAMPLE_SPEND_MAX_COST = 11_000_000_000  # a block


def example_spend_job(coin_id: str, height: int) -> dict:
    """The example spend, from the node (run it in a thread): the coin, its solution and the
    conditions the puzzle outputs with it: [(opcode name, [args: bytes, or the clvm text of a list])]"""
    out = RPC.call_rpc_node('get_puzzle_and_solution', coin_id=coin_id, height=height)
    if not out:
        return {'error': 'the node did not answer (is it running?)'}
    puzzle = PyProgram.fromhex(out['puzzle_reveal'].removeprefix('0x'))
    solution = PyProgram.fromhex(out['solution'].removeprefix('0x'))
    cost, result = puzzle.run_with_cost(EXAMPLE_SPEND_MAX_COST, solution)
    conditions = []
    for condition in result.as_iter():
        items = list(condition.as_iter())
        if not items or items[0].atom is None:
            continue
        opcode = int.from_bytes(items[0].atom, 'big')
        try:
            name = PUZ.get_opcode_name(opcode)
        except ValueError:
            name = f"opcode {opcode}"
        conditions.append((name, [bytes(a.atom) if a.atom is not None else PUZ.disassemble_puzzle(bytes(a))
                                  for a in items[1:]]))
    asset_id = PUZ.outer_facts(puzzle).get('asset_id')
    ticker = cat_name = None
    if asset_id:
        cats = CATNAME.load_cat_names()
        ticker = (CATNAME.cat_name(asset_id, cats) or {}).get('ticker') or 'CAT'
        cat_name = CATNAME.display_names(cats).get(asset_id) or 'no name'
    # only text, bytes and numbers leave the thread: a Program (a chia_rs LazyNode) can not be used
    # in another thread, the app panics
    return {'coin': out['coin'], 'solution': PUZ.disassemble_puzzle(bytes(solution)),
            'solution_hex': out['solution'].removeprefix('0x'), 'cost': int(cost), 'conditions': conditions,
            'ticker': ticker, 'asset_id': asset_id, 'cat_name': cat_name}


# the groups of the example spend, in the order of the table, and in each the conditions with what
# they say in plain words
SPEND_GROUPS = {
    'coins': {'CREATE_COIN': 'creates', 'RESERVE_FEE': 'fee'},
    'signatures': {name: 'signed by' for name in (
        'AGG_SIG_ME', 'AGG_SIG_UNSAFE', 'AGG_SIG_PARENT', 'AGG_SIG_PUZZLE', 'AGG_SIG_AMOUNT', 'AGG_SIG_PUZZLE_AMOUNT',
        'AGG_SIG_PARENT_AMOUNT', 'AGG_SIG_PARENT_PUZZLE')},
    'requires': {
        'ASSERT_COIN_ANNOUNCEMENT': 'coin announcement', 'ASSERT_PUZZLE_ANNOUNCEMENT': 'puzzle announcement',
        'RECEIVE_MESSAGE': 'message received', 'ASSERT_CONCURRENT_SPEND': 'coin spent with it',
        'ASSERT_CONCURRENT_PUZZLE': 'puzzle spent with it',
        'ASSERT_SECONDS_ABSOLUTE': 'not before', 'ASSERT_HEIGHT_ABSOLUTE': 'not before height',
        'ASSERT_SECONDS_RELATIVE': 'coin at least old', 'ASSERT_HEIGHT_RELATIVE': 'coin at least old',
        'ASSERT_BEFORE_SECONDS_ABSOLUTE': 'only before', 'ASSERT_BEFORE_HEIGHT_ABSOLUTE': 'only before height',
        'ASSERT_BEFORE_SECONDS_RELATIVE': 'coin younger than', 'ASSERT_BEFORE_HEIGHT_RELATIVE': 'coin younger than',
        'ASSERT_MY_COIN_ID': "this coin's id", 'ASSERT_MY_PARENT_ID': "this coin's parent",
        'ASSERT_MY_PUZZLEHASH': "this coin's puzzle hash", 'ASSERT_MY_AMOUNT': "this coin's amount",
        'ASSERT_MY_BIRTH_SECONDS': "this coin's birth", 'ASSERT_MY_BIRTH_HEIGHT': "this coin's birth height",
        'ASSERT_EPHEMERAL': 'coin created in the same block'},
    'announces': {'CREATE_COIN_ANNOUNCEMENT': 'from the coin', 'CREATE_PUZZLE_ANNOUNCEMENT': 'from the puzzle',
                          'SEND_MESSAGE': 'message sent'},
    'other': {'REMARK': 'remark'},  # and the opcodes with no words here
}


def spend_amount(mojos: int, ticker: str = None) -> str:
    """The exact amount of a coin: of a CAT with its ticker, else in XCH, or in mojos (ω) below 0.001 XCH"""
    if ticker:
        return f"{cat_amount(mojos)} {ticker}"
    return f"{UTILS.xch_amount(mojos)} XCH" if mojos >= CONF.XCH_MOJO // 1000 else f"{mojos:_} \u03C9"


def example_condition_row(name: str, args: list, what: str, ticker: str, puzzle_hash: str) -> list:
    """The row of a condition: [what, value, detail]"""
    texts = [PUZ.condition_arg_text(a) for a in args]
    number = int.from_bytes(args[0], 'big', signed=True) if args and isinstance(args[0], bytes) and len(args[0]) <= 8 else None
    if name == 'CREATE_COIN' and len(args) >= 2 and isinstance(args[0], bytes) and len(args[0]) == 32 \
            and isinstance(args[1], bytes):
        again = 'same address, it continues: ' if args[0].hex() == puzzle_hash else ''
        detail = [again + PUZ.puzzle_hash_to_address(args[0])]
        # the first memo, when it is 32 bytes, is the hint; for a CAT it goes first: the address people
        # know, the one of the coin has the CAT layer in it
        hint = re.match(r'\(0x([0-9a-f]{64})(?: (.*))?\)$', texts[2], re.S) if len(texts) > 2 else None
        if hint:
            text = f"hint {PUZ.puzzle_hash_to_address(bytes.fromhex(hint[1]))}"
            detail = [text, f"coin at {detail[0]}"] if ticker else detail + [text]
            memos = [hint[2]] * bool(hint[2]) + texts[3:]
        else:
            memos = texts[2:]
        if memos:
            detail.append(f"memos {' '.join(memos)}")
        return [what, spend_amount(int.from_bytes(args[1], 'big', signed=True), ticker), ' | '.join(detail)]
    if name == 'RESERVE_FEE' and number is not None:
        return [what, spend_amount(number), name]  # always XCH
    if name == 'ASSERT_MY_AMOUNT' and number is not None:
        return [what, spend_amount(number, ticker), name]
    if number is not None and 'SECONDS' in name:
        if 'RELATIVE' in name:
            return [what, f"{number:,} seconds", name]
        try:
            return [what, UTILS.timestamp_to_date(number), f"{name} {number}"]
        except (ValueError, OverflowError, OSError):
            return [what, str(number), name]
    if number is not None and name.endswith('HEIGHT_RELATIVE'):
        return [what, f"{number:,} {'block' if number == 1 else 'blocks'}", name]
    if name.startswith('AGG_SIG') and len(texts) >= 2:
        return [what, texts[0], f"{name}, message {' '.join(texts[1:])}"]
    if name in ('SEND_MESSAGE', 'RECEIVE_MESSAGE') and len(texts) >= 2:
        return [what, texts[1], ' '.join([f"{name}, mode {texts[0]}"] + texts[2:])]
    return [what, ' '.join(texts), name]


def example_spend_rows(spend: dict, coin_id: str, height: int) -> list:
    """The rows of the example spend page, [what, value, detail]: what the spend does, a section
    for each group of SPEND_GROUPS that has something, then the raw data"""
    coin, ticker = spend['coin'], spend['ticker']
    puzzle_hash = coin['puzzle_hash'].removeprefix('0x')
    address = PUZ.puzzle_hash_to_address(bytes.fromhex(puzzle_hash))
    groups = {group: [] for group in SPEND_GROUPS}
    groups['coins'].append(['spent coin', spend_amount(coin['amount'], ticker), address])
    for name, args in spend['conditions']:
        group = next((g for g, names in SPEND_GROUPS.items() if name in names), 'other')
        what = SPEND_GROUPS[group].get(name, name.lower())
        groups[group].append(example_condition_row(name, args, what, ticker, puzzle_hash))
    # in the order of SPEND_GROUPS, the ones of a kind as the puzzle gives them
    for group, names in SPEND_GROUPS.items():
        order = ['spent coin', *dict.fromkeys(names.values())]
        groups[group].sort(key=lambda row: order.index(row[0]) if row[0] in order else len(order))
    groups['raw data'] = [
        ['coin', f"0x{coin_id.removeprefix('0x')}", f"{coin['amount']:,} {'mojo' if coin['amount'] == 1 else 'mojos'}"],
        ['parent', coin['parent_coin_info'], ''],
        ['puzzle hash', f"0x{puzzle_hash}", ''],
        ['spent at height', f"{height:,}", ''],
        ['cost', f"{spend['cost']:,}", f"{len(spend['conditions']):,} conditions"],
        ['solution', spend['solution'], ''],
        ['solution hex', spend['solution_hex'], '']]
    if spend.get('asset_id'):
        groups['raw data'].insert(3, ['asset id', spend['asset_id'], spend['cat_name']])
    rows = []
    for group, group_rows in groups.items():
        if group_rows:
            rows += ([[TYPES.TableSection(), '', '']] if rows else []) + [[TYPES.TableSection(group), '', '']] + group_rows
    return rows


# EXPLORING: tree system (internal/tree-system.md)
def puzzle_detail_tree(win, screenState: ScreenState, keyboardState, main_scope: Scope, entry,
                       pos: UIgraph.Point, main_win_size: UIgraph.Point):
    """The tree page: the layer tree (PUZ "Trees"), a row a layer with its position and, for an
    unknown layer, the catalog puzzles its code is shared with; under it, when a layer is unknown, the
    known puzzles with the closest tree (enter opens one) (SCAN.tree_view, the index in the puzzles DB)"""
    P_text = screenState.colorPairs["body"]
    P_error = screenState.colorPairs["error"]
    data = main_scope.data
    if not entry.example_puzzle_reveal:
        put_text(win, pos + UIgraph.Point(0, 1), "no puzzle reveal for this puzzle: no tree", P_text, bold=True)
        return
    view = data['tree_view']
    if view is None:
        put_text(win, pos + UIgraph.Point(0, 1), "building the tree...", P_text, bold=True)
        return
    if 'failed' in view:
        put_text(win, pos + UIgraph.Point(0, 1), f"the tree was not built: {view['failed']}", P_error, bold=True)
        return

    max_y = main_win_size.y - 2
    if pos.y + 6 > max_y:
        return  # no room for the table
    rows = [[str(n), '  ' * row['depth'] + ('└ ' if row['depth'] else '') + row['name'], row['role'],
             'known' if row['known'] else 'unknown', row['code'] or ('-' if row['known'] else 'no code match'),
             row['label']]
            for n, row in enumerate(view['rows'])]
    if view['error']:  # the index was not read
        rows.append(['', 'error', '', '', view['error'], ''])
    nearest, space = view['nearest'], max_y - pos.y
    if nearest is not None and space >= 14:
        space = max(space - (max(len(nearest), 1) + 5), space // 2)  # room for the closest puzzles
    size = UIgraph.Point(main_win_size.x - 2, max(min(len(rows) + 4, space), 6))
    # the layer and the code columns share what the others leave (with the separators)
    free = size.x - 3 - 30 - 7 - 10 - 26
    layer_width = max(free * 45 // 100, 14)
    code_width = max(free - layer_width, 12)
    ELEMENTS.create_tab(win, screenState, main_scope, "puzzle_tree_nodes", rows,
                        [str(n) for n in range(len(rows))], fresh_table_colors(rows), False,
                        pos, size, keyboardState, scopeAction_nothing, True, False,
                        ['#', 'layer', 'where', 'catalog', 'code shared with', 'hash'],
                        column_widths=[None, layer_width, 30, 7, code_width, 10], no_cache=True)

    pos += UIgraph.Point(0, size.y + 1)
    if nearest is None or pos.y + 6 > max_y:
        return
    rows = [[near['label'], str(near['edits']), ', '.join(near['missing']) or '-', ', '.join(near['added']) or '-',
             f"{near['spends']:,}"] for near in nearest]
    keys = [near['fingerprint'] for near in nearest]
    if not rows:
        rows, keys = [['no known puzzle has a tree like this one', '', '', '', '']], [None]
    ELEMENTS.create_table(win, screenState, main_scope, "puzzle_tree_nearest",
                          ELEMENTS.TableSource(rows, keys, None),
                          ELEMENTS.TableLook(['closest puzzle', 'edits', 'only in this one', 'only in the closest', 'spends']),
                          pos, UIgraph.Point(main_win_size.x - 2, min(len(rows) + 4, max_y - pos.y)), keyboardState,
                          scopeAction_open_puzzle)


def puzzle_detail_example(win, screenState: ScreenState, keyboardState, main_scope: Scope, entry,
                          pos: UIgraph.Point, main_win_size: UIgraph.Point):
    """The example spend page: the example coin spent on chain, with its solution, run: the
    conditions it outputs (the delegated puzzle of a standard coin is in the solution)"""
    P_text = screenState.colorPairs["body"]
    P_error = screenState.colorPairs["error"]
    data = main_scope.data
    if not entry.example_height:
        put_text(win, pos + UIgraph.Point(0, 1), "the example was seen in the mempool, it is not spent on chain yet", P_text, bold=True)
        return
    spend = data['example_spend']
    if spend is None:
        put_text(win, pos + UIgraph.Point(0, 1), "asking the node for the example spend...", P_text, bold=True)
        return
    if 'error' in spend:
        put_text(win, pos + UIgraph.Point(0, 1), f"the example spend was not read: {spend['error']}", P_error, bold=True)
        return

    if 'rows' not in spend:
        spend['rows'] = example_spend_rows(spend, entry.example_coin_id, entry.example_height)
    rows = spend['rows']
    # under the table the selected row whole, 6 lines when there is room for them
    space = main_win_size.y - pos.y - 2
    height = min(len(rows) + 4, max(space - 7, 8), space)
    if height < 5:
        return
    widths = [24, max((main_win_size.x - 2 - 24) * 45 // 100, 12)]
    tab_scope = ELEMENTS.create_table(win, screenState, main_scope, "puzzle_example_spend",
                                      ELEMENTS.TableSource(rows, [str(n) for n in range(len(rows))], None),
                                      ELEMENTS.TableLook(['what', 'value', 'detail'],
                                                         widths=widths + [last_column_width(main_win_size, widths)]),
                                      pos, UIgraph.Point(main_win_size.x - 2, height), keyboardState, None)
    n = tab_scope.cursor % len(rows)
    what, value, detail = rows[n + 1 if isinstance(rows[n][0], TYPES.TableSection) else n]  # a title: the row under it
    whole_value(win, pos + UIgraph.Point(0, height + 1), what, detail, value, P_text)


def puzzle_arg_meanings(node: dict, cat_names: dict, chain_lookup: dict) -> list:
    """(type, meaning) of each curried arg of a layer (PUZ.describe_curried_arg)"""
    out = []
    for n in range(len(node['args'])):
        meaning = ('', '')
        if n < len(node.get('arg_hex', [])):
            try:
                meaning = PUZ.describe_curried_arg(PyProgram.fromhex(node['arg_hex'][n]), cat_names, chain_lookup)
            except Exception as e:
                logging(debug_logger, "DEBUG", f"PUZZLE DETAIL arg {n} not described: {e}")
        out.append(meaning)
    return out


def puzzle_detail_load(screenState: ScreenState, main_scope: Scope, entry):
    """Read what the pages of the puzzle detail show, all when the screen opens, each part in its
    thread, once (rule 6). A key of data is None until its part is read"""
    data = main_scope.data
    if 'nodes' in data:
        return
    data.update(nodes=None, clvm=None, cat_names={}, chain_lookup={}, spends_series=None, spends_error=None,
                tree_view=None, example_spend=None, revealed=None)

    def load_revealed():
        conn = SCAN.CATALOG.connection()
        try:
            data['revealed'] = SCAN.revealed_rows(conn, entry.layered_puzzle_fingerprint)
        finally:
            conn.close()
    if SCAN.splits_puzzle(entry.layered_puzzle_fingerprint):
        _start_screen_thread(screenState, "revealed puzzles", load_revealed)
    reveal = bytes(entry.example_puzzle_reveal or b'')

    def load_layers():
        nodes, chain_lookup, cat_names = [], {}, {}
        try:
            nodes = PUZ.unroll_puzzle_to_nodes(PyProgram.from_bytes(reveal))
            cat_names = CATNAME.display_names()
        except Exception as e:
            logging(debug_logger, "DEBUG", f"PUZZLE DETAIL unroll error: {e}")
            UTILS.logging_traceback('PUZZLE DETAIL')
        # the 32 byte args that are not a known puzzle or CAT: look them up on chain, once (a coin
        # id, a puzzle hash with coins, a hint). None while it runs, '' if not found
        for node in nodes:
            for arg_hex in node.get('arg_hex', []):
                try:
                    for h in PUZ.unknown_hashes_in_arg(PyProgram.fromhex(arg_hex), cat_names):
                        chain_lookup[h] = None
                except Exception as e:
                    logging(debug_logger, "DEBUG", f"PUZZLE DETAIL arg not read: {e}")
        # nodes last: the page is drawn when it is there
        data.update(cat_names=cat_names, chain_lookup=chain_lookup)
        data['nodes'] = nodes

        def lookup_hashes():
            for h in list(chain_lookup):
                # the user left the screen (not for one opened from it): opened again, it is a new scope
                scope = screenState.activeScope
                while scope is not None and scope.main_scope is not main_scope:
                    scope = scope.parent_scope
                if scope is None:
                    return
                try:
                    chain_lookup[h] = PUZ.chain_lookup_hash(h)
                except Exception as e:
                    logging(debug_logger, "DEBUG", f"PUZZLE DETAIL chain lookup of {h} failed: {e}")
                    chain_lookup[h] = ''
        if chain_lookup:
            _start_screen_thread(screenState, "puzzle args on chain", lookup_hashes)

    def load_clvm():
        try:
            data['clvm'] = PUZ.disassemble_puzzle(reveal)
        except Exception as e:
            logging(debug_logger, "DEBUG", f"PUZZLE DETAIL clvm: {e}")
            data['clvm'] = f"not read: {e}"

    def load_tree():
        try:
            data['tree_view'] = SCAN.tree_view(entry.example_puzzle_reveal)
        except Exception as e:
            logging(debug_logger, "DEBUG", f"PUZZLE DETAIL tree: {e}")
            data['tree_view'] = {'failed': str(e)}

    def load_spends():
        try:
            data['spends_series'] = puzzle_spends_series(entry.layered_puzzle_fingerprint, entry.first_seen)
        except Exception as e:
            logging(debug_logger, "DEBUG", f"PUZZLE DETAIL spends not read: {e}")
            data['spends_error'] = str(e)

    def load_example():
        try:
            data['example_spend'] = example_spend_job(entry.example_coin_id, entry.example_height)
        except Exception as e:
            logging(debug_logger, "DEBUG", f"PUZZLE DETAIL example spend: {e}")
            data['example_spend'] = {'error': str(e)}

    if reveal:
        _start_screen_thread(screenState, "puzzle layers", load_layers)
        _start_screen_thread(screenState, "puzzle clvm", load_clvm)
        _start_screen_thread(screenState, "puzzle tree", load_tree)
    else:
        data.update(nodes=[], clvm='')
    _start_screen_thread(screenState, "puzzle spends", load_spends)
    if entry.example_height:
        _start_screen_thread(screenState, "puzzle example spend", load_example)


def puzzle_detail_layers(win, screenState: ScreenState, keyboardState, main_scope: Scope, entry,
                         pos: UIgraph.Point, main_win_size: UIgraph.Point):
    """The layers of the puzzle detail screen, from pos: the uncurried puzzle and the data of
    the selected layer"""
    P_text = screenState.colorPairs["body"]

    ##### layers: the puzzle uncurried
    data = main_scope.data
    nodes = data['nodes']
    if nodes is None:
        put_text(win, pos + UIgraph.Point(0, 1), "reading the layers...", P_text, bold=True)
        return

    # a table that does not fit is not drawn (a short terminal): its title, its 6 rows and the
    # frame under it; curses can not make a window past the screen
    def fits(y):
        return y + 1 + 6 + 1 <= main_win_size.y - 1
    if not fits(pos.y):
        return

    legend = ['level', 'curried', 'puzzle', 'mod hash', 'curried args']
    rows = []
    keys = []
    for n, node in enumerate(nodes):
        args = ', '.join(fit_text(arg, 30) for arg in node['args'])
        rows.append([node['level'], 'yes' if node['is_curried'] else 'no', node['puzz_name'], node['hash'], args])
        keys.append(str(n))

    space_left = main_win_size.y - pos.y - 1
    tab_size = UIgraph.Point(main_win_size.x - 2, min(len(rows) + 5, max(space_left // 3, 6)))
    tab_scope = ELEMENTS.create_tab(win,
                                    screenState,
                                    main_scope,
                                    "puzzle_layers",
                                    rows,
                                    keys,
                                    fresh_table_colors(rows),
                                    False,
                                    pos,
                                    tab_size,
                                    keyboardState,
                                    scopeAction_to_table("puzzle_layer_data"),
                                    True,
                                    False,
                                    legend)
    pos += UIgraph.Point(0, tab_size.y + 1)

    ##### selected layer: its data in a tab, select a row and press y to copy a value
    # (ctrl-c can not be used to copy, see the comment on yank in KEYBOARDtiller)
    if not nodes:
        return
    node = nodes[tab_scope.cursor % len(nodes)]
    reveal = bytes(entry.example_puzzle_reveal or b'')
    chain_lookup = data['chain_lookup']

    # what each arg is: again only when a lookup of the chain ended (the hash of a long arg is slow)
    answers = sum(found is not None for found in chain_lookup.values())
    meanings = data.setdefault('arg_meanings', {})
    n_node = tab_scope.cursor % len(nodes)
    if meanings.get(n_node, (None,))[0] != answers:
        meanings[n_node] = (answers, puzzle_arg_meanings(node, data['cat_names'], chain_lookup))

    # columns: field, type, meaning, value
    puzzle_hash = node.get('puzzle_hash') or ''
    data_rows = [
        ['path', '', '', node['path'] or ''],
        ['puzzle', '', '', node['puzz_name'] or ''],
        ['mod hash', 'hash 32', node['puzz_name'] or '', node['hash'] or ''],
        # for the STD layer inside a CAT or an NFT, this is the owner's address
        ['puzzle hash', 'hash 32',
         f"address: {PUZ.puzzle_hash_to_address(bytes.fromhex(puzzle_hash))}" if puzzle_hash else '',
         puzzle_hash],
    ]
    for n, arg in enumerate(node['args']):
        arg_type, meaning = meanings[n_node][1][n]
        data_rows.append([f"arg {n}", arg_type, meaning, arg])
    data_rows.append(['mod clvm', '', '', node['disassembly'] or ''])
    data_rows.append(['whole puzzle hex', '', '', reveal.hex()])
    data_rows.append(['whole puzzle clvm', '', '', data['clvm'] or 'reading...'])
    data_keys = [str(n) for n in range(len(data_rows))]

    if not fits(pos.y):
        return
    put_text(win, pos, f"level {node['level']}: {node['puzz_name']}", P_text, bold=True)
    pos += UIgraph.Point(0,1)
    space_left = main_win_size.y - pos.y - 1
    data_tab_size = UIgraph.Point(main_win_size.x - 2, min(len(data_rows) + 5, max(space_left // 2, 6)))
    # the value takes the width left (create_tab drops the columns that do not fit, from
    # the rows it gets: it gets a copy, the rows are used again below)
    value_width = max(data_tab_size.x - 102, 10)
    # no frame cache (the chain lookups change rows in the middle): new column sizes when
    # the rows change (another layer, a lookup done) or the screen is resized
    data_tab_name = f"{main_scope.id}_puzzle_layer_data"
    if data_tab_name in screenState.scopes and (screenState.screen_resized or
                                                main_scope.data.get('data_rows_shown') != data_rows):
        screenState.scopes[data_tab_name].data['column_sizes'] = None
    main_scope.data['data_rows_shown'] = data_rows
    data_scope = ELEMENTS.create_tab(win,
                                     screenState,
                                     main_scope,
                                     "puzzle_layer_data",
                                     [list(row) for row in data_rows],
                                     data_keys,
                                     fresh_table_colors(data_rows),
                                     False,
                                     pos,
                                     data_tab_size,
                                     keyboardState,
                                     scopeAction_nothing,
                                     True,
                                     False,
                                     ['field', 'type', 'meaning', 'value'],
                                     column_widths=[18, 14, 50, value_width],
                                     no_cache=True)
    pos += UIgraph.Point(0, data_tab_size.y + 1)

    ##### the whole value of the selected row
    field, arg_type, meaning, value = data_rows[data_scope.cursor % len(data_rows)]
    whole_value(win, pos, field, f"{arg_type} | {meaning}" if meaning else '', value, P_text)


REORG_VIEWS = ['forks', 'depth', 'by depth']
HEAT_TOP_GAP = 2  # the columns between the tabs and the texts of a heat map on their row


def reorg_tab_text(name: str, forks) -> str:
    count = f" ({len(forks)})" if name in ('forks', 'by depth') else ''
    return f" {name.upper()}{count} "


REORG_REFRESH = 30  # sec between two scans of the last blocks
REORG_SCALE = '6h'  # column scale when a heat map opens: a month of forks in ~120 columns
REORG_TABLE_LEGEND = ['time', 'ago', 'fork at height', 'depth', 'orphaned blocks', 'orphaned tip']
REORG_TABLE_WIDTHS = [None, None, None, None, None, 70]

REORG_FORK_RAMP = HEAT.ramp_from_seed(COLORS.HEAT_FORK_SEED, 7, COLORS.RGB['background'])
REORG_FORK_STYLE = HEAT.HeatmapStyle(
    REORG_FORK_RAMP,
    zero=COLORS.HEAT_ZERO,
    count_name='forks',
    names=[(COLORS.HEAT_ZERO, 'no fork'), (REORG_FORK_RAMP[len(REORG_FORK_RAMP) // 2], '½ busiest'),
           (REORG_FORK_RAMP[-1], 'busiest {max}')])
# depth 1 is the common fork, so the colors are on a fixed scale: 3 blocks and more is deep
REORG_DEPTH_RAMP = HEAT.make_ramp(COLORS.HEAT_DEPTH_STOPS, 7)
REORG_DEPTH_STYLE = HEAT.HeatmapStyle(
    REORG_DEPTH_RAMP,
    fixed_max=3,
    zero=COLORS.HEAT_ZERO,
    over=COLORS.HEAT_OVER,
    count_name='deepest depth',
    names=[(COLORS.HEAT_ZERO, 'no fork'), (REORG_DEPTH_RAMP[2], 'depth 1'),
           (REORG_DEPTH_RAMP[-1], 'depth 3'), (COLORS.HEAT_OVER, '4+')])


def human_age_days(seconds: float) -> str:
    """human_age, with days for the ages over one day"""
    if seconds < 86400:
        return human_age(seconds)
    seconds = int(seconds)
    return f"{seconds // 86400}d {seconds % 86400 // 3600:02d}h"


def reorg_table_rows(forks, now: float):
    """Rows and keys of the fork table, the same columns in the screen and in a heat map cell"""
    rows = []
    keys = []
    for f in forks:
        rows.append([
            UTILS.timestamp_to_date(f.timestamp) if f.timestamp else '-',
            human_age_days(now - f.timestamp) if f.timestamp else '-',
            f"{f.fork_height:,}",
            f.depth,
            f.orphaned_blocks,
            '0x' + f.tip_hash.hex(),
        ])
        keys.append(f.tip_hash.hex())
    return rows, keys


def reorg_time_series(main_scope: Scope):
    """The forks as a time series (time, depth), rebuilt after each scan of the node DB"""
    scanner = WDB.REORG_SCANNER
    data = main_scope.data
    key = (scanner.last_scan, len(scanner.forks))
    if data.get('reorg_series_key') != key:
        pairs = [(f.timestamp, f.depth) for f in scanner.forks if f.timestamp is not None]
        # the first scan reads the whole DB, so the series has data from the beginning
        data['reorg_series'] = HEAT.TimeSeries(pairs, start=0)
        data['reorg_series_key'] = key
    return data['reorg_series']


class HeatmapSelector:
    """The heatmap selector: what enter on a cell of a heat map opens (screen_heatmap_selector),
    the same screen for every heat map; the reorg selector (REORG_SELECTOR) is the reference. The
    screen is its title, a state row (what the cell holds, rule 20) and a table of the things of
    the cell; enter on a row opens it.
    title: the screen title
    rows(main_scope, t0, t1, payload): (state items [property, value] after `time`, table rows,
        keys); the state items can say what is missing
    legend, widths: the table columns
    open_row(scope, screenState, key): enter on a row (it reads main_scope.data, e.g. 'payload')
    open_text: the footer of enter on a row ('open log entry')
    empty_text: the first row of an empty table ('no fork in this cell')
    load(t0, t1): None, or what the rows are made from, read once in a thread (e.g. the log); while
        it runs the state says loading_text
    loading_text: the value of the second state column while load runs
    name: a short name for the scope ids"""

    def __init__(self, name, title, rows, legend, widths, open_row, open_text, empty_text,
                 load=None, loading_text='loading...'):
        self.name = name
        self.title = title
        self.rows = rows
        self.legend = legend
        self.widths = widths
        self.open_row = open_row
        self.open_text = open_text
        self.empty_text = empty_text
        self.load = load
        self.loading_text = loading_text


def scopeAction_open_heatmap_selector(scope: Scope, screenState: ScreenState, cell: HeatmapSelector):
    """enter on a cell (or a selection of cells) of a heat map: its HeatmapSelector screen. scope is
    the heat map scope (data['cell']: the time of the selection)"""
    t0, t1 = scope.data['cell']
    return open_child_screen(scope, screenState, f"{cell.name}_selector_{int(t0)}_{int(t1)}", screen_heatmap_selector,
                             cell=(t0, t1), view=cell)


def screen_heatmap_selector(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """The heatmap selector: what a heat map cell holds (main_scope.data['view']: a HeatmapSelector):
    the title, a state row with the time of the cell, and a table; enter on a row opens it"""

    height = screenState.screen_size.y
    width = screenState.screen_size.x

    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()
    data = main_scope.data
    cell: HeatmapSelector = data['view']
    t0, t1 = data['cell']

    win = createFullSubWin(stdscr, screenState, height, width)
    win.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))
    main_win_size = UIgraph.Point(win.getmaxyx()[1], win.getmaxyx()[0])

    C_background = screenState.colors["background"]
    P_text = screenState.colorPairs["body"]
    P_title = screenState.colorPairs["xch"]

    pos = UIgraph.Point(1, 1)
    ELEMENTS.create_text_double_space(win, screenState, pos, cell.title, P_title, C_background,
                                      3, True, inv_color=False)
    pos += UIgraph.Point(0, 3)

    # what the rows are made from, read once in a thread
    if cell.load is not None and 'loading' not in data:
        data['loading'] = True

        def load():
            try:
                data['payload'] = cell.load(t0, t1)
            except Exception as e:
                UTILS.logging_traceback(f"HEATMAP SELECTOR {cell.name}")
                data['error'] = str(e)
            finally:
                data['loading'] = False

        _start_screen_thread(screenState, f"reading the {cell.name} of a cell", load)

    # what the cell holds: a table of one row (rule 20)
    items = [['time', f"{ELEMENTS.heatmap_time_text(t0, t1 - t0)} → {ELEMENTS.heatmap_time_text(t1, t1 - t0)}"]]
    rows, keys = [], []
    if data.get('error'):
        items.append(['error', data['error']])
    elif data.get('loading'):
        items.append(['job', cell.loading_text])
    else:
        state, rows, keys = cell.rows(main_scope, t0, t1, data.get('payload'))
        items += state
    pos = state_row(win, screenState, keyboardState, main_scope, f'{cell.name}_selector_state', items, pos,
                    main_win_size)

    tab_name = f'{cell.name}_selector_rows'
    tab_scope = list_tab_scope(screenState, main_scope, tab_name, cell.open_row)
    tab_scope.exec_own = cell.open_row
    tab_size = UIgraph.Point(main_win_size.x - 2, max(main_win_size.y - pos.y - 2, 5))
    widths = [w(main_win_size) if callable(w) else w for w in cell.widths]
    tab_scope = ELEMENTS.create_tab(win,
                                    screenState,
                                    main_scope,
                                    tab_name,
                                    rows,
                                    keys,
                                    fresh_table_colors(rows),
                                    False,
                                    pos,
                                    tab_size,
                                    keyboardState,
                                    cell.open_row,
                                    True,
                                    False,
                                    list(cell.legend),
                                    column_widths=widths,
                                    prepped_scope=tab_scope)
    if not rows:  # no text alone (ui rule 20): in the first row of the empty table, like the live log
        text = cell.loading_text if data.get('loading') else cell.empty_text
        put_text(win, pos + UIgraph.Point(1, 3), fit_text(text, tab_size.x - 4), P_text, bold=True)
    elif screenState.activeScope is tab_scope:
        screenState.footer_text += f"| {cell.open_text}=enter "
    if not data.get('opened'):
        data['opened'] = True  # it opens on the rows, under the state of the cell
        main_scope.cursor = 1


def scopeAction_open_reorg_selector(scope: Scope, screenState: ScreenState, *args):
    """enter on a cell of a reorg heat map: the forks of the cell (REORG_SELECTOR)"""
    return scopeAction_open_heatmap_selector(scope, screenState, REORG_SELECTOR)


def scopeAction_open_reorg_log(scope: Scope, screenState: ScreenState, tip_hash: str = None):
    """Enter on a fork row: the live log with the chia log lines around its reorg (screen_live_log
    finds them, in a thread)"""
    if tip_hash is None:
        return scope
    fork = next((f for f in WDB.REORG_SCANNER.forks if f.tip_hash.hex() == tip_hash), None)
    if fork is None:
        return scope
    return open_child_screen(scope, screenState, f"reorg_live_log_{tip_hash}", screen_live_log, reorg_fork=fork)


def screen_reorgs(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """Forks seen by the node, from the blocks of its DB that are not in the main chain"""

    height = screenState.screen_size.y
    width = screenState.screen_size.x

    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()

    win = createFullSubWin(stdscr, screenState, height, width)
    win.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))
    main_win_size = UIgraph.Point(win.getmaxyx()[1], win.getmaxyx()[0])

    C_background = screenState.colors["background"]
    P_text = screenState.colorPairs["body"]
    P_error = screenState.colorPairs["error"]
    P_title = screenState.colorPairs["xch"]

    pos = UIgraph.Point(1,1)
    ELEMENTS.create_text_double_space(win, screenState, pos, 'reorgs', P_title, C_background,
                                      3, True, inv_color=False)
    pos += UIgraph.Point(0,3)

    # the first scan reads the whole node DB, the next ones only the last blocks
    scanner = WDB.REORG_SCANNER
    if not scanner.is_running() and time.time() - scanner.last_scan > REORG_REFRESH:
        _start_screen_thread(screenState, "scanning reorgs", scanner.refresh)

    # the state of the scan: a table of one row (rule 20), the explanation in the keys banner
    screenState.help_notes.append("a fork of depth 1 can also be a block that lost the race and was never the peak")
    if scanner.scanned_height is None:
        rows = [['job', "scanning the whole node DB for blocks out of the main chain..."]]
        if scanner.error:
            rows = [['error', scanner.error]]
        state_row(win, screenState, keyboardState, main_scope, 'reorgs_state', rows, pos, main_win_size)
        return

    forks = list(scanner.forks)
    deepest = max((f.depth for f in forks), default=0)
    rows = [['blocks out of chain', f"{len(scanner.orphans):,}"],
            ['forks', f"{len(forks):,}"],
            ['deepest fork', f"{deepest} block{'s' if deepest != 1 else ''}"],
            ['scanned up to height', f"{scanner.scanned_height:,}"]]
    if scanner.is_running():
        rows.append(['job', "scanning..."])
    if scanner.error:
        rows.append(['error', scanner.error])
    pos = state_row(win, screenState, keyboardState, main_scope, 'reorgs_state', rows, pos, main_win_size)

    view = REORG_VIEWS[main_scope.cursor_x % len(REORG_VIEWS)]
    pos_tab_title = pos
    pos += UIgraph.Point(0, 2)
    if screenState.activeScope is main_scope:
        screenState.footer_text += "| switch view=←→ "

    now = datetime.now().timestamp()
    tab_name = f"reorgs_{view.replace(' ', '_')}"
    if view in ('forks', 'depth'):
        # the half line under the tabs goes on to the right end of the heat map, which starts right under it
        put_text(win, pos, '▀' * (main_win_size.x - 2), screenState.colorPairs["tab_dark_bg"])
        pos += UIgraph.Point(0, 1)
        views = main_scope.data.setdefault('views', {})
        if view not in views:
            views[view] = HEAT.HeatmapView(HEAT.SCALE_INDEX[REORG_SCALE])
        style = REORG_FORK_STYLE if view == 'forks' else REORG_DEPTH_STYLE
        value_method = 'count' if view == 'forks' else 'max_value'
        ELEMENTS.create_time_heatmap(
            win, screenState, keyboardState, main_scope, tab_name, pos,
            UIgraph.Point(main_win_size.x - 2, main_win_size.y - pos.y - 2),
            reorg_time_series(main_scope), views[view], style, scopeAction_open_reorg_selector,
            value_method=value_method,
            top_left=pos.x + tabs_width(reorg_tab_text(name, forks) for name in REORG_VIEWS) + HEAT_TOP_GAP)
    else:
        forks.sort(key=lambda f: (f.depth, f.tip_height), reverse=True)
        rows, keys = reorg_table_rows(forks, now)
        tab_size = UIgraph.Point(main_win_size.x - 2, max(main_win_size.y - pos.y - 2, 5))
        tab_scope = ELEMENTS.create_tab(win,
                                        screenState,
                                        main_scope,
                                        tab_name,
                                        rows,
                                        keys,
                                        fresh_table_colors(rows),
                                        False,
                                        pos,
                                        tab_size,
                                        keyboardState,
                                        scopeAction_open_reorg_log,
                                        True,
                                        False,
                                        list(REORG_TABLE_LEGEND),
                                        column_widths=list(REORG_TABLE_WIDTHS))
        tab_scope.exec_own = scopeAction_open_reorg_log
        if not rows:  # no text alone (ui rule 20): in the first row of the empty table, like the live log
            put_text(win, pos + UIgraph.Point(1, 3), fit_text("no fork in the node DB", tab_size.x - 4), P_text, bold=True)
        elif screenState.activeScope is tab_scope:
            screenState.footer_text += "| open log entry=enter "
    if not main_scope.data.get('opened') and len(main_scope.sub_scopes) > 1:
        main_scope.data['opened'] = True  # it opens on the graph or the table, under the state
        main_scope.cursor = 1

    P_tab_title = screenState.colorPairs["title"]
    P_tab_soft = screenState.colorPairs["tab_soft"]
    pos = pos_tab_title
    for name in REORG_VIEWS:
        text = reorg_tab_text(name, forks)
        selected_tab = name == view
        P_used = P_title if selected_tab else P_tab_title
        ELEMENTS.create_text_double_space(win, screenState, pos, text, P_used, C_background, 3, True)
        underline_pos = pos + UIgraph.Point(0, 2)
        if selected_tab:
            ELEMENTS.create_text(win, underline_pos, u'▀' * (len(text) + 2), P_tab_soft, True)
        else:
            ELEMENTS.create_text(win, underline_pos, ' ' * (len(text) + 2), P_used, True)
        pos += UIgraph.Point(len(text) + 2, 0)


def reorg_selector_rows(main_scope: Scope, t0: float, t1: float, payload=None):
    """The forks of a heat map cell, from the blocks of the node DB that are not in the main chain"""
    scanner = WDB.REORG_SCANNER
    forks = [f for f in scanner.forks if f.timestamp is not None and t0 <= f.timestamp < t1]
    forks.sort(key=lambda f: f.timestamp)
    deepest = max((f.depth for f in forks), default=0)
    state = [['forks', f"{len(forks):,}"],
             ['deepest fork', f"{deepest} block{'s' if deepest != 1 else ''}"]]
    missing = sum(1 for f in scanner.forks if f.timestamp is None)
    if missing:
        state.append(['no block time', f"{missing:,} forks, only in the by depth table"])
    rows, keys = reorg_table_rows(forks, datetime.now().timestamp())
    return state, rows, keys


# the reorg selector: the reference of the screen of a heat map cell
REORG_SELECTOR = HeatmapSelector('reorg', 'reorg selector', reorg_selector_rows, REORG_TABLE_LEGEND, REORG_TABLE_WIDTHS,
                         scopeAction_open_reorg_log, 'open log entry', 'no fork in this cell')


HEATMAP_REFRESH = 5  # seconds between two reads of the new log lines
LOG_LINES_MAX = 5000  # most events shown by the event selector (each with its lines)

# the harvester checks its plots once for each signage point, every 9.375 s; the colors are the
# ones of chiaharvestgraph: red none, orange too few, yellow as expected, white more
HARVEST_STYLE = HEAT.HeatmapStyle(
    HEAT.make_ramp(COLORS.HEAT_HARVEST_STOPS, 7),
    expected_rate=1 / 9.375, over=COLORS.HEAT_OVER)
COUNT_RAMP = HEAT.ramp_from_seed(COLORS.HEAT_COUNT_SEED, 7, COLORS.RGB['background'])


HEATMAP_TOP_QUANTILE = 0.95  # the last color of a count heat map: this quantile of the cells with events


def count_style(count_name: str):
    """A heat map style that counts lines, named count_name (e.g. 'no warnings' on the legend). The
    colors follow the logarithm of the count, up to the busiest cells but the 5% busiest (they
    take the last color): one cell with a flood of lines does not make the others all alike"""
    return HEAT.HeatmapStyle(COUNT_RAMP, zero=COLORS.HEAT_ZERO, count_name=count_name,
                             top_quantile=HEATMAP_TOP_QUANTILE, log_scale=True)

# the log heat map of the heat maps menu, a tab each (screen_log_heatmap):
# (tab name, regex of the lines that are events, style, column scale when the heat map opens)
LOG_HEATMAP_FILTERS = [
    ('errors', r': ERROR ', count_style('errors'), HEAT.SCALE_INDEX['24h']),
    ('warnings', r': WARNING ', count_style('warnings'), HEAT.SCALE_INDEX['24h']),
]
# not shown: the harvester tab, kept for a harvester screen to come (rototiller_internal/PLAN.md,
# time heat map); it needs log_level INFO in the chia config. To show it, put it back in the list
# it becomes a tab of the log heat map
LOG_HEATMAP_HARVESTER = ('harvester', r'eligible for farming', HARVEST_STYLE, HEAT.SCALE_INDEX['15m'])
LOG_HEATMAP_SOURCES = {}  # tab name -> CHIALOG.LogEvents (the whole log and its archive), kept while the app runs


def log_heatmap_source(tab_name: str) -> 'CHIALOG.LogEvents':
    """The events of a tab of the log heat map (LOG_HEATMAP_FILTERS), made the first time"""
    if tab_name not in LOG_HEATMAP_SOURCES:
        regex = next(regex for name, regex, *_ in LOG_HEATMAP_FILTERS if name == tab_name)
        LOG_HEATMAP_SOURCES[tab_name] = CHIALOG.LogEvents(tab_name, regex)
    return LOG_HEATMAP_SOURCES[tab_name]


def heatmap_source_job(screenState: ScreenState, source: 'CHIALOG.LogEvents'):
    """Load the source, or read its new lines, in a thread; one job at a time"""
    if source.lock.locked():
        return
    if source.loaded and time.time() - source.last_refresh < HEATMAP_REFRESH:
        return
    job = source.refresh if source.loaded else source.load
    source.last_refresh = time.time()  # do not start it again in the next frames
    # only the first load shows in the header: a refresh is quick
    _start_screen_thread(screenState, f"reading {source.name} log", job, track=not source.loaded)


def scopeAction_open_event_selector(scope: Scope, screenState: ScreenState, *args):
    """enter on the log heat map: the event selector of the tab (errors or warnings), a
    HeatmapSelector like a cell of the reorgs; enter on an event opens it in the live log"""
    tab_name = scope.main_scope.data['tab']
    return scopeAction_open_heatmap_selector(scope, screenState, event_selector(tab_name))


def log_tab_text(name: str) -> str:
    return f" {name.upper()} "


def screen_log_heatmap(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """heat maps menu, errors and warnings: the lines of the chia log of one kind, a tab each
    (LOG_HEATMAP_FILTERS, ←→ switches them as the tabs of the reorgs), as a time heat map
    (ELEMENTS.create_time_heatmap), the whole log and its archive. Each tab keeps its own view.
    Enter on a cell opens its event selector"""

    height = screenState.screen_size.y
    width = screenState.screen_size.x

    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update()
    data = main_scope.data

    win = createFullSubWin(stdscr, screenState, height, width)
    win.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))
    main_win_size = UIgraph.Point(win.getmaxyx()[1], win.getmaxyx()[0])

    C_background = screenState.colors["background"]
    P_text = screenState.colorPairs["body"]
    P_error = screenState.colorPairs["error"]
    P_title = screenState.colorPairs["xch"]

    pos = UIgraph.Point(1, 1)
    ELEMENTS.create_text_double_space(win, screenState, pos, 'log heat map', P_title, C_background,
                                      3, True, inv_color=False)
    pos += UIgraph.Point(0, 3)

    # a tab for each kind of line: their titles anchor the legend, as the tabs of the reorgs
    tab_name, regex, style, scale_idx = LOG_HEATMAP_FILTERS[main_scope.cursor_x % len(LOG_HEATMAP_FILTERS)]
    data['tab'] = tab_name
    source = log_heatmap_source(tab_name)
    views = data.setdefault('views', {})
    if tab_name not in views:
        views[tab_name] = HEAT.HeatmapView(scale_idx)
    view = views[tab_name]
    if screenState.activeScope is main_scope:
        screenState.footer_text += "| switch view=←→ "
    heatmap_source_job(screenState, source)
    if source.loaded:  # the other tabs, before they are opened
        for name, *_ in LOG_HEATMAP_FILTERS:
            if not log_heatmap_source(name).loaded and not log_heatmap_source(name).error:
                heatmap_source_job(screenState, log_heatmap_source(name))

    series = source.series
    if source.error:
        put_text(win, pos, fit_text(source.error, main_win_size.x - 3), P_error, bold=True)
    pos += UIgraph.Point(0, 1)

    pos_tab_title = pos
    pos += UIgraph.Point(0, 2)

    # the half line under the tabs goes on to the right end of the graph, which starts right under it
    put_text(win, pos, '▀' * (main_win_size.x - 2), screenState.colorPairs["tab_dark_bg"])
    pos += UIgraph.Point(0, 1)
    if source.loaded:
        graph_scope, used = ELEMENTS.create_time_heatmap(
            win, screenState, keyboardState, main_scope, f"log_heatmap_{tab_name}", pos,
            UIgraph.Point(main_win_size.x - 2, main_win_size.y - pos.y - 2),
            series, view, style, scopeAction_open_event_selector,
            top_left=pos.x + tabs_width(log_tab_text(name) for name, *_ in LOG_HEATMAP_FILTERS) + HEAT_TOP_GAP)
    elif not source.error:
        text = source.status if source.status.startswith('reading') else "reading the log"
        put_text(win, pos + UIgraph.Point(0, 1), text + "...", P_text, bold=True)

    P_tab_title = screenState.colorPairs["title"]
    P_tab_soft = screenState.colorPairs["tab_soft"]
    pos = pos_tab_title
    for name, *_ in LOG_HEATMAP_FILTERS:
        text = log_tab_text(name)
        selected_tab = name == tab_name
        P_used = P_title if selected_tab else P_tab_title
        ELEMENTS.create_text_double_space(win, screenState, pos, text, P_used, C_background, 3, True)
        underline = u'▀' * (len(text) + 2) if selected_tab else ' ' * (len(text) + 2)
        ELEMENTS.create_text(win, pos + UIgraph.Point(0, 2), underline, P_tab_soft if selected_tab else P_used, True)
        pos += UIgraph.Point(len(text) + 2, 0)


# a row of the event selector: the line of an event, with the lines without a time after it
LOG_GROUPS_LEGEND = ['time', 'lines', 'service', 'message']
LOG_GROUPS_WIDTHS = [None, None, None, lambda size: max(size.x - 60, 20)]


def scopeAction_open_log_line(scope: Scope, screenState: ScreenState, key=None):
    """Enter on an event of the event selector: the live log on it (as a fork of the reorgs opens
    on its reorg), with the events of the selector on white (screen_live_log finds them, in a
    thread)"""
    if key is None:
        return scope
    selector_scope = scope.main_scope
    t0, t1 = selector_scope.data['cell']
    tab_name = selector_scope.data['view'].name
    groups = selector_scope.data['payload'][0]
    step = t1 - t0
    log_line = {
        'at': tuple(key),  # (LogLoader.piece_key, line in the piece)
        'marks': [g['at'] for g in groups],
        'label': f"{tab_name} {ELEMENTS.heatmap_time_text(t0, step)} → {ELEMENTS.heatmap_time_text(t1, step)}",
        'tab': tab_name}
    return open_child_screen(scope, screenState, f"log_line_live_log_{key[0]}_{key[1]}", screen_live_log,
                             log_line=log_line)


EVENT_SELECTORS = {}  # tab name -> HeatmapSelector, the event selector of a tab of the log heat map


def event_selector(tab_name: str) -> HeatmapSelector:
    """The event selector of a tab of the log heat map (errors or warnings): the events of the
    cell, the whole log and its archive, a row for each event with the lines without a time after
    it (a traceback)"""
    if tab_name in EVENT_SELECTORS:
        return EVENT_SELECTORS[tab_name]

    def load(t0, t1):
        source = log_heatmap_source(tab_name)
        if not source.loaded:
            source.load()
        if source.error:
            raise RuntimeError(f"reading the log: {source.error}")
        return source.groups_between(t0, t1, LOG_LINES_MAX)

    def rows(main_scope, t0, t1, payload):
        groups, total = payload
        state = [[tab_name, f"{total:,}"]]
        if total > len(groups):
            state.append(['shown', f"the first {len(groups):,}"])
        state.append(['lines', f"{sum(len(g['lines']) for g in groups):,}"])
        table = [[g['time'].replace('T', ' ') or '-', len(g['lines']), g['service'], g['message']]
                 for g in groups]
        return state, table, [g['at'] for g in groups]

    EVENT_SELECTORS[tab_name] = HeatmapSelector(
        tab_name, 'event selector', rows, LOG_GROUPS_LEGEND, LOG_GROUPS_WIDTHS, scopeAction_open_log_line,
        'open log entry', f"no {tab_name} in this cell", load=load, loading_text=f"reading the {tab_name}...")
    return EVENT_SELECTORS[tab_name]


LIVE_LOG_LEGEND = ['time', 'service', 'level', 'message']
LIVE_LOG_WIDTHS = [23, 11, 8]  # the message takes the rest; the time with its date (2026-12-03T11:02:43.564)
LIVE_LOG_FILTER_COLUMNS = ['all'] + LIVE_LOG_LEGEND  # where the filter looks


LIVE_LOG_COLUMN_GAP = 3  # the columns between the search prompt and the column drop-down


def live_log_filter(lines: list, query: str, column: str) -> list:
    """The indexes of the lines that match the filter text (and, or, not, exact text:
    ELEMENTS.FILTER_HELP) in the column, or in the whole line for 'all'"""
    groups = ELEMENTS.parse_filter(query)
    if not groups:
        return list(range(len(lines)))
    col = LIVE_LOG_LEGEND.index(column) if column in LIVE_LOG_LEGEND else None
    return [i for i, row in enumerate(lines)
            if ELEMENTS.filter_match(groups, ' '.join(str(v) for v in row) if col is None else str(row[col]))]


def live_log_color(screenState: ScreenState, level: str):
    """errors in red, warnings in yellow, the other lines in the table color"""
    if level in ('ERROR', 'CRITICAL'):
        return screenState.colors["red"]
    if level == 'WARNING':
        return screenState.colors["yellow_bee"]
    return None


LIVE_LOG_SEARCH_DELAY = 0.3  # seconds after the last key before the search of the whole log starts


def live_log_search(data: dict, loader, query: str, column: str):
    """The search of the whole log for the filter of the live log: a new one when the text or the
    column changed and stayed so LIVE_LOG_SEARCH_DELAY (the one before is cancelled); None meanwhile"""
    key = (query, column)
    if data.get('search_key') != key:
        live_log_stop_search(data)
        data['search_key'], data['search_typed'] = key, time.time()
    if data.get('search') is None and time.time() - data['search_typed'] >= LIVE_LOG_SEARCH_DELAY:
        col = LIVE_LOG_LEGEND.index(column) if column in LIVE_LOG_LEGEND else None
        data['search'] = CHIALOG.LogSearch(loader, ELEMENTS.parse_filter(query), col)
        data['search_cursor'] = None
    return data.get('search')


def live_log_stop_search(data: dict):
    search = data.pop('search', None)
    if search is not None:
        search.cancel()
    if data.get('search_key') is not None:
        data['search_key'] = None
        data['search_cursor'] = None


def scopeAction_live_log_open_match(scope: Scope, screenState: ScreenState, key=None):
    """enter on a line the search of the whole log found: the screen opens it in the log"""
    if key is not None:
        scope.main_scope.data['open_match'] = key
    return scope


def table_labels(win, screenState: ScreenState, pos: UIgraph.Point, width: int, state: str, P_state,
                 title: str = None, P_title=None, bold_title: bool = True):
    """The labels of a table without tabs, one row right above it, drawn after it (the live log, the
    spend bundles views): at the left the title of what it shows when it is not only its usual
    content (the search results, a line opened from them: with the text searched; the reorg of a
    fork; the bundles filtered), dark on white; at the right its state (following, stopped, how
    many found), in the color of the tab titles, ending with the table background (the
    frame after it is half a column). The state is cut when the two do not fit; no state, no right
    label. P_title: another color for the title (error_label: a warning, red on white, not bold)"""
    right = pos.x + width - 1  # the frame of the table is the last column
    x_title = pos.x
    if title:
        text = fit_text(f" {title} ", right - pos.x)
        put_text(win, pos, text, P_title or screenState.colorPairs["filter_match"], bold=bold_title)
        x_title += len(text) + 2
    room = right - x_title
    if not state:
        return
    if room < 6:
        return
    text = fit_text(f" {state} ", room)
    x = right - len(text)
    put_text(win, UIgraph.Point(x, pos.y), text, P_state)


def screen_live_log(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """The current chia log as it is written, like `tail -F` (CHIALOG.LIVE_LOG). The table follows
    the new lines while the screen is active; enter goes into it and stops it: the whole log and
    its archive (CHIALOG.LogLoader, read in pieces as the table scrolls) from its last line, to
    scroll and copy; leaving the table follows again only from the last line (else it stays
    stopped). A label at the top right of the table says which (table_labels); the search
    results have one at the top left. At the top a search: the column it looks in (all, time,
    service, level, message) and the search prompt, enter in it goes into the table. Text in the
    search stops the table and searches the whole log (CHIALOG.LogSearch, in processes, 0.3 s
    after the last key): the newest SEARCH_MAX lines found, a bar beside the column while it
    runs; enter on one opens it in the log, on white.
    Opened from a fork (main_scope.data['reorg_fork'], scopeAction_open_reorg_log): the whole log,
    on the lines of its reorg (LogLoader.find_reorg), on white: the ones naming a block of the
    fork, and the switch to the other chain. Opened from a line of the log heat map
    (main_scope.data['log_line'], scopeAction_open_log_line): the whole log on that line, the lines
    of its tab in the selected time on white"""

    height = screenState.screen_size.y
    width = screenState.screen_size.x

    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update_2d()  # the column and the filter on a row, the table under them (rule 4)
    data = main_scope.data

    win = createFullSubWin(stdscr, screenState, height, width)
    win.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))
    main_win_size = UIgraph.Point(win.getmaxyx()[1], win.getmaxyx()[0])

    C_background = screenState.colors["background"]
    P_text = screenState.colorPairs["body"]
    P_error = screenState.colorPairs["error"]
    P_title = screenState.colorPairs["xch"]

    pos = UIgraph.Point(1, 1)
    ELEMENTS.create_text_double_space(win, screenState, pos, 'live log', P_title, C_background,
                                      3, True, inv_color=False)
    pos += UIgraph.Point(0, 3)

    tail = CHIALOG.LIVE_LOG
    fork = data.get('reorg_fork')
    log_line = data.get('log_line')  # opened from a line of the log heat map
    fixed = fork is not None or log_line is not None  # the whole log on given lines: it never follows
    found = None
    loader = None  # the whole log: stopped, or opened from a fork or a line
    if not fixed:
        tail.want()
        lines, count = tail.snapshot()
    elif log_line is not None:
        if 'line_search' not in data:  # its piece and the ones of the marks: the files counted once
            data['line_search'] = 'running'

            def search():
                try:
                    loader = CHIALOG.LogLoader()  # the pieces by the key the heat map gave them
                    with loader.lock:
                        by_key = {loader.piece_key(p): p for p in loader.pieces}
                    where = {}
                    for key, line in log_line['marks'] + [log_line['at']]:
                        if key in by_key:
                            where[(key, line)] = (by_key[key], line)
                    at = where.get(log_line['at'])
                    if at is not None:
                        loader.load(at[0])
                        with loader.lock:
                            loader.marked = set(where.values())
                            loader.anchor = at
                        data['reorg_marks'] = set(where.values())
                        data['loader'] = loader
                    data['line_found'] = at
                    data['line_search'] = 'done'
                except Exception as e:
                    UTILS.logging_traceback("LOG LINE")
                    data['line_search'] = f"reading the chia log: {e}"

            _start_screen_thread(screenState, "finding a line in the chia log", search)
        done = data.get('line_search') == 'done'
        found = data.get('line_found') if done else None
        loader = data.get('loader') if found else None
        lines = loader.get_items_hot_chunks()[0] if loader else []  # for the filter
        count = len(lines)
    else:
        if 'reorg_search' not in data:  # the pieces around the block time of the fork: under a second
            data['reorg_search'] = 'running'

            def search():
                try:  # all set before 'done': the screen reads them after it
                    loader = CHIALOG.LogLoader()
                    found = loader.find_reorg(WDB.REORG_SCANNER.fork_blocks(fork), fork.timestamp)
                    if found:
                        piece, line = found['reorg'] or found['peak']
                        data['reorg_time'] = loader.load(piece)[line][0]
                        data['reorg_marks'] = set(loader.marked)
                        data['loader'] = loader
                    data['reorg_found'] = found
                    data['reorg_search'] = 'done'
                except Exception as e:
                    UTILS.logging_traceback("REORG LOG")
                    data['reorg_search'] = f"reading the chia log: {e}"

            _start_screen_thread(screenState, "finding a reorg in the chia log", search)
        done = data.get('reorg_search') == 'done'
        found = data.get('reorg_found') if done else None
        loader = data.get('loader') if found else None
        lines = loader.get_items_hot_chunks()[0] if loader else []  # for the filter
        count = len(lines)

    # the filter: the prompt, on the text row of the button after it, the column it looks in (a
    # drop-down, drawn again at the end: its open list goes over the table), LIVE_LOG_COLUMN_GAP
    # columns after the right line of the prompt
    column_width = max(len(c) for c in LIVE_LOG_FILTER_COLUMNS)
    column_button = len('column') + 2 + column_width + 7  # with its selection line
    prompt_length = max(min(50, main_win_size.x - pos.x - 1 - LIVE_LOG_COLUMN_GAP - column_button - 2), 10)
    filter_scope = ELEMENTS.create_prompt(win, screenState, keyboardState, main_scope, 'live_log_filter',
                                          pos + UIgraph.Point(0, 1), "search: ", prompt_length,
                                          P_text, True, False,
                                          custom_scope_function=scopeAction_search_to_table('live_log'),
                                          search=True)
    open_match = data.pop('open_match', None)
    if open_match is not None and data.get('loader') is not None:
        # enter on a line the search found: the log on it, on white, without the filter
        piece, line = open_match
        whole = data['loader']
        whole.load(piece)
        with whole.lock:
            whole.anchor = (piece, line)
            whole.marked = set(data.get('reorg_marks') or ()) | {(piece, line)}
        data['opened_query'] = filter_scope.data.get('prompt', '')  # the label still says it
        filter_scope.data['prompt'] = ''
        filter_scope.data['cursor'] = 0
        data['table_mode'] = None
    query = filter_scope.data.get('prompt', '')
    pos_column = pos + UIgraph.Point(prompt_length + 1 + LIVE_LOG_COLUMN_GAP, 0)  # 1: the right line
    draw_column = lambda only_init: ELEMENTS.create_button_menu(win, screenState, main_scope, 'column',
                                                                list(LIVE_LOG_FILTER_COLUMNS), pos_column,
                                                                only_init, value_width=column_width)
    column_scope = draw_column(True)
    column = LIVE_LOG_FILTER_COLUMNS[column_scope.cursor % len(LIVE_LOG_FILTER_COLUMNS)]
    pos += UIgraph.Point(0, 3)  # the labels of the table right under the bottom row of the button

    # the scope of the table: enter on the screen goes into it, esc comes back here
    tab_name = "live_log"
    scope_name = f"{main_scope.id}_{tab_name}"
    if scope_name not in screenState.scopes:
        tab_scope = Scope(scope_name, main_scope.screen, screenState)
        tab_scope.parent_scope = main_scope
        tab_scope.main_scope = main_scope
        tab_scope.exec = ScopeActions.activate_scope
        tab_scope.exec_own = scopeAction_nothing
        main_scope.sub_scopes[scope_name] = tab_scope
        tab_scope.visible = True
    tab_scope = screenState.scopes[scope_name]

    # stopped while the table is active or the filter has text (it searches the whole log): the
    # whole log, from the last line when it was entered. It stays so in the filter and its column,
    # and out of the table when the cursor is not on the last line (at_last: the table sets it)
    table_selected = screenState.activeScope is main_scope and main_scope.sub_scope_selected is tab_scope
    if not fixed and table_selected and keyboardState.home and not query.strip():
        data['at_last'] = True  # 0 or home on the selected table: the last line, following again
    paused = not fixed and (screenState.activeScope is tab_scope or bool(query.strip())
                               or ('paused' in data and (screenState.activeScope in (filter_scope, column_scope)
                                                         or not data.get('at_last', True))))
    if paused:
        if 'paused' not in data:
            data['paused'] = (lines, count)  # the count, for the new lines
            whole = CHIALOG.LogLoader()
            if whole.pieces:
                last = whole.pieces[-1]
                whole.anchor = (last, len(whole.load(last)) - 1)
                data['loader'] = whole
            data['table_mode'] = None
            data['focused'] = False  # on the last line
            data['at_last'] = True
        paused_count = data['paused'][1]
        loader = data.get('loader')
        lines = loader.get_items_hot_chunks()[0] if loader else data['paused'][0]  # for the filter
    elif not fixed and 'loader' in data:  # following again
        data.pop('opened_query', None)
        del data['loader']
        data['table_mode'] = None
        live_log_stop_search(data)

    # what the table shows: the labels on top of it (table_labels); a message with no table
    search_state = data.get('reorg_search')
    message, P_message = None, P_text
    fork_label = None  # from a fork: the fork and its reorg, on the left label
    if fork is not None:
        if search_state == 'running':
            state = "searching the log..."
            message = "searching the chia log and its archive..."
        elif search_state != 'done':
            state, message, P_message = "not read", search_state, P_error
        elif found is None:
            state = "not in the log"
            message = ("not in the chia log: no block of this fork was the peak of the node, or the log has no "
                       "INFO lines (peak lines) for that time")
        else:
            state = (f"reorg at {data['reorg_time'].replace('T', ' ')}" if found['reorg'] is not None
                     else "the fork became the peak, no reorg after it")
            screenState.help_notes.append("the white rows: the lines that name a block of the fork (it becomes the "
                                          "peak, why it is dropped) and the next peak forked under it, the switch "
                                          "to the other chain")
        fork_label = f"fork at height {fork.fork_height:,}, depth {fork.depth} | {state}"  # as in the table of forks
        state = "stopped"
    elif log_line is not None:
        search_state = data.get('line_search')
        if search_state == 'running':
            state = "searching the log..."
            message = "searching the chia log..."
        elif search_state != 'done':
            state, message, P_message = "not read", search_state, P_error
        elif found is None:
            state = "not in the log"
            message = "this line is no longer where the heat map read it (chia rotated its files): open the heat map again"
        else:
            state = f"in {loader.source_name(found[0])}"
            screenState.help_notes.append(f"the white rows: the {log_line['tab']} of the time selected on the "
                                          f"heat map")
        fork_label = f"{log_line['label']} | {state}"
        state = "stopped"
    elif paused:
        new = count - paused_count
        state = f"stopped | {new:,} new line{'s' if new != 1 else ''}" if new else "stopped"
    else:
        state = "following"
    P_state = screenState.colorPairs["title"]
    if not fixed and tail.error:
        state, P_state = tail.error, screenState.colorPairs["error_white"]
    pos_labels = pos  # the labels, the row right above the table
    pos += UIgraph.Point(0, 1)
    if loader is not None:
        screenState.help_notes.append(f"the search looks in the whole log and its archive, the 'all' column in "
                                      f"the whole line as chia wrote it; the newest {CHIALOG.SEARCH_MAX:,} lines "
                                      f"found are shown, enter on one opens it in the log")

    if paused and screenState.activeScope is tab_scope and not query.strip():  # the search results: enter
        screenState.footer_text += "| follow=esc " if data.get('at_last', True) else "| follow=0 then esc "
    elif table_selected:
        screenState.footer_text += "| scroll=enter " if fixed or paused else "| stop and scroll=enter "
        if paused and not query.strip():
            screenState.footer_text += "| follow=0 "

    # stopped (or from a fork): the whole log from the loader, or with a filter what the search of
    # the whole log found; following (or no log to read): the lines of the tail, filtered
    use_loader = loader is not None and not query.strip()
    searching = loader is not None and bool(query.strip())
    search = live_log_search(data, loader, query, column) if searching else None
    if not searching:
        live_log_stop_search(data)
    else:
        data.pop('opened_query', None)  # a new search
    rows_key = (query, column)
    if search is not None:
        with search.lock:
            if data.get('search_version') != (id(search), search.version):
                data['search_version'] = (id(search), search.version)
                data['search_rows'] = [row for _, _, row in search.matches]
                data['search_keys'] = [(piece, line) for piece, line, _ in search.matches]
                data['search_colors'] = [[live_log_color(screenState, row[2])] * len(row) for row in data['search_rows']]
            count_found, done, total, finished = search.count, search.done, search.total, search.finished
        # what the search found goes in the state label of the table (ui rule 20: no text alone),
        # before the state; its bar while the pieces are read
        shown = len(data['search_rows'])
        text = f"{count_found:,} found" + (f", newest {shown:,} shown" if count_found > shown else "")
        if not finished:
            text = _progress_bar(done, max(total, 1), 12) + "  " + text
        state = f"{text} | {state}"
        if search.error:
            state, P_state = search.error, screenState.colorPairs["error_white"]
    elif use_loader:
        rows, _ = loader.get_items_hot_chunks()
        if data.get('colors_of') is not rows:
            data['colors_of'] = rows
            data['loader_colors'] = [[live_log_color(screenState, row[2])] * len(row) for row in rows]
    elif 'rows' not in data or data['rows_of'] is not lines or data.get('rows_key') != rows_key:
        if data.get('rows_key') != rows_key:  # other rows: the table starts again from the top
            tab_scope.data['column_sizes'] = tab_scope.data['cached_data_table'] = None
            tab_scope.data['idx_first_element'] = 0
        data['rows_of'] = lines
        data['rows_key'] = rows_key
        shown = live_log_filter(lines, query, column)
        data['rows'] = [list(lines[i]) for i in shown]
        data['colors'] = [[live_log_color(screenState, lines[i][2])] * len(lines[i]) for i in shown]
    if not fixed and not paused:
        data.pop('paused', None)
        tab_scope.cursor = max(len(data['rows']) - 1, 0)  # the last line, so the table shows the end
    if search is not None:
        data['live_log_rows'] = len(data['search_rows'])
    else:
        data['live_log_rows'] = loader.total_row_count if use_loader else len(data.get('rows', []))
    if query.strip() and 'rows' in data and not searching:  # no log to search: the tail, filtered
        state = f"{len(data['rows']):,} found | {state}"
    if screenState.activeScope is filter_scope and data['live_log_rows']:
        screenState.footer_text += "| results=enter "
    # the message takes the rest of the table (create_tab: width - 3), less a separator of 3 after
    # each column and 3 more before the first; wider, create_tab drops it
    table_width = main_win_size.x - 3
    widths = LIVE_LOG_WIDTHS + [max(table_width - sum(LIVE_LOG_WIDTHS) - 3 * (len(LIVE_LOG_LEGEND) + 1), 10)]
    tab_size = UIgraph.Point(main_win_size.x - 2, max(main_win_size.y - pos.y - 2, 5))
    tab_scope.exec_own = scopeAction_live_log_open_match if search is not None else scopeAction_nothing
    if search is not None:
        # the cursor stays on its line while the pieces bring theirs (before it, or the oldest go)
        rows = data['search_rows']
        if data.get('table_mode') != 'search' or data.get('search_cursor') is None:
            tab_scope.cursor = max(len(rows) - 1, 0)  # the newest
            tab_scope.data['idx_first_element'] = max(len(rows) - (tab_size.y - 5), 0)
            if rows:
                data['search_cursor'] = data['search_keys'][-1]
        elif tab_scope.cursor != data.get('search_drawn'):  # moved by ↑↓, after the last frame
            if 0 <= tab_scope.cursor < len(rows):
                data['search_cursor'] = data['search_keys'][tab_scope.cursor]
        else:  # the cursor on its line, as the pieces bring theirs
            at = search.index_of(*data['search_cursor'])
            if at is not None and at != tab_scope.cursor:
                tab_scope.data['idx_first_element'] = max(tab_scope.data.get('idx_first_element', 0)
                                                          + at - tab_scope.cursor, 0)
                tab_scope.cursor = at
        data['table_mode'] = 'search'
        look = ELEMENTS.TableLook(list(LIVE_LOG_LEGEND), widths, home_last=True, cycle=False,
                                  highlight=ELEMENTS.filter_words(ELEMENTS.parse_filter(query)),  # ui rule 19
                                  highlight_columns=({LIVE_LOG_LEGEND.index(column)} if column in LIVE_LOG_LEGEND
                                                     else None))
        ELEMENTS.create_table(win, screenState, main_scope, tab_name,
                              ELEMENTS.TableSource(rows, data['search_keys'], data['search_colors'], fixed=True), look,
                              pos, tab_size, keyboardState, scopeAction_live_log_open_match, prepped_scope=tab_scope)
        if 0 <= tab_scope.cursor < len(rows):
            data['search_cursor'] = data['search_keys'][tab_scope.cursor]
        data['search_drawn'] = tab_scope.cursor
        if screenState.activeScope is tab_scope and rows:
            screenState.footer_text += "| open in the log=enter "
    elif use_loader:
        # the cursor on its line (the anchor of the loader): the lines before it change when the
        # pieces are read (guessed until then); first time, on the reorg, from the first white row.
        # ↑↓ move the cursor after the frame is drawn: then the anchor goes to it
        if data.get('table_mode') == 'loader' and tab_scope.cursor != data.get('loader_drawn'):
            loader.update_offset(tab_scope.cursor)
        target = loader.anchor_index()
        if data.get('table_mode') != 'loader':
            tab_scope.cursor = target
            marked = loader.marked_rows()
            if data.get('focused'):  # back from a filter, or on a line it found
                top = target - tab_size.y // 3
            elif not marked:  # stopped: the last line at the bottom
                top = target - (tab_size.y - 5)
            else:  # from a fork or a line: from the first white row, when the cursor fits under it
                first = min(marked)
                top = first - 2 if target - first < tab_size.y - 8 else target - tab_size.y // 3
            tab_scope.data['idx_first_element'] = max(top, 0)
            data['focused'] = True
        elif target != tab_scope.cursor:
            tab_scope.data['idx_first_element'] = max(tab_scope.data.get('idx_first_element', 0)
                                                      + target - tab_scope.cursor, 0)
            tab_scope.cursor = target
        data['table_mode'] = 'loader'
        ELEMENTS.create_table(win, screenState, main_scope, tab_name,
                              ELEMENTS.TableSource(colors=data['loader_colors'], loader=loader, fixed=True),
                              ELEMENTS.TableLook(list(LIVE_LOG_LEGEND), widths, marked_rows=loader.marked_rows(),
                                                 home_last=True, cycle=False),
                              pos, tab_size, keyboardState, scopeAction_nothing, prepped_scope=tab_scope)
        data['loader_drawn'] = tab_scope.cursor
        if not fixed:
            data['at_last'] = tab_scope.cursor >= loader.total_row_count - 1
    else:
        data['table_mode'] = 'rows'
        ELEMENTS.create_table(win, screenState, main_scope, tab_name,
                              ELEMENTS.TableSource(data['rows'], colors=data['colors'], fixed=True),
                              ELEMENTS.TableLook(list(LIVE_LOG_LEGEND), widths, home_last=True, cycle=False),
                              pos, tab_size, keyboardState, scopeAction_nothing, prepped_scope=tab_scope)
    if message is not None:  # no table yet, or none: in its first row
        put_text(win, pos + UIgraph.Point(1, 3), fit_text(message, tab_size.x - 4).ljust(tab_size.x - 4),
                 P_message, bold=True)
    if searching:  # from the first key, before the search starts (LIVE_LOG_SEARCH_DELAY)
        title = f"search results: {query.strip()} | enter: open in the log"
    elif data.get('opened_query') and loader is not None:
        title = f"from the search: {data['opened_query'].strip()}"
    else:
        title = fork_label
    table_labels(win, screenState, pos_labels, tab_size.x, state, P_state, title)
    draw_column(False)  # last: its open list goes over the table
    if not data.get('opened'):  # it opens on the table (the second row): enter stops it, as before
        data['opened'] = True
        main_scope.cursor = 1


# --- the tabs of the services screen that are not a chain scanner --------------------------------

# the jobs of the service (its status file, CONF.SERVICES_STATUS): (key, label)
SERVICE_JOB_LABELS = [('live_scan', 'live puzzle scanner'), ('mempool_record', 'mempool recorder'),
                      ('price_live_scan', 'price live scanner'), ('tail_live_scan', 'TAIL live scanner'),
                      ('chia_log_archive', 'chia log archive'), ('splash', 'Splash'), ('daemon', 'daemon link'),
                      ('maintenance', 'maintenance'), ('tree_index', 'puzzle index'),
                      ('sb_refingerprint', 'spend bundle fingerprints'), ('puzzle_cache', 'puzzle cache'),
                      ('catalog', 'catalog check'),
                      ('splash_offers', 'Splash offers'), ('scout', 'node scout')]
SERVICE_STATUS_FRESH = 30  # s: an older status file is a service that is gone
SERVICES_OVERVIEW_LEGEND = ['job', 'state', 'runs in', 'status']
SERVICES_RELOAD = 2  # s between two reads of the status file

SERVICE_TAG_COLORS = {
    'ok': ('white', 'chia_green'),
    'working': ('white', 'azure_up'),
    'update': ('white', 'orange_ee'),
    'waiting': ('white', 'tab_softer'),
    'off': ('white', None),
    'error': ('white', 'red'),
}
SERVICE_TAG_WIDTH = max(len(t) for t in SERVICE_TAG_COLORS) + 2


def service_status_tag(status: str) -> str:
    """Short state tag for a service job row: error, off, update, working, waiting, or ok."""
    s = (status or '').strip().lower()
    if (s.startswith(('error', 'not connected', 'did not run', 'failed')) or 'error:' in s):
        return 'error'
    if s.startswith(('no service running', 'not running', 'disabled', 'off', 'not installed',
                     'stopped', 'waiting: start', 'waiting: open')):
        return 'off'
    if 'to build' in s or 'to assemble' in s or s.startswith('to make'):
        return 'update'
    if (s.startswith(('scanning', 'filling', 'reading', 'starting', 'stopping', 'updating',
                      'checking', 'building', 'assembling', 'running since'))
            or (s.startswith('running (') and not s.startswith('running (pid'))):
        return 'working'
    if s.startswith(('waiting', 'not checked')):
        return 'waiting'
    return 'ok'


def service_job_place(status: str, service_pid, own_pid: int = None) -> str:
    """Where a job of the service runs, from its status: another process that owns it ("scanned by
    another roto (pid 12)"), else the service"""
    import re
    found = re.search(r'by (?:another )?roto \(pid (\d+)\)', status or '')
    if found:
        pid = int(found.group(1))
        return 'this roto' if pid == (own_pid or os.getpid()) else f"roto {pid}"
    return 'service'  # its pid is on the line above the table


def services_overview_rows(service: dict, roto_jobs: list, now: float = None) -> list:
    """The rows of the OVERVIEW tab: [job, runs in, status]. service: the status file of the
    service (None: none); a file older than SERVICE_STATUS_FRESH is a service that is gone.
    roto_jobs: the rows of the jobs of this roto"""
    now = now or time.time()
    fresh = service is not None and now - service.get('at', 0) <= SERVICE_STATUS_FRESH
    rows = []
    for key, label in SERVICE_JOB_LABELS:
        if fresh and key in service.get('jobs', {}):
            status = service['jobs'][key]
            rows.append([label, service_job_place(status, service.get('pid')), status])
        elif not fresh:
            rows.append([label, '-', 'no service running'])
    return rows + roto_jobs


def roto_job_rows(screenState: ScreenState) -> list:
    """The jobs of this roto, for the OVERVIEW tab: [job, runs in, status]"""
    rows = []
    cache = getattr(screenState, 'cache_updater', None)
    if cache is not None:
        lock = cache.owner_lock
        rows.append(['address cache', 'this roto' if lock.owner_pid() == os.getpid() else lock.owner_status(),
                     'updating the watched addresses'])
    job, errors = CATNAME.UPDATER.job, CATNAME.UPDATER.errors
    rows.append(['CAT names', 'this roto', job or (f"error: {next(iter(errors.values()))}" if errors else 'up to date')])
    rows.append(['node block rules', 'this roto', f"from {SCAN.node_block_rules().source}"])
    catalog_job = PUZ.CATALOG_JOB
    if catalog_job.running():
        rows.append(['catalog ' + catalog_job.step, 'own process', f"running since {UTILS.timestamp_to_date(catalog_job.started_at)}"])
    return rows


def read_service_status():
    try:
        return json.loads(Path(CONF.SERVICES_STATUS).read_text())
    except (OSError, ValueError):
        return None


TABLE_COLUMN_PAD = 6  # what create_table adds to a column width (the gaps, the frame)


def last_column_width(main_win_size: UIgraph.Point, widths: list) -> int:
    """The width left to the last column of a table after the fixed ones: a long value (an error)
    is cut there instead of pushing the whole column out of the screen"""
    return max(12, main_win_size.x - 2 - sum(w + TABLE_COLUMN_PAD for w in widths) - TABLE_COLUMN_PAD)


TAB_PROPERTY_WIDTH = 22  # the property column of a tab's first table


def tab_properties(win, screenState: ScreenState, keyboardState, main_scope: Scope, name: str, rows: list,
                   pos: UIgraph.Point, main_win_size: UIgraph.Point) -> UIgraph.Point:
    """The first element of a tab: what it shows, as a table of properties (rows: [property,
    value]) connected to the tab titles (rule 2), the values cut to the screen. Returns the place
    under it, after an empty line (rule 7)"""
    height = min(len(rows) + 4, main_win_size.y - pos.y - 2)
    if height >= 5:
        ELEMENTS.create_table(win, screenState, main_scope, name,
                              ELEMENTS.TableSource(rows, [r[0] for r in rows], None),
                              ELEMENTS.TableLook(['property', 'value'],
                                                 widths=[TAB_PROPERTY_WIDTH,
                                                         last_column_width(main_win_size, [TAB_PROPERTY_WIDTH])]),
                              pos, UIgraph.Point(main_win_size.x - 2, height), keyboardState, None)
    return pos + UIgraph.Point(0, max(height, 0) + 1)


def state_row(win, screenState: ScreenState, keyboardState, main_scope: Scope, name: str, items: list,
              pos: UIgraph.Point, main_win_size: UIgraph.Point, spread: bool = False,
              colors: list = None) -> UIgraph.Point:
    """A state of a few short values above the main element of a screen (rule 20): a table of one
    row, a column per property (items: [property, value]), each as wide as its title or value, the
    last one to the end (a long value, an error, cut there). When they do not fit, the widest
    columns get narrower, down to their title, and the table cuts their values (an id in the
    middle, rule 16). spread: the room left goes to all the columns, the table on the whole width.
    colors: optional text color per cell. Returns the place under it, after an empty line (rule 7)"""
    height = min(5, main_win_size.y - pos.y - 2)
    if height >= 5:
        widths = [max(len(p), len(str(v))) for p, v in items]
        floors = [max(len(p), 12) for p, _ in items]
        room = main_win_size.x - 2 - TABLE_COLUMN_PAD * (len(items) + 1)
        # no column ends wider than the room: from there, a character at a time (the 1,187 addresses
        # of `hinted to` of the DataLayer mirrors took 70 ms a frame from their whole length)
        widths = [min(w, max(room, floor)) for w, floor in zip(widths, floors)]
        while sum(widths) > room:
            i = max(range(len(widths)), key=lambda k: widths[k] - floors[k])
            if widths[i] <= floors[i]:
                break
            widths[i] -= 1
        if spread and sum(widths) < room:
            widths = [w + (room - sum(widths)) // len(widths) for w in widths]
        widths = widths[:-1]
        ELEMENTS.create_table(win, screenState, main_scope, name,
                              ELEMENTS.TableSource([[v for _, v in items]], [name], [colors] if colors else None),
                              ELEMENTS.TableLook([p for p, _ in items],
                                                 widths=widths + [last_column_width(main_win_size, widths)]),
                              pos, UIgraph.Point(main_win_size.x - 2, height), keyboardState, None)
    return pos + UIgraph.Point(0, max(height, 0) + 1)


def gaps_text(gaps: list) -> str:
    """The heights not scanned: the first three ranges and how many more"""
    text = ', '.join(f"{s:,}-{e - 1:,}" for s, e in gaps[:3]) + (f" and {len(gaps) - 3} more" if len(gaps) > 3 else '')
    return text or 'none'


def full_scan_text(full: dict, first: int, done: bool) -> str:
    """The state of a full scan, one value: never run, or running/done/stopped with its heights,
    the time left, the workers and when it started"""
    if full['end'] is None:
        return 'never run'
    info = full['info']
    parts = ['running' if full['running'] else ('done' if done else 'stopped'), f"heights {first:,}-{full['end'] - 1:,}"]
    if full.get('eta') is not None:
        parts.append(f"time left ~{format_duration(full['eta'])}")
    return ' | '.join(parts + [f"{info.get('workers', '?')} workers",
                               f"started {UTILS.timestamp_to_date(info.get('started_at', 0))}"])


def scan_job_rows(data: dict, message: str) -> list:
    """The rows of a tab's job (rule 6: shown in place of its buttons): the job running, the last
    result"""
    rows = []
    if data.get('scan_job'):
        rows.append(['job', f"{data['scan_job']}..."])
    if message:
        rows.append(['last action', message])
    return rows


OVERVIEW_JOB_DESTINATIONS = {
    'Splash': ('network', 0),
    'Splash offers': ('network', 0),
    'node scout': ('network', 1),
    'live puzzle scanner': ('scanners', 0),
    'mempool recorder': ('scanners', 0),
    'TAIL live scanner': ('scanners', 1),
    'price live scanner': ('scanners', 2),
    'catalog check': ('index', 0),
    'puzzle index': ('index', 1),
    'spend bundle fingerprints': ('index', 1),
    'puzzle cache': ('index', 1),
    'CAT names': ('index', 2),
}


def scopeAction_open_service_job(scope: Scope, screenState: ScreenState, key: str = None):
    """Enter on a job row of services overview: open its group screen on the matching tab."""
    dest = OVERVIEW_JOB_DESTINATIONS.get(key)
    if dest is None:
        return scope
    group, tab = dest
    screen = {'network': screen_services_network, 'scanners': screen_services_scanners,
              'index': screen_services_index}[group]
    return open_child_screen(scope.main_scope, screenState, f"services_from_overview_{group}", screen, initial_tab=tab)


def screen_services_overview(stdscr, keyboardState, screenState: ScreenState, fullNodeState: FullNodeState,
                             figlet=False):
    """Overview of the background service and every job: start/stop/restart controls + table."""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    main_scope.update_2d()
    win, main_win_size, pos = screen_win(stdscr, screenState, 'services overview')
    data = main_scope.data
    services_overview_section(win, screenState, keyboardState, main_scope, data, pos, main_win_size)


def services_overview_section(win, screenState: ScreenState, keyboardState, main_scope: Scope, data: dict,
                              pos: UIgraph.Point, main_win_size: UIgraph.Point):
    """The OVERVIEW screen: background service state + start/stop/restart buttons + every job table."""
    if time.time() - data.get('read_at', 0) > SERVICES_RELOAD:
        data['read_at'] = time.time()
        data['service'] = read_service_status()
    service = data.get('service')
    fresh = service is not None and time.time() - service.get('at', 0) <= SERVICE_STATUS_FRESH
    running = SERVICES.SERVICE.running() or fresh
    roto_owned = SERVICES.SERVICE.roto_started_pid() is not None
    state_text = ('running, started by a roto' if (running and (roto_owned or (service or {}).get('started_by_roto')))
                  else 'running, started by hand or systemd' if running
                  else 'not running')
    job, job_keys = data.get('job'), ('job', 'message', 'read_at')
    service_value = f"{state_text} (pid {service.get('pid')})" if (fresh and service.get('pid')) else state_text
    state_rows = [['background service', service_value]]
    if job or data.get('message'):
        state_rows.append(['job', f"{job}..."] if job else ['last action', data['message']])
    pos = tab_properties(win, screenState, keyboardState, main_scope, 'services_service_state', state_rows, pos,
                         main_win_size)
    pos = _service_buttons(win, screenState, main_scope, pos, main_win_size, [
        ('start services', not job and not running,
         lambda: _start_data_job(screenState, data, 'starting the service', SERVICES.SERVICE.start_service,
                                 job_keys, 'SERVICE')),
        ('stop services', not job and running and roto_owned,
         lambda: _start_data_job(screenState, data, 'stopping the service', SERVICES.SERVICE.stop_service,
                                 job_keys, 'SERVICE')),
        ('restart services', not job and running and roto_owned,
         lambda: _start_data_job(screenState, data, 'restarting the service', SERVICES.SERVICE.restart,
                                 job_keys, 'SERVICE')),
    ])

    first = (['the service', f"pid {service.get('pid')}", state_text] if fresh else ['the service', '-', state_text])
    raw_rows = [first] + services_overview_rows(service, roto_job_rows(screenState))
    rows, colors, cell_attrs = [], [], {}
    counts = {}
    for i, (name, place, status) in enumerate(raw_rows):
        tag = service_status_tag(status)
        counts[tag] = counts.get(tag, 0) + 1
        fg_name, bg_name = SERVICE_TAG_COLORS[tag]
        rows.append([name, tag.center(SERVICE_TAG_WIDTH), place, status])
        tag_color = screenState.colors[fg_name] if bg_name is None else (screenState.colors[fg_name], screenState.colors[bg_name])
        colors.append([None, tag_color, None, None])
        cell_attrs[(i, 1)] = curses.A_BOLD

    title_tags = [('running', 'type') if running else ('stopped', 'not known')]
    for key, label, kind in (
        ('ok', f"{counts.get('ok', 0)} ok", 'value'),
        ('working', f"{counts.get('working', 0)} working", 'held by'),
        ('update', f"{counts.get('update', 0)} update", 'flag'),
        ('off', f"{counts.get('off', 0)} off", 'not known'),
        ('error', f"{counts.get('error', 0)} error{'s' if counts.get('error', 0) != 1 else ''}", 'flag'),
    ):
        if counts.get(key):
            title_tags.append((label, kind))
    x = 1 + len('services overview') + 4
    for text, kind in title_tags:
        if x + len(text) + 4 > main_win_size.x - 2:
            break
        x = ELEMENTS.create_tag(win, screenState, x, 1, text, kind)

    height = main_win_size.y - pos.y - 2
    if height >= 5:
        table_scope = ELEMENTS.create_table(
            win, screenState, main_scope, "services_overview",
            ELEMENTS.TableSource(rows, [r[0] for r in rows], colors),
            ELEMENTS.TableLook(SERVICES_OVERVIEW_LEGEND,
                               widths=[25, 11, 12, last_column_width(main_win_size, [25, 11, 12])],
                               cell_attrs=cell_attrs),
            pos, UIgraph.Point(main_win_size.x - 2, height), keyboardState,
            scopeAction_open_service_job)
        if screenState.activeScope is table_scope and rows:
            selected_key = rows[table_scope.cursor % len(rows)][0]
            if selected_key in OVERVIEW_JOB_DESTINATIONS:
                screenState.footer_text += "| open tab=enter "
    screenState.help_notes.append("the jobs of the service come from its status file, written every 5 s; "
                                  "a job another roto owns runs there")


PUZZLE_INDEX_LEGEND = ['job', 'state', 'last run', 'result']
PUZZLE_INDEX_RELOAD = 10  # s


def puzzle_index_rows() -> list:
    """The rows of the PUZZLE INDEX tab, read from the DBs (read only): the fingerprints of the
    puzzles (refingerprint), the trees and the code matches (tree_index), the fingerprints of the
    saved spend bundles (sb_refingerprint): [job, last run, result, state]"""
    import sqlite3
    stamp, catalog = SCAN.fingerprint_stamp(), SCAN.catalog_stamp()
    rows = []
    conn = sqlite3.connect(f"file:{CONF.DB_PUZZLES}?mode=ro", uri=True, timeout=CONF.SQL_TIMEOUT)
    try:
        info = {job: json.loads(i) if i else {} for job, i in conn.execute(
            "SELECT job, info FROM scan_state WHERE job IN (?, ?)", (SCAN.REFINGERPRINT_JOB, SCAN.TREE_INDEX_JOB))}
    finally:
        conn.close()
    r = info.get(SCAN.REFINGERPRINT_JOB, {})
    rows.append(['puzzle fingerprints',
                 'up to date' if r.get('stamp') == stamp else 'to make again: the catalog or the unroll changed',
                 UTILS.timestamp_to_date(r['done_at']) if r.get('done_at') else 'never',
                 f"{r.get('changed', 0):,} changed, {r.get('merged', 0):,} merged" if r else '-'])
    t = info.get(SCAN.TREE_INDEX_JOB, {})
    if not t.get('done_at'):
        state = 'to make: never made'
    elif t.get('pending_at', 0) > t.get('started_at', 0):
        state = 'to make again: new unknown mods'
    elif t.get('catalog') != catalog:
        state = 'to make again: the catalog changed'
    else:
        state = 'up to date'
    rows.append(['trees and code matches', state,
                 UTILS.timestamp_to_date(t['done_at']) if t.get('done_at') else 'never', '-'])
    sb = sqlite3.connect(f"file:{CONF.DB_SB}?mode=ro", uri=True, timeout=CONF.SQL_TIMEOUT)
    try:
        done = WDB.sb_meta(sb, SCAN.SB_FINGERPRINT_STAMP)
    except sqlite3.Error:
        done = None
    finally:
        sb.close()
    rows.append(['spend bundle fingerprints',
                 'up to date' if done == stamp else 'to make again: the catalog or the unroll changed', '-', '-'])
    return rows


INDEX_ROW_JOBS = {
    'puzzle fingerprints': 'tree_index',
    'trees and code matches': 'tree_index',
    'spend bundle fingerprints': 'sb_refingerprint',
    'puzzle cache': 'puzzle_cache',
    'the service: index': 'tree_index',
    'the service: bundles': 'sb_refingerprint',
    'the service: puzzle cache': 'puzzle_cache',
}


def puzzle_index_section(win, screenState: ScreenState, keyboardState, main_scope: Scope, data: dict,
                         pos: UIgraph.Point, main_win_size: UIgraph.Point):
    """The PUZZLE INDEX tab: what keeps the recognition of the puzzles up to date after a new catalog
    or new unknown mods, with uniform run now / stop controls for the selected job."""
    reload_in_thread(screenState, data, 'puzzle index', lambda: {'rows': puzzle_index_rows()}, PUZZLE_INDEX_RELOAD,
                     ('loading', 'read_at', 'error'), error="not read: {e}")
    jobs = (read_service_status() or {}).get('jobs', {})
    rows = list(data.get('rows') or [['puzzle index', 'reading...', '-', '-']])
    if data.get('error'):
        rows.insert(0, ['error', data['error'], '-', '-'])
    rows += [['the service: index', jobs.get('tree_index', 'not running'), '-', '-'],
             ['the service: bundles', jobs.get('sb_refingerprint', 'not running'), '-', '-'],
             ['the service: puzzle cache', jobs.get('puzzle_cache', 'not running'), '-', '-']]
    job, job_keys = data.get('job'), ('job', 'message', 'read_at')
    state_rows = [['job', f"{job}..."]] if job else ([['last action', data['message']]] if data.get('message') else [])
    if state_rows:
        pos = tab_properties(win, screenState, keyboardState, main_scope, 'puzzle_index_action_state', state_rows,
                             pos, main_win_size)
    table_h = min(main_win_size.y - pos.y - 8, len(rows) + 4)
    selected_job = None
    if table_h >= 5:
        table_scope = ELEMENTS.create_table(win, screenState, main_scope, "puzzle_index",
                                            ELEMENTS.TableSource(rows, [r[0] for r in rows], None),
                                            ELEMENTS.TableLook(PUZZLE_INDEX_LEGEND, widths=[26, 24, 19, None]),
                                            pos, UIgraph.Point(main_win_size.x - 2, table_h), keyboardState, None)
        selected_row = rows[table_scope.cursor % len(rows)][0] if rows else None
        selected_job = INDEX_ROW_JOBS.get(selected_row)
        pos += UIgraph.Point(0, table_h + 1)
    is_running = bool(selected_job) and SERVICES.index_job_running(selected_job)
    pos = _service_buttons(win, screenState, main_scope, pos, main_win_size, [
        ('start', bool(selected_job) and not job and not is_running,
         lambda j=selected_job: _start_data_job(screenState, data, f'starting {j}',
                                                lambda job_name=j: SERVICES.index_job_start(job_name),
                                                job_keys, 'INDEX')),
        ('stop', bool(selected_job) and not job and is_running,
         lambda j=selected_job: _start_data_job(screenState, data, f'stopping {j}',
                                                lambda job_name=j: SERVICES.index_job_stop(job_name),
                                                job_keys, 'INDEX')),
        ('restart', bool(selected_job) and not job and is_running,
         lambda j=selected_job: _start_data_job(screenState, data, f'restarting {j}',
                                                lambda job_name=j: SERVICES.index_job_restart(job_name),
                                                job_keys, 'INDEX')),
    ])
    _service_note(win, screenState, pos, main_win_size,
                  "space & time: ~120 MB cache | ~10-45 s, runs automatically every 5-10 m after catalog or puzzle changes.")
    screenState.help_notes.append("the service makes the puzzle index again by itself: after a new catalog "
                                  "(roto and the service started again) or when new puzzles have unknown mods")


CATALOG_SOURCES_LEGEND = ['source', 'state', 'repo']
CATALOG_OUTPUT_ROWS = 6  # the lines of the job's output under its buttons, while it runs or after it


def catalog_source_rows(status: dict) -> list:
    """The rows of the CATALOG tab: [source, state, repo], the ones to build first"""
    sources = (status or {}).get('sources', [])
    order = {state: i for i, state in enumerate(PUZ.CATALOG_TO_BUILD_STATES)}
    return [[s['name'], s['state'], s.get('repo', '')]
            for s in sorted(sources, key=lambda s: (order.get(s['state'], len(order)), s['name']))]


def start_catalog_check(screenState: ScreenState, data: dict, upstream: bool):
    """The builder's status in a thread (rule 6); the tab shows "checking" meanwhile"""
    data['checking'] = True

    def run():
        try:
            PUZ.check_catalog(upstream)
            data['check_message'] = None
        except Exception as e:
            data['check_message'] = f"the check failed: {e}"
        finally:
            data['checking'] = False
    _start_screen_thread(screenState, 'catalog check', run)


def catalog_section(win, screenState: ScreenState, keyboardState, main_scope: Scope, data: dict,
                    pos: UIgraph.Point, main_win_size: UIgraph.Point):
    """The CATALOG tab: the state of the puzzle catalog (PUZ.check_catalog, checked by the service
    too) as a table of properties: what is to build or assemble, when it was checked, the job and
    its result; the buttons check, build and assemble (PUZ.CATALOG_JOB, in its own process); the
    job's output; the sources"""
    status = PUZ.read_catalog_status()
    if status is None and not data.get('checking') and not data.get('first_check'):
        data['first_check'] = True
        start_catalog_check(screenState, data, False)
    job = PUZ.CATALOG_JOB
    if data.get('job_seen') and not job.running():  # the job ended: its result, then a check
        data['job_seen'] = False
        code = job.poll()
        data['job_message'] = ("done: start roto and the service again to load the new catalog" if code == 0
                               else f"{job.step} failed (exit {code}): see {CONF.CATALOG_LOG}")
        start_catalog_check(screenState, data, True)
    to_build = PUZ.catalog_to_build(status)

    rows = [['catalog', PUZ.catalog_summary(status)]]
    if status:
        rows += [['checked', UTILS.timestamp_to_date(status['checked_at'])],
                 ['source repos checked', UTILS.timestamp_to_date(status['upstream_at']) if status.get('upstream_at')
                  else 'not yet']]
    if job.running():
        data['job_seen'] = True
        rows.append(['job', f"{job.step} running since {UTILS.timestamp_to_date(job.started_at)}..."])
    elif data.get('checking'):
        rows.append(['job', 'checking the catalog and the source repos...'])
    message = data.get('job_message') or data.get('check_message')
    if message:
        rows.append(['last action', message])
    pos = tab_properties(win, screenState, keyboardState, main_scope, 'catalog_state', rows, pos, main_win_size)

    job_action = data.get('job')
    job_keys = ('job', 'message', 'checked_at')
    idle = not job_action and not job.running() and not data.get('checking')

    def open_catalog_banner():
        banner_scope = ELEMENTS.confirm_banner_scope(screenState, main_scope, 'catalog_build_banner')
        banner_scope.cursor_x = 1  # cancel is selected when the banner opens
        screenState.activeScope = banner_scope

    def start_assemble():
        try:
            job.start('assemble')
            data['job_seen'], data['job_message'] = True, None
        except Exception as e:
            data['job_message'] = f"not started: {e}"

    build_label = f"build {len(to_build)} sources" if to_build else 'build'
    pos = _service_buttons(win, screenState, main_scope, pos, main_win_size, [
        ('refresh', idle, lambda: start_catalog_check(screenState, data, True)),
        (build_label, idle and bool(to_build), open_catalog_banner),
        ('assemble', idle and bool(status and status.get('assemble') and not to_build), start_assemble),
        ('stop', not job_action and job.running(),
         lambda: _start_data_job(screenState, data, 'stopping the catalog job', job.stop, job_keys, 'CATALOG')),
    ])
    pos = _service_note(win, screenState, pos, main_win_size,
                        "space & time: <1 MB/mo | checks every 10 m (repos every 24 h); "
                        "builds compile source repos (minutes to hours).")

    # the job's output while it runs and after it, then the sources, the ones to build first
    if job.running() or data.get('job_message'):
        output = [[line] for line in job.output(CATALOG_OUTPUT_ROWS)] or [['-']]
        height = min(len(output) + 4, main_win_size.y - pos.y - 2)
        if height >= 5:
            ELEMENTS.create_table(win, screenState, main_scope, "catalog_output",
                                  ELEMENTS.TableSource(output, list(range(len(output))), None),
                                  ELEMENTS.TableLook([f"output ({CONF.CATALOG_LOG})"],
                                                     widths=[last_column_width(main_win_size, [])]),
                                  pos, UIgraph.Point(main_win_size.x - 2, height), keyboardState, None)
            pos += UIgraph.Point(0, height + 1)
    rows = catalog_source_rows(status)
    height = main_win_size.y - pos.y - 2
    if rows and height >= 5:
        ELEMENTS.create_table(win, screenState, main_scope, "catalog_sources",
                              ELEMENTS.TableSource(rows, [r[0] for r in rows], None),
                              ELEMENTS.TableLook(CATALOG_SOURCES_LEGEND,
                                                 widths=[28, 26, last_column_width(main_win_size, [28, 26])]),
                              pos, UIgraph.Point(main_win_size.x - 2, height), keyboardState, None)

    def banner():
        wrap = min(70, main_win_size.x - 12)  # the banner does not wrap its lines
        lines = [f"Build {len(to_build)} sources of the catalog?"] + [line for paragraph in (
            f"{', '.join(to_build[:8])}{' and more' if len(to_build) > 8 else ''}: their repos are fetched and "
            "their new versions compiled (minutes; hours for a source never built), then the catalog is "
            "assembled: the files of resources/puzzles/catalog/puzzles change in the repo.",
            "Start roto and the service again after it, to load the new catalog.") for line in textwrap.wrap(paragraph, wrap)]
        if ELEMENTS.create_confirm_banner(win, screenState, main_scope, 'catalog_build_banner', lines, 'build',
                                          fit=True, C_confirm=screenState.colors['orange_ee'],
                                          C_cancel=screenState.colors['yellow_bee'],
                                          C_button_text=screenState.colors['background']):
            try:
                job.start('build', to_build)
                data['job_seen'], data['job_message'] = True, None
            except Exception as e:
                data['job_message'] = f"not started: {e}"
    screenState.help_notes.append("the service checks the catalog every 10 minutes, and the source repos for "
                                  "new commits once a day; it never builds: a build changes files of the repo")
    screenState.help_notes.append("a source to build: never built, its entry or the engine changed, or new "
                                  "commits in its repo; after a build the catalog is assembled")
    return banner


def scopeAction_open_screen(name: str, screen):
    """The action of a button that opens another screen (esc comes back to the button)"""
    def open_screen(scope: Scope, screenState: ScreenState, *args):
        return open_child_screen(scope, screenState, name, screen)
    return open_screen


def splash_section(win, screenState: ScreenState, keyboardState, main_scope: Scope, data: dict,
                   pos: UIgraph.Point, main_win_size: UIgraph.Point):
    """The SPLASH tab: Splash (the offers of the network, run by the service): uniform controls
    (install / start / stop / restart / uninstall)."""
    manager = SERVICES.SPLASH_MANAGER

    def load():
        try:
            return {'offers': WDB.splash_offer_count()}
        except Exception:
            return {'offers': None}  # no count, no error: the row shows -

    reload_in_thread(screenState, data, 'splash offers', load, SERVICES_RELOAD, ('loading', 'read_at', None))
    binary, managed = manager.find_binary(), manager.managed_binary()
    state = (read_service_status() or {}).get('jobs', {}).get('splash', 'no service running')
    external = state.startswith('using the Splash outside')
    running = state.startswith('running')
    wanted = SERVICES.splash_wanted()
    job, job_keys = data.get('job'), ('job', 'message', 'read_at')
    offers = data.get('offers')
    if main_win_size.y <= 24:
        rows = [['Splash', f"{state} (autostart {'on' if wanted else 'off'})"],
                ['saved offers', f"{offers:,}" if offers is not None else '-']]
    else:
        rows = [['Splash', state],
                ['autostart', 'on' if wanted else 'off'],
                ['saved offers', f"{offers:,}" if offers is not None else '-']]
    if job or data.get('message'):
        rows.append(['job', f"{job}..."] if job else ['last action', data['message']])
    pos = tab_properties(win, screenState, keyboardState, main_scope, 'splash_state', rows, pos, main_win_size)
    can_control = bool(binary) and not job and not external
    service_btns = [
        ('start', can_control and not (running or wanted),
         lambda: _start_data_job(screenState, data, 'starting Splash', SERVICES.splash_turn_on,
                                 job_keys, 'SPLASH')),
        ('stop', can_control and (running or wanted),
         lambda: _start_data_job(screenState, data, 'stopping Splash', SERVICES.splash_turn_off,
                                 job_keys, 'SPLASH')),
        ('restart', can_control and (running or wanted),
         lambda: _start_data_job(screenState, data, 'restarting Splash', SERVICES.splash_restart,
                                 job_keys, 'SPLASH')),
    ]
    install_btns = [
        ('install', not job and not binary, None,
         scopeAction_open_screen("services_install Splash", screen_splash_install)),
        ('uninstall', not job and managed is not None, None,
         scopeAction_open_screen("services_uninstall Splash", screen_splash_uninstall)),
    ]
    install_text = (f"{binary} (managed by roto)" if managed is not None
                    else f"{binary} (system PATH)" if binary
                    else 'not installed')
    note_text = "space & network: ~30-100 MB/mo | P2P + binary — Splash peers see your IP address."
    short_screen = (main_win_size.y - pos.y) < 16
    g1_w = sum(len(b[0]) + 8 for b in service_btns) + 2 * (len(service_btns) - 1)
    g2_w = sum(len(b[0]) + 8 for b in install_btns) + 2 * (len(install_btns) - 1)
    side_by_side = short_screen and (pos.x + g1_w + 5 + g2_w <= main_win_size.x - 2)
    if side_by_side:
        _service_buttons(win, screenState, main_scope, pos, main_win_size, service_btns, gap=2)
        x_sep = pos.x + g1_w + 2
        P_sep = UIgraph.addCustomColorTuple((screenState.colors["mid_gray"], screenState.colors["background"]),
                                            screenState.cursesColors)
        for r in range(3):
            if pos.y + r < main_win_size.y - 1:
                put_text(win, UIgraph.Point(x_sep, pos.y + r), '┃', P_sep, bold=True)
        _service_buttons(win, screenState, main_scope, UIgraph.Point(x_sep + 3, pos.y), main_win_size,
                         install_btns, gap=2)
        pos = UIgraph.Point(pos.x, pos.y + 4)
        _service_note(win, screenState, pos, main_win_size, f"{note_text}  installation: {install_text}")
    else:
        pos = _service_buttons(win, screenState, main_scope, pos, main_win_size, service_btns)
        pos = _service_note(win, screenState, pos, main_win_size, note_text)
        if main_win_size.y - pos.y >= 10:
            pos = state_row(win, screenState, keyboardState, main_scope, 'splash_install_state',
                            [['installation', install_text]], pos, main_win_size)
        else:
            screenState.help_notes.append(f"installation: {install_text}")
        _service_buttons(win, screenState, main_scope, pos, main_win_size, install_btns)
    screenState.help_notes.append("Splash: the offers of the network, received by the service and saved; "
                                  "view them from the main menu: offers")


def scout_section(win, screenState: ScreenState, keyboardState, main_scope: Scope, data: dict,
                  pos: UIgraph.Point, main_win_size: UIgraph.Point):
    """The NODE SCOUT tab: what the scout does (a table of properties), and uniform start (after
    a confirm banner) / stop / restart controls."""
    def load():
        return {'status': SCOUT.scout_status(), 'on': SCOUT.scout_wanted()}

    reload_in_thread(screenState, data, 'the node scout', load, SERVICES_RELOAD, ('loading', 'read_at', 'error'),
                     error="not read: {e}")
    status, job, job_keys = data.get('status'), data.get('job'), ('job', 'message', 'read_at')
    turned_on = data.get('on') or status is not None  # also a scout started by hand: the button stops it
    rows = scout_job_rows(status, turned_on) if 'on' in data else [['scout', 'loading...']]
    if data.get('error'):
        rows.append(['error', data['error']])
    if job or data.get('message'):
        rows.append(['job', f"{job}..."] if job else ['last action', data['message']])
    pos = tab_properties(win, screenState, keyboardState, main_scope, 'scout_state', rows, pos, main_win_size)
    ready = 'on' in data and not job

    def open_scout_banner():
        banner_scope = ELEMENTS.confirm_banner_scope(screenState, main_scope, 'scout_banner')
        banner_scope.cursor_x = 1  # cancel is selected when the banner opens
        screenState.activeScope = banner_scope

    pos = _service_buttons(win, screenState, main_scope, pos, main_win_size, [
        ('start', ready and not turned_on, open_scout_banner),
        ('stop', ready and turned_on,
         lambda: _start_data_job(screenState, data, 'stopping the scout', SCOUT.scout_turn_off, job_keys, 'SCOUT')),
        ('restart', ready and turned_on,
         lambda: _start_data_job(screenState, data, 'restarting the scout', SCOUT.scout_restart, job_keys, 'SCOUT')),
    ])
    _service_note(win, screenState, pos, main_win_size,
                  "space & network: ~5-15 MB/mo | runs 1 h every 5 h (~100 peers, listen-only) — "
                  "peers see your IP address.")

    def banner():
        wrap = min(70, main_win_size.x - 12)  # the banner does not wrap its lines
        lines = ["Start the node scout?"] + [line for paragraph in (
            f"It connects to other full nodes from this computer, up to {SCOUT.SCOUT_TARGET + SCOUT.SCOUT_LOOKS} at the same "
            f"time, for {SCOUT.SCOUT_ROUND_S // 60} minutes every {SCOUT.SCOUT_EVERY_S // 3600} hours: they see your IP address, "
            "as they do with your node.", "It only listens: it sends no block and no transaction.",
            "The service runs it, also after roto is closed: it stops with the service and starts again with it, "
            "until you stop it here.") for line in textwrap.wrap(paragraph, wrap)]
        if ELEMENTS.create_confirm_banner(win, screenState, main_scope, 'scout_banner', lines, 'start', fit=True,
                                          C_confirm=screenState.colors['orange_ee'], C_cancel=screenState.colors['chia_green'],
                                          C_button_text=screenState.colors['background']):
            _start_data_job(screenState, data, 'starting the scout', SCOUT.scout_turn_on, job_keys, 'SCOUT')
    screenState.help_notes.append(SCOUT_ABOUT)
    screenState.help_notes.append("what it found: full node, node scout")
    return banner


# --- the 2-page services setup wizard -------------------------------------------------------------

SETUP_SERVICES = [
    (SERVICES.SERVICE_BACKGROUND, 'background service', 'local process', '~0 MB/mo',
     'keeps running after roto quits', True,
     "Runs a detached background process (db/runtime/services.lock) so enabled scanners, Splash, and the node scout "
     "keep collecting data even after you close rototiller. Required for Splash offers and node scout. "
     "You can start, stop, or restart it anytime in services -> overview."),
    (SERVICES.SERVICE_LIVE_SCANNERS, 'live chain & mempool', 'local node DB', '~150-300 MB/mo',
     'puzzles, TAILs, prices, mempool tx', True,
     "Follows every new block and mempool transaction from your local Chia full node (read-only). Updates "
     "live puzzle counts, TAIL mints/melts, CAT trade prices, and spend bundles. No external network traffic. "
     "Uses roughly 150-300 MB per month depending on chain activity; retention is managed in storage."),
    (SERVICES.SERVICE_LOG_ARCHIVE, 'chia log archive', 'local disk', '~20-50 MB/mo',
     'compresses rotated chia logs', True,
     "Compresses rotated Chia debug.log files into indexed gzip chunks under db/chia_log/ so live log search "
     "and error/warning heatmaps can query historical logs quickly. Local disk only; no network activity."),
    (SERVICES.SERVICE_ONLINE_METADATA, 'CAT names & catalog', 'HTTPS (1h / 24h)', '<1 MB/mo',
     'Dexie, Spacescan, GitHub checks', True,
     "Periodically fetches CAT tickers and names from Dexie and Spacescan (every hour) and checks puzzle "
     "catalog upstream repositories for new commits (once a day). Only makes outbound HTTPS requests; never "
     "builds or modifies catalog files automatically."),
    (SERVICES.SPLASH_AUTOSTART, 'Splash offers', 'P2P + binary', '~30-100 MB/mo',
     'live offers, exposes IP', False,
     "Connects to the Splash peer-to-peer network to receive live Chia offers and check their on-chain status. "
     "Downloads the official Splash binary from GitHub into your user data directory (no sudo required). "
     "Peers will see your IP address. Offers are stored in db/DBiller_splash_offers.db."),
    (SCOUT.SCOUT_ON, 'node scout', 'P2P (~100 peers)', '~5-15 MB/mo',
     'peer timing, exposes IP', False,
     "Connects to other Chia full nodes (~100 peers for 1 hour every 5 hours) to measure block propagation "
     "delay and identify nodes closest to farmers. Listen-only: sends no blocks or transactions. Other nodes "
     "will see your IP address. Results are stored in db/DBiller_nodes.db."),
]

SETUP_SCANS = [
    ('puzzles', 'puzzles full scan', '~1-2 hours', '~250-350 MB',
     'all puzzle counts & spend heatmaps',
     "Scans historical blocks from height 0 to the current tip using worker processes (PUZZLE_SCAN_WORKERS) "
     "to populate complete puzzle counts and spend heatmaps. High CPU usage while running. Can be stopped "
     "and resumed anytime from services -> chain scanners -> PUZZLES."),
    ('tails', 'TAILs full scan', '~30-60 min', '~15-30 MB',
     'complete CAT list & supplies',
     "Scans historical blocks for CAT eve spends and TAIL runs to build the complete CAT registry and total "
     "supply numbers. Moderate-to-high CPU usage while running. Can be stopped and resumed anytime from "
     "services -> chain scanners -> TAILS."),
    ('prices', 'prices full scan', '~1-2 hours', '~400-600 MB',
     'CAT price history & 30d/1y volume',
     "Scans historical blocks for TibetSwap, Forge, and offer CAT trades to build full price history, candle "
     "charts, and 30d/1y trading volumes. High CPU usage while running. Can be stopped and resumed anytime "
     "from services -> chain scanners -> PRICES."),
]


def setup_toggle_service(selected: dict, key: str) -> dict:
    """Toggle a service key in the setup wizard selection, enforcing dependencies with background service."""
    updated = dict(selected)
    new_val = not bool(updated.get(key, False))
    updated[key] = new_val
    if new_val and key in (SERVICES.SPLASH_AUTOSTART, SCOUT.SCOUT_ON):
        updated[SERVICES.SERVICE_BACKGROUND] = True
    elif not new_val and key == SERVICES.SERVICE_BACKGROUND:
        updated[SERVICES.SPLASH_AUTOSTART] = False
        updated[SCOUT.SCOUT_ON] = False
    return updated


def _apply_services_setup(screenState: ScreenState, main_scope: Scope, selected_services: dict,
                          selected_scans: dict, first_start: bool):
    """Persist setup choices, start/stop enabled services and selected full scans, then navigate."""
    for key, *_ in SETUP_SERVICES:
        CONF.save_setting(key, bool(selected_services.get(key, False)))
    CONF.save_setting(SERVICES.SERVICES_CONFIGURED, True)

    def start_all():
        if first_start:
            SERVICES.start_enabled_services()
        else:
            if selected_services.get(SERVICES.SERVICE_BACKGROUND):
                SERVICES.SERVICE.ensure()
            elif SERVICES.SERVICE.roto_started_pid() is not None:
                SERVICES.SERVICE.stop_started()
            if not selected_services.get(SCOUT.SCOUT_ON):
                SCOUT.scout_turn_off()
        if selected_scans.get('puzzles') and not SCAN.FULL_SCAN.state()['running']:
            SCAN.FULL_SCAN.start(SCAN.CATALOG, False, CONF.PUZZLE_SCAN_WORKERS)
        if selected_scans.get('tails') and not SCAN.TAIL_FULL_SCAN.state()['running']:
            SCAN.TAIL_FULL_SCAN.start(False, CONF.PUZZLE_SCAN_WORKERS)
        if selected_scans.get('prices') and not PRICE.FULL_SCAN.state()['running']:
            PRICE.FULL_SCAN.start(False, CONF.PUZZLE_SCAN_WORKERS)

    _start_screen_thread(screenState, 'applying services setup', start_all)

    dest = main_scope.data.get('next_scope') if first_start else main_scope.parent_scope
    if selected_services.get(SERVICES.SPLASH_AUTOSTART) and SERVICES.SPLASH_MANAGER.find_binary() is None:
        install_parent = dest if dest is not None else main_scope
        open_child_screen(install_parent, screenState, 'setup_install_splash', screen_splash_install)
        return
    if dest is not None:
        screenState.activeScope = dest


def screen_services_setup(stdscr, keyboardState, screenState: ScreenState, fullNodeState: FullNodeState, figlet=False):
    """Two-page services setup wizard popup (1/2: background services, 2/2: optional historical chain scans)."""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    data = main_scope.data
    first_start = bool(data.get('first_start'))
    page = data.setdefault('page', 0)

    if 'selected_services' not in data:
        data['selected_services'] = {
            key: SERVICES.service_enabled(key, default)
            for key, _, _, _, _, default, _ in SETUP_SERVICES
        }
    if 'selected_scans' not in data:
        data['selected_scans'] = {key: False for key, *_ in SETUP_SCANS}

    # Draw the parent screen underneath (services menu or intro) without forwarding keys to it
    bg_scope = main_scope.parent_scope
    if bg_scope is not None and bg_scope.screen is not None and bg_scope.screen is not screen_services_setup:
        saved_active = screenState.activeScope
        screenState.activeScope = bg_scope
        bg_scope.screen(stdscr, KeyboardState(), screenState, fullNodeState)
        screenState.activeScope = saved_active
        screenState.footer_text = ''
        screenState.help_notes.clear()
        screenState.pending_action.clear()
    else:
        bg_win = createFullSubWin(stdscr, screenState, screenState.screen_size.y, screenState.screen_size.x)
        bg_win.bkgd(' ', curses.color_pair(screenState.colorPairs["body"]))

    screenState.scope_exec_args = [screenState]
    main_scope.update_2d()

    scr_w, scr_h = screenState.screen_size.x, screenState.screen_size.y
    avail_h = max(10, scr_h - 2)
    pop_w = min(max(76, min(116, int(scr_w * 0.84))), scr_w - 2)
    pop_h = min(27 if page == 0 else 24, avail_h)
    pop_y = 1 + max(0, (avail_h - pop_h) // 2)
    pop_x = max(0, (scr_w - pop_w) // 2)
    popup = stdscr.subwin(pop_h, pop_w, pop_y, pop_x)
    P_banner = screenState.colorPairs["copy_banner"]
    C_popup = screenState.colors['tab_softer']
    popup.bkgd(' ', curses.color_pair(P_banner))
    for i in range(pop_h - 1):
        try:
            ELEMENTS.create_text(popup, UIgraph.Point(0, i), ' ' * pop_w, P_banner, False)
        except curses.error:
            pass

    title = ('services setup (1/2) — background services' if page == 0
             else 'services setup (2/2) — historical chain scans')
    pop_size = UIgraph.Point(pop_w, pop_h)
    pos = UIgraph.Point(2, 1)
    inner_w = pop_w - 4
    max_bottom = pop_h - 1
    ELEMENTS.create_text_double_space(popup, screenState, pos, fit_text(title, inner_w - 2),
                                      screenState.colorPairs["xch"], C_popup, 3, True, inv_color=False)
    pos += UIgraph.Point(0, 3)

    if page == 0:
        table_name = 'setup_services_table'
        selected = data['selected_services']
        rows = [['[x]' if selected.get(key) else '[ ]', label, scope, space, summary]
                for key, label, scope, space, summary, _, _ in SETUP_SERVICES]
        keys = [key for key, *_ in SETUP_SERVICES]
        legend = ['on', 'service', 'scope / network', 'space / month', 'summary']
        fixed = [5, 22, 18, 16]
        widths = fixed + [last_column_width(pop_size, fixed)]
        details = {key: (label, space, detail) for key, label, _, space, _, _, detail in SETUP_SERVICES}
        buttons_spec = [('next: chain scans', 'next'),
                        ('start with none' if first_start else 'save', 'none' if first_start else 'save')]

        def on_toggle(scope: Scope, _ss: ScreenState, key: str = None):
            if key in keys:
                data['selected_services'] = setup_toggle_service(data['selected_services'], key)
            return scope
    else:
        table_name = 'setup_scans_table'
        selected = data['selected_scans']
        running_map = {}
        try:
            running_map = {
                'puzzles': SCAN.FULL_SCAN.state().get('running', False),
                'tails': SCAN.TAIL_FULL_SCAN.state().get('running', False),
                'prices': PRICE.FULL_SCAN.state().get('running', False),
            }
        except Exception:
            pass
        rows = [['[x]' if selected.get(key) else '[ ]', label, est_time, disk,
                 f"{summary} (running)" if running_map.get(key) else summary]
                for key, label, est_time, disk, summary, _ in SETUP_SCANS]
        keys = [key for key, *_ in SETUP_SCANS]
        legend = ['on', 'scan', 'est. time', 'disk space', 'what it fills']
        fixed = [5, 20, 14, 14]
        widths = fixed + [last_column_width(pop_size, fixed)]
        details = {key: (label, disk, detail) for key, label, _, disk, _, detail in SETUP_SCANS}
        buttons_spec = [('back', 'back'), ('save and start', 'save')]

        def on_toggle(scope: Scope, _ss: ScreenState, key: str = None):
            if key in keys:
                data['selected_scans'][key] = not bool(data['selected_scans'].get(key, False))
            return scope

    table_h = min(len(rows) + 4, max(5, max_bottom - pos.y - 8))
    table_scope = ELEMENTS.create_table(popup, screenState, main_scope, table_name,
                                        ELEMENTS.TableSource(rows, keys, None),
                                        ELEMENTS.TableLook(legend, widths=widths, C_outside=C_popup),
                                        pos, UIgraph.Point(inner_w, table_h), keyboardState, on_toggle)
    if screenState.activeScope is table_scope:
        screenState.footer_text += "| toggle=space/enter "
        if ' ' in keyboardState.keys and keys:
            on_toggle(table_scope, screenState, keys[table_scope.cursor % len(keys)])
    pos += UIgraph.Point(0, table_h + 1)

    # Dynamic explanation block for the selected row
    if keys:
        sel_key = keys[table_scope.cursor % len(keys)]
        sel_label, sel_space, sel_detail = details[sel_key]
        detail_space = max(0, max_bottom - pos.y - 4)
        if detail_space >= 2:
            header = f"{sel_label}  ({sel_space})"
            put_text(popup, pos, fit_text(header, inner_w - 2), P_banner, bold=True)
            wrap_w = max(20, inner_w - 4)
            wrapped = textwrap.wrap(sel_detail, wrap_w)[:max(0, detail_space - 1)]
            for i, line in enumerate(wrapped, start=1):
                put_text(popup, pos + UIgraph.Point(2, i), line, P_banner)
            pos += UIgraph.Point(0, 1 + len(wrapped) + 1)

    # Action buttons row
    btn_y = min(pos.y, max(0, max_bottom - 3))
    widths_btn = [len(label) + 8 for label, _ in buttons_spec]
    places = flow_places(widths_btn, UIgraph.Point(pos.x, btn_y), pop_w - 2, gap=3)
    for (label, action), place in zip(buttons_spec, places):
        btn = ELEMENTS.create_button(popup, screenState, main_scope, label, place,
                                     custom_scope_function=ScopeActions.press_enter, button_type='execution',
                                     C_background=C_popup, C_button=screenState.colors['chia_green'],
                                     C_text=screenState.colors['white'], C_selection=screenState.colors['gray'])
        if btn.data.pop('pressed_enter', False):
            if action == 'next':
                data['page'] = 1
                screenState.activeScope = main_scope
            elif action == 'back':
                data['page'] = 0
                screenState.activeScope = main_scope
            elif action == 'none':
                empty = {key: False for key, *_ in SETUP_SERVICES}
                _apply_services_setup(screenState, main_scope, empty, {}, first_start)
            elif action == 'save':
                _apply_services_setup(screenState, main_scope, data['selected_services'],
                                      data['selected_scans'], first_start)

    if first_start:
        screenState.help_notes.append("choose the services to run on startup; nothing starts until you confirm")
    else:
        screenState.help_notes.append("changes are saved to db/user/settings.json and applied right away")


# --- the node scout screen: what SCOUT.scout_* finds about the nodes of the network ---------------

SCOUT_TABS = ['NODES', 'FARMERS', 'BLOCKS', 'MAP', 'NETWORK']
SCOUT_ORDERS = ['best', 'delay', 'first', 'ping', 'uptime']  # o goes to the next one
SCOUT_MAP_TABLE = 4 + 6  # the rows of the table under the map: the areas scroll in it
SCOUT_RELOAD = 10  # s: the scout writes this often
SCOUT_MAX_ROWS = 2_000  # rows in a table: the first ones in its order; the search looks in all
SCOUT_LEGENDS = {
    'NODES': ['node', 'delay', 'first', 'doors', 'ping', 'uptime', 'region', 'version', 'blocks', 'timed', 'seen', 'state'],
    'FARMERS': ['farmer', 'blocks', 'share', 'first to announce', 'second', 'third'],
    'BLOCKS': ['height', 'seen', 'first to announce', 'lead', 'nodes', 'transactions', 'farmer'],
    'MAP': ['region', 'sampled nodes', 'synced', 'delay', 'fastest', 'its delay'],
    'NETWORK': ['property', 'value']}
SCOUT_WIDTHS = {'NODES': [24, None, None, None, None, 12, None, 12, None, None, None, None],
                'FARMERS': [None, None, None, 30, 24, 24],
                'BLOCKS': [None, None, 26, None, None, None, None],
                'MAP': [20, None, None, None, 24, None]}
SCOUT_ABOUT = ("the node scout looks for the nodes that are the best at propagating blocks and the closest to the farmers: it "
               "connects to the full nodes of the network and times which ones announce each new block first")
SCOUT_HELP = {
    'NODES': ["delay: how long after the first node it has a new block (median, without the trip to us): low is near the farmers",
              "first: the share of the blocks with transactions, of the last 7 days, that it announced first",
              "doors: the share of these blocks made by the farmers it is the door of: first with 40% or more of a farmer's blocks",
              "uptime: how much of the last day, week and month it answered, of the time we looked; - until a day of it",
              "best: the order by delay, with a bonus for the share of first; gray: not timed yet, or it did not answer lately"],
    'FARMERS': ["blocks: the ones with transactions that paid a fee, of the last 7 days: some big farmers make empty ones",
                "door: a node that announces first 40% or more of the farmer's blocks (at least 3): probably next to it"],
    'BLOCKS': ["lead: how long before the second node the first one announced it; nodes: how many announced it"],
    'MAP': ["on the map: avg, the median delay, and best, the one of the fastest node; azure or green: the shortest delay on the map, white: the longest",
            "the place is the one of the address, so it is rough; a big map shows smaller areas",
            "sampled nodes: the ones that answered our scout in the last 30 days, not all the nodes there"],
    'NETWORK': ["the nodes that accept connections, seen in the last 2 days: the ones behind a router are not counted"]}


def ms_text(ms) -> str:
    return '-' if ms is None else f"{ms / 1000:.1f} s" if ms >= 10_000 else f"{ms:,.0f} ms"


def scout_job_rows(status: dict, turned_on: bool) -> list:
    """What the scout does now: the NODE SCOUT tab of services, and the first rows of NETWORK"""
    if status is None:
        rows = [['scout', 'on, not running: the service starts it' if turned_on else 'off']]
    elif not status:
        rows = [['scout', 'starting...']]
    elif status['next_round']:
        rows = [['scout', f"waiting, the next round at {datetime.fromtimestamp(status['next_round']):%H:%M}"]]
    else:
        ends = '' if status['round_ends'] == float('inf') else f", until {datetime.fromtimestamp(status['round_ends']):%H:%M}"
        rows = [['scout', f"running{ends}"],
                ['connections', f"{status['timing']} of {status['target']} nodes timed, {status['looking']} looked at"]]
    if status:
        rows += [['this round' if not status['next_round'] else 'last round',
                  f"{status['looked']:,} nodes looked at, {status['timed']:,} timed, {status['blocks']:,} blocks"],
                 ['known addresses', f"{status['addresses']:,}"]]
        if status['error']:
            rows.append(['error', status['error']])
    return rows


def scout_state_rows(status: dict, view: dict, turned_on: bool = False) -> list:
    """The rows of the NETWORK tab: what the scout does, then the network it found"""
    now = time.time()
    rows = scout_job_rows(status, turned_on)

    nodes = [n for n in view['nodes'] if n['seen'] > now - 2 * 86_400 and not n['ours']]
    ours = next((n for n in view['nodes'] if n['ours']), None)
    if ours:
        rows.append(['our node', f"delay {ms_text(ours['delay_ms'])}, first with {ours['first_share']:.1%} of the blocks"])
    if not nodes:
        return rows
    total = len(nodes)
    heights = [n['behind'] for n in nodes if n['behind'] is not None]
    synced = sum(behind <= SCOUT.SCOUT_BEHIND for behind in heights)
    v6 = sum(':' in n['host'] for n in nodes)
    followed = [n['uptime'] for n in nodes if n['uptime']]
    reliable = sum(week >= SCOUT.SCOUT_RELIABLE for _, week, _ in followed)
    rows += [['nodes that answer', f"{total:,}, seen in the last 2 days"],
             ['addresses', f"{total - v6:,} IPv4, {v6:,} IPv6"],
             ['reliable', f"{reliable:,} of {len(followed):,} ({reliable / len(followed):.0%}), up {SCOUT.SCOUT_RELIABLE:.0%} of the last week"
              if followed else 'not known yet: a node is followed for a day first'],
             ['left at once', f"{total - len(heights):,}, before they said their height: probably no free place"]]
    if heights:
        rows.append(['synced', f"{synced:,} of {len(heights):,} ({synced / len(heights):.0%})"])
    for label, key in (('delay', 'delay_ms'), ('ping', 'rtt_ms')):
        values = sorted(n[key] for n in nodes if n[key] is not None)
        if values:
            low, middle, high = (ms_text(values[int(len(values) * p)]) for p in (0.1, 0.5, 0.9))
            rows.append([label, f"median {middle}, 10% under {low}, 10% over {high} ({len(values):,} nodes)"])
    for title, texts in (('regions', [SCOUT.REGION_NAMES[n['region']] for n in nodes]),
                         ('versions', [n['version'] or '-' for n in nodes])):
        rows.append([ELEMENTS.TableSection(title, tree=True), ''])
        rows += [[text, f"{n:,} ({n / total:.0%})"] for text, n in Counter(texts).most_common(10)]
    return rows


MAP_DELAY_LINES = ('delay', 'best')  # what the lines of a place on the map show (scout_regions, SCOUT.MAP_TAGS)
MAP_DELAY_STEPS = 8  # the colors of each line


def scout_regions(view: dict, areas: bool = False) -> list:
    """What the MAP tab shows: a dict for each region, or area, the one with most nodes first: place (its
    key), name, nodes, synced (a share, None: not known), delay (the median), fastest (its node), best (its delay)"""
    names = {area: values[0] for area, values in SCOUT.AREAS.items()} if areas else SCOUT.REGION_NAMES
    by_region = {}
    for n in view['nodes']:
        if not n['ours']:
            by_region.setdefault(n['area' if areas else 'region'], []).append(n)
    regions = []
    for place, nodes in sorted(by_region.items(), key=lambda item: -len(item[1])):
        heights = [n['behind'] for n in nodes if n['behind'] is not None]
        timed = [n for n in nodes if n['delay_ms'] is not None]
        fastest = min(timed, key=lambda n: n['delay_ms'], default=dict(name=None, delay_ms=None))
        regions.append(dict(place=place, name=names.get(place, 'not known'), nodes=len(nodes),
                            synced=sum(b <= SCOUT.SCOUT_BEHIND for b in heights) / len(heights) if heights else None,
                            delay=SCOUT.scout_median([n['delay_ms'] for n in timed]),
                            fastest=fastest['name'], best=fastest['delay_ms']))
    return regions


def scout_region_rows(view: dict, areas: bool = False) -> list:
    """The rows of the MAP tab, from scout_regions"""
    return [[r['name'], f"{r['nodes']:,}", '-' if r['synced'] is None else f"{r['synced']:.0%}", ms_text(r['delay']),
             SCOUT.scout_short(r['fastest']), ms_text(r['best'])] for r in scout_regions(view, areas)]


def map_delay_scales(regions: list) -> list:
    """The shortest and the longest delay of the places on the map, for each of its lines: the first and the
    last color; None without delays"""
    scales = []
    for line in MAP_DELAY_LINES:
        delays = [r[line] for r in regions if r['place'] != '?' and r[line] is not None]
        scales.append((min(delays), max(delays)) if delays else None)
    return scales


def map_delay_step(ms: float, scale: tuple) -> int:
    """The color of a delay on the map: its step on the scale of its line"""
    low, high = scale
    return round((ms - low) / (high - low) * (MAP_DELAY_STEPS - 1)) if high > low else 0


def map_delay_pairs(screenState) -> list:
    """The pairs of the delays on the map, for each of its lines (the median, the best): dark text on each step
    from azure, or green, a short one, to white"""
    return [[UIgraph.addCustomColorTuple_FAST((COLORS.RGB['background'], tuple(color)), screenState.cursesColors)
             for color in HEAT.make_ramp(seeds, MAP_DELAY_STEPS)] for seeds in (COLORS.NODE_DELAY, COLORS.NODE_BEST_DELAY)]


def create_node_map(win, screenState, pos: UIgraph.Point, width: int, columns: int, regions: list):
    """The world, this wide, with the median delay of the nodes of each region or area (scout_regions) on
    it, over the best one, in the middle of width, under a half line that wide: the top border of the tables (it goes
    under the tabs)"""
    P_border = UIgraph.addCustomColorTuple((screenState.colors['tab_soft'], screenState.colors['background']),
                                           screenState.cursesColors)
    put_text(win, pos, '▄' * width, P_border)
    pos += UIgraph.Point((width - columns) // 2, 0)
    for y, line in enumerate(SCOUT.world_map(columns), 1):
        put_text(win, pos + UIgraph.Point(0, y), line, screenState.colorPairs['menu_title'])
    shown = {r['place']: r for r in regions if r['place'] != '?'}
    marks = [(place, ms_text(r['delay']), ms_text(r['best'])) for place, r in shown.items()]
    P_delays, scales = map_delay_pairs(screenState), map_delay_scales(regions)
    for y, x, text, line, place in SCOUT.map_labels(marks, columns):
        step = map_delay_step(shown[place][MAP_DELAY_LINES[line]], scales[line])
        put_text(win, pos + UIgraph.Point(x, y + 1), text, P_delays[line][step])


def create_map_legend(win, screenState, y: int, left: int, right: int, regions: list):
    """The colors of the delays of the map, a bar for each of its lines, on the row of the tab titles, ending at
    right, from the shortest delay to the longest; the bars are shorter with less room, and not there without it"""
    for step in (3, 1):
        parts = []
        for tag, pairs, scale in zip(SCOUT.MAP_TAGS, map_delay_pairs(screenState), map_delay_scales(regions)):
            if scale is None:
                continue
            first, last = (f" {ms_text(ms)} " for ms in scale)
            texts = [first] + [' ' * step] * (MAP_DELAY_STEPS - 2) + [last]
            parts += [('  ' + tag, screenState.colorPairs['body'])] + list(zip(texts, pairs))
        x = right - sum(len(text) for text, _ in parts)
        if x >= left:
            break
    else:
        return
    for text, pair in parts:
        put_text(win, UIgraph.Point(x, y), text, pair)
        x += len(text)


def scout_rows(tab: str, view: dict, status: dict, search: str, order: str) -> tuple:
    """The rows of a tab that match the search: (rows, keys, gray: the indexes of the rows in gray, how
    many match). The keys are links (rule 17)"""
    groups = ELEMENTS.parse_filter(search)
    if tab in ('MAP', 'AREAS'):
        rows = scout_region_rows(view, tab == 'AREAS')
        rows = [row for row in rows if ELEMENTS.filter_match(groups, row)] if groups else rows
        return rows, [None] * len(rows), set(), len(rows)
    connected = set((status or {}).get('connected', []))
    rows, keys, gray = [], [], []
    if tab == 'NODES':
        nodes = view['nodes']  # the best first
        if order != 'best':
            nodes = sorted(nodes, key={'delay': lambda n: (n['delay_ms'] is None, n['delay_ms'] or 0),
                                       'first': lambda n: -n['firsts'],
                                       'ping': lambda n: (n['rtt_ms'] is None, n['rtt_ms'] or 0),
                                       'uptime': lambda n: (n['uptime'] is None, [-up for up in reversed(n['uptime'] or ())])}[order])
        for n in nodes:
            state = ('connected' if n['name'] in connected else f"no answer x{n['fails']}" if n['fails'] else
                     'left at once' if n['behind'] is None else
                     f"{n['behind']:,} behind" if n['behind'] > SCOUT.SCOUT_BEHIND else 'synced')
            rows.append([SCOUT.scout_short(n['name']) + (' (ours)' if n['ours'] else ''), ms_text(n['delay_ms']),
                         f"{n['first_share']:.1%}" if n['firsts'] else '-',
                         f"{n['door_share']:.1%}" if n['door_share'] else '-', ms_text(n['rtt_ms']),
                         ' '.join(f"{up:.0%}" for up in n['uptime']).replace('% ', ' ') if n['uptime'] else '-',
                         SCOUT.REGION_NAMES.get(n['region'], '-'), n['version'] or '-', f"{n['samples']:,}",
                         ago_text(n['timed']) if n['timed'] else '-', ago_text(n['seen']), state])
            gray.append(n['delay_ms'] is None or n['fails'] > 0)
            keys.append(None)
    elif tab == 'FARMERS':
        for f in view['farmers']:
            first = [f"{'door ' if name in f['doors'] else ''}{SCOUT.scout_short(name)} {share:.0%}" for name, share in f['first']]
            address = encode_puzzle_hash(bytes32.from_hexstr(f['farmer']), CONF.ADD_PREFIX)
            rows.append([address, f"{f['blocks']:,}", f"{f['share']:.1%}", *(first + ['-', '-'])[:3]])
            gray.append(False)
            keys.append(('address', address))
    elif tab == 'BLOCKS':
        for b in view['blocks']:
            rows.append([f"{b['height']:,}", ago_text(b['time']), SCOUT.scout_short(b['first']), ms_text(b['lead_ms']),
                         f"{b['seen']:,}", {1: 'yes', 0: 'no', None: '-'}[b['useful']],
                         encode_puzzle_hash(bytes32.from_hexstr(b['farmer']), CONF.ADD_PREFIX) if b['farmer'] else '-'])
            gray.append(False)
            keys.append(('block', b['height']))
    if groups:
        found = [i for i, row in enumerate(rows) if ELEMENTS.filter_match(groups, row)]
        rows, keys, gray = ([values[i] for i in found] for values in (rows, keys, gray))
    return (rows[:SCOUT_MAX_ROWS], keys[:SCOUT_MAX_ROWS],
            {i for i, dim in enumerate(gray[:SCOUT_MAX_ROWS]) if dim}, len(rows))


def screen_node_scout(stdscr, keyboardState, screenState, fullNodeState: FullNodeState, figlet=False):
    """The full nodes of the network, found by the node scout (SCOUT.scout_*, run by the service; the
    NODE SCOUT tab of services turns it on and off): NODES, the nearest to the farmers and the ones first with new blocks at the top;
    FARMERS, who announces their blocks first; BLOCKS, the last ones; NETWORK, the scout and the totals"""
    active_scope: Scope = screenState.activeScope
    main_scope: Scope = active_scope.main_scope
    screenState.scope_exec_args = [screenState]
    data = main_scope.data
    tab = SCOUT_TABS[tab_from_arrows(main_scope, data, len(SCOUT_TABS))]
    main_scope.update_2d()
    data['cursor_x'] = main_scope.cursor_x
    title = 'node scout'
    win, main_win_size, pos = screen_win(stdscr, screenState, title)
    screenState.help_notes.extend([SCOUT_ABOUT] + SCOUT_HELP[tab])

    def load():
        return {'view': SCOUT.scout_view(), 'status': SCOUT.scout_status(), 'on': SCOUT.scout_wanted(),
                'version': data.get('version', 0) + 1}

    reload_in_thread(screenState, data, 'the scouted nodes', load, SCOUT_RELOAD, ('loading', 'read_at', 'error'),
                     error="nodes not read: {e}")
    view, status = data.get('view'), data.get('status')

    # o, the order of the nodes
    typing = screenState.activeScope.mode == TYPES.ScopeMode.INSERT
    order = data.setdefault('order', SCOUT_ORDERS[0])
    if tab == 'NODES' and not typing:
        following = SCOUT_ORDERS[(SCOUT_ORDERS.index(order) + 1) % len(SCOUT_ORDERS)]
        screenState.footer_text += f"| order by {following}=o "
        if 'o' in keyboardState.keys:
            order = data['order'] = following
    if screenState.activeScope is main_scope:
        screenState.footer_text += "| switch tab=←→ "

    # the search: the table of the tab follows the text while it is typed
    table_name = f"scout_{tab.lower()}"
    search_scope = ELEMENTS.create_prompt(win, screenState, keyboardState, main_scope, 'scout_search', pos + UIgraph.Point(0, 1),
                                          "search: ", min(60, main_win_size.x - 4), screenState.colorPairs["body"], True, False,
                                          custom_scope_function=scopeAction_search_to_table(table_name), search=True)
    search = search_scope.data.get('prompt', '')
    pos_tabs = pos + UIgraph.Point(0, 4)
    pos = pos_tabs + UIgraph.Point(0, 2)
    size = UIgraph.Point(main_win_size.x - 2, max(main_win_size.y - pos.y - 2, 5))
    # the map in all the room over its table, less the half line; a big one shows the areas, not the regions
    map_columns = min(size.x - 1, (size.y - SCOUT_MAP_TABLE - 1) * 720 // (SCOUT.MAP_TOP - SCOUT.MAP_BOTTOM))
    areas = map_columns >= SCOUT.MAP_AREAS_FROM

    # the rows, made again when the data, the tab, the order, the search or the map change
    made_for = (data.get('version'), tab, areas, order, search, data.get('error'))
    if data.get('made_for') != made_for:
        data['made_for'] = made_for
        if view is None:
            made = [], [], set(), 0
        elif tab == 'NETWORK':
            rows = scout_state_rows(status, view, data.get('on'))
            groups = ELEMENTS.parse_filter(search)
            if groups:
                rows = [row for row in rows if ELEMENTS.filter_match(groups, [str(cell) for cell in row])]
            made = rows, [None] * len(rows), set(), len(rows)
        else:
            made = scout_rows('AREAS' if tab == 'MAP' and areas else tab, view, status, search, order)
        data['made'] = made
    rows, keys, gray, found = data['made']
    data[f"{table_name}_rows"] = len(rows)
    if not rows:  # an empty table says why in its first row (rule 20)
        why = (data.get('error') or 'loading...' if view is None else 'nothing found' if search else
               'nothing yet: the first results come after a few minutes' if status is not None else
               'nothing yet: the scout is on, the service starts it' if data.get('on') else
               'nothing yet: start it in services, NODE SCOUT')
        rows, keys = [[why] + [''] * (len(SCOUT_LEGENDS[tab]) - 1)], [None]

    # the counts in tags beside the title (rule 1)
    if view is not None:
        nodes = view['nodes']
        tags = [f"{len(nodes):,} nodes", f"{sum(n['delay_ms'] is not None for n in nodes):,} timed",
                f"{sum(n['door_share'] > 0 for n in nodes):,} doors"]
        if tab == 'NODES':
            tags.insert(0, f"by {order}")
        if search:
            tags.append(f"{found:,} found")
        x = 1 + len(title) + 4
        for text in tags:
            if x + len(text) + 2 > main_win_size.x - 2:
                break
            x = ELEMENTS.create_tag(win, screenState, x, 1, text, 'value')

    C_gray = screenState.colors["gray"]
    colors = [[C_gray if i in gray else None] * len(row) for i, row in enumerate(rows)]
    widths = SCOUT_WIDTHS.get(tab) or [TAB_PROPERTY_WIDTH, last_column_width(main_win_size, [TAB_PROPERTY_WIDTH])]
    if keys == [None] and data[f"{table_name}_rows"] == 0:  # the reason is longer than the column
        widths = [60] + [None] * (len(rows[0]) - 1)
    if tab == 'MAP':
        regions = scout_regions(view, areas) if view is not None else []
        if map_columns >= 45:
            step = UIgraph.Point(0, SCOUT.map_rows(map_columns) + 1)
        else:  # a low terminal: a small map on the left of the table
            step, map_columns = UIgraph.Point(47, 0), 45
        create_node_map(win, screenState, pos, step.x or size.x - 1, map_columns, regions)
        pos, size = pos + step, UIgraph.Point(size.x - step.x, size.y - step.y)
    ELEMENTS.create_table(win, screenState, main_scope, table_name, ELEMENTS.TableSource(rows, keys, colors),
                          ELEMENTS.TableLook(SCOUT_LEGENDS[tab], widths=widths,
                                             highlight=ELEMENTS.filter_words(ELEMENTS.parse_filter(search))),
                          pos, size, keyboardState, open_link)
    link_footer(screenState, f"{main_scope.id}_{table_name}", keys)
    # the tabs after the table: the ▀ under the selected one is its top border (rule 2)
    tabs_end = ELEMENTS.create_tab_titles(win, screenState, main_scope, pos_tabs, SCOUT_TABS, SCOUT_TABS.index(tab), main_win_size.x - 4)
    if tab == 'MAP':
        create_map_legend(win, screenState, pos_tabs.y + 1, tabs_end + 2, main_win_size.x - 2, regions)


# the levels of the screens and the items of the menus (see screen_released): ready are the screens
# reviewed (rototiller_internal/PLAN.md, screen review); a screen not listed is preview
SCREEN_LEVELS.update({
    screen_intro: 'ready', screen_main_menu: 'ready',
    screen_blocks: 'ready', screen_mempool: 'ready', screen_reorgs: 'ready',
    screen_heatmap_selector: 'ready', screen_live_log: 'ready', screen_blocks_vdf: 'ready',
    screen_transaction: 'ready', screen_spend_bundles: 'ready', screen_spend_bundles_all: 'ready',
    screen_spend_bundles_watch_later: 'ready', screen_log_heatmap: 'ready',
    screen_address_watchlist: 'ready', screen_coin_watchlist: 'ready',
    screen_puzzles_all: 'ready', screen_puzzle_detail: 'ready', screen_puzzles_unknown_mods: 'ready',
    screen_unknown_mod_detail: 'ready', screen_name_the_unknown: 'ready', screen_puzzle_classification: 'ready',
    screen_tails: 'ready', screen_tail_cats: 'ready', screen_cats: 'ready', screen_cat_price: 'ready',
    screen_cat_detail: 'ready',
    screen_cat_watchlist: 'ready', screen_node_scout: 'ready',
    screen_full_node_search: 'ready', screen_address_viewer: 'ready', screen_splash_saved: 'ready',
    screen_coin_record: 'ready',
    screen_disk_use: 'ready', screen_cache_db: 'ready', screen_storage_spend_bundles: 'ready',
    screen_storage_splash_offers: 'ready',
    screen_services_overview: 'ready', screen_services_network: 'ready',
    screen_services_scanners: 'ready', screen_services_index: 'ready', screen_services_setup: 'ready',
    screen_splash_live: 'ready', screen_splash_install: 'ready',
    screen_splash_uninstall: 'ready',
    screen_trading: 'dev', screen_trading_pair: 'dev',
    screen_menu_test: 'dev', screen_candle_test: 'dev', screen_glitch_test: 'dev', screen_colors: 'dev',
    screen_block_colors_test: 'dev', screen_fingers: 'dev', screen_dex: 'dev',
    screen_tabs: 'dev', screen_tag_colors_test: 'dev', screen_no_node_colors_test: 'dev', screen_puzzle_lists: 'dev',
})
MENU_ITEMS.update({
    screen_full_node: full_node_menu_items, screen_spend_bundles_menu: spend_bundles_menu_items,
    screen_watchlist_menu: watchlist_menu_items, screen_heatmaps_menu: heatmaps_menu_items,
    screen_storage: storage_menu_items, screen_puzzles: puzzles_menu_items,
    screen_cats_menu: cats_menu_items, screen_services: services_menu_items,
})
