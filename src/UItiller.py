import os
import re
import json
import textwrap
import sys
import termios
import traceback
import curses
import time
import threading
import sqlite3

from typing import List, Dict

from chia.util.bech32m import decode_puzzle_hash, encode_puzzle_hash

import src.UIgraph as UIgraph
from src.CONFtiller import (
    debug_logger, logging, DB_BLOCKCHAIN_RO,
    DB_WDB, DB_SB, SQL_TIMEOUT)
import src.ELEMENTStiller as ELEMENTS
import src.WDBtiller as WDB

from src.COLORStiller import init_colors
from src.TYPEStiller import (
    FingerState, CoinPriceData, ScreenState, FullNodeState, KeyboardState,
    PkState, Scope, ScopeActions)
import src.SCREENStiller as SCREENS
import src.SERVICEStiller as SERVICES
import src.KEYBOARDtiller as KEYBOARD
import src.RPCtiller as RPC
import src.CONFtiller as CONF

import src.TYPEStiller as TYPES
import src.UTILStiller as UTILS
import src.SCANtiller as SCAN
import src.PRICEtiller as PRICE
import src.CATNAMEStiller as CATNAME
import src.CHIALOGtiller as CHIALOG

import src.DEBUGtiller as DEBUGtiller

WALLET_DEBUG_FOOTER = False  # a footer line with the wallets of the fingerprints (the old wallet screens)

#### global for debugging
DEBUG_OBJ = DEBUGtiller.DEBUG_OBJ

#### NCURSES CONFIG #####
# set the esc delay to 25 milliseconds
# by default curses use one seconds
os.environ.setdefault('ESCDELAY', '25')

QUIT_BANNER = 'quit_banner'


def flow_control_off():
    """The terminal turns ctrl-q and ctrl-s into flow control (IXON): off, so ctrl-q reaches roto
    (the quit key, KEYBOARD.CTRL_Q). curses puts the terminal back as it was at the end"""
    try:
        fd = sys.stdin.fileno()
        attrs = termios.tcgetattr(fd)
        attrs[0] &= ~termios.IXON
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
    except (termios.error, ValueError, OSError):
        pass


def quit_banner_open(screenState: ScreenState) -> bool:
    """The quit banner, or one of its buttons, has the keys"""
    if screenState.quit_from is None:
        return False
    banner = ELEMENTS.confirm_banner_scope(screenState, screenState.quit_from, QUIT_BANNER)
    active = screenState.activeScope
    return active is banner or active.parent_scope is banner


# the footer (docs/ui-rules.md rule 3): one line, the keys of the screen first, then the keys of
# every screen; what does not fit is cut, with ▶ at the end. ? opens a banner with all the keys
FOOTER_GENERAL = ['move=←↑↓→', 'open=enter', 'back=esc', 'quit=q ctrl-q', 'help=?']
HELP_GENERAL = [('←↑↓→ hjkl', 'move'), ('ctrl-← ctrl-→', 'jump'), ('enter', 'open, confirm'),
                ('esc', 'back'), ('q ctrl-q', 'quit (asks)'), ('y', 'copy'), ('p ctrl-v', 'paste'),
                ('/ ctrl-f', 'filter or search prompt'), ('0 home', 'start, the peak'), ('pgup pgdn', 'page'),
                ('0-9', 'menu: go to the item'), ('F', 'big menu font'),
                ('?', 'this list')]
# how to write a filter, in the section of the keys banner of every filter: prompt and search:
# prompt (ELEMENTS.parse_filter), named after it
HELP_FILTER = [('a b', 'and: rows with a and with b'),
               ('a | b', 'or: rows with a, or with b'),
               ('-a', 'not: rows without a (in its group)'),
               ('"a b"', 'exact text, the space too'),
               ('a -b | c', 'groups: (a and not b) or c'),
               ('Tran', 'any case, part of a word is enough: transaction')]

# the table that highlights what a filter: or search: found (ELEMENTS.HIGHLIGHT_NOTE), in its section
HELP_HIGHLIGHT = [('dark on white', 'what it found, in the table'),
                  ('<...>', 'dark on white: found in the hidden part of a cell')]

def footer_items(text: str) -> list:
    """The keys of a footer text ("| a=b | c=d"), one item each. Only a | after a space splits:
    or=| (the filter help) stays one key"""
    return [item.strip() for item in re.split(r'(?:^|\s)\|(?=\s|$)', text) if item.strip()]


def footer_line(screen_text: str, width: int) -> str:
    """The footer: the keys of the screen, then the general ones, cut at the width with ▶"""
    line = ''.join(f"| {item} " for item in footer_items(screen_text) + FOOTER_GENERAL)
    if len(line) > width - 1:
        line = line[:width - 2] + '▶'
    return line


HELP_MARGIN = UIgraph.Point(6, 2)  # the keys banner: empty columns on each side, empty rows above and under
HELP_PAGE = 10  # rows of a page up/down in the keys banner
HELP_SCREEN_SECTION = 'current screen'  # the first section of the keys banner: the notes and keys of the screen
HELP_NOTE_WIDTH = 72  # the notes of a screen in the keys banner wrap at this width, or the screen's


def help_banner(stdscr, screenState: ScreenState) -> bool:
    """The banner of ?: what the screen says about itself (screenState.help_notes), the keys of the
    screen (its footer), the keys of every screen and, with a filter: or search: prompt, how to
    write a filter, in a section named after the prompt, after the lines the screen adds to it.
    Taller than the screen it scrolls (screenState.help_scroll, ↑↓): True then. Any other key closes it"""
    pairs = []
    filter_help = ELEMENTS.FILTER_HELP.strip(' |')
    has_filter = False
    for item in screenState.footer_keys:
        if item == filter_help:
            has_filter = True
            continue
        action, _, key = item.partition('=')
        pairs.append((key or action, action if key else ''))
        has_filter = has_filter or action == 'filter'
    sections = [(HELP_SCREEN_SECTION, pairs)]
    # the element brings its section (a filter: or search: prompt on the screen), the footer too
    # (older screens: a filter section)
    shown = dict(screenState.help_sections_shown)
    if has_filter and not shown:
        shown['filter'] = []
    notes_shown = list(screenState.help_notes_shown)
    # what the prompt found, highlighted by the table (rule 19): at the end of its section, not a note
    highlight = ELEMENTS.HIGHLIGHT_NOTE in notes_shown and bool(shown)
    if highlight:
        notes_shown.remove(ELEMENTS.HIGHLIGHT_NOTE)
    for label, lines in shown.items():
        sections.append((label, list(lines) + HELP_FILTER + (HELP_HIGHLIGHT if highlight else [])))
    sections.append(("every screen", HELP_GENERAL + ([('ctrl-r', 'dev: reload roto, back on this screen')]
                                                     if CONF.SHOW_LEVEL != 'ready' else [])))

    height, width = stdscr.getmaxyx()
    mx, my = HELP_MARGIN.x, HELP_MARGIN.y
    banner = screenState.colorPairs["copy_banner"]
    C = screenState.colors
    def pair(fg, bg):
        return UIgraph.addCustomColorTuple((C[fg], C[bg]), screenState.cursesColors)
    P_note = pair('white', 'tab_even_softer')
    P_keyword = screenState.colorPairs["xch"]  # white on green, like the titles

    # the notes, each line a list of (text, pair, bold): a note longer than the banner can be goes
    # on more lines, the next ones indented; its keyword (the words before the first ': ') on green.
    # A table (TYPES.HelpTable): its title, then each keyword on green and its meaning beside it
    note_w = max(min(HELP_NOTE_WIDTH, width - 2 - 2 * mx - 2), 20)
    notes = []
    for note in notes_shown:
        if isinstance(note, TYPES.HelpTable):
            if notes:
                notes.append([])
            notes.append([(note.title, P_note, True)])
            kw_w = max(len(k) for k, _ in note.rows) + 2
            for keyword, meaning in note.rows:
                lines = textwrap.wrap(meaning, max(note_w - kw_w - 1, 10)) or ['']
                notes.append([(f" {keyword:<{kw_w - 2}} ", P_keyword, True), (f" {lines[0]}", P_note, False)])
                notes += [[(' ' * kw_w, P_note, False), (f" {line}", P_note, False)] for line in lines[1:]]
            notes.append([])
            continue
        lines = textwrap.wrap(note, note_w, subsequent_indent='  ')
        keyword, sep, _ = note.partition(': ')
        if sep and len(keyword) <= 30 and lines and lines[0].startswith(keyword + ':'):
            notes.append([(keyword, P_keyword, True), (lines[0][len(keyword):], P_note, False)])
        else:
            notes.append([(lines[0], P_note, False)] if lines else [])
        notes += [[(line, P_note, False)] for line in lines[1:]]
    while notes and not notes[-1]:
        notes.pop()

    def column(parts):
        """The lines of some sections, each a list of (text, pair, bold) and the pair that fills the
        rest of the line (None: the banner). A section: its title white on green, then, indented, the notes
        of the screen in a box (only in its own section), then the keys, white in a column on the color
        of the box, with what they do green"""
        key_w = max([len(k) for _, items in parts for k, _ in items] + [0]) + 3
        note_w = max([sum(len(t) for t, _, _ in n) for n in notes] + [0]) + 2
        P_frame = pair('tab_even_softer', 'tab_softer')
        P_action = pair('chia_green', 'tab_softer')
        out = []
        for title, items in parts:
            section_notes = notes if title == HELP_SCREEN_SECTION else []
            if not (section_notes or items):
                continue
            out.append(([(f" {title} ", screenState.colorPairs["xch"], True)], None))  # white on green
            if section_notes:  # the box: half blocks above and under, so it has a margin of half a row
                out.append(([("  ", banner, False), ('▄' * note_w, P_frame, False)], None))
                for n in section_notes:
                    used = sum(len(t) for t, _, _ in n)
                    out.append(([("  ", banner, False), (" ", P_note, False)] + n
                                + [(' ' * (note_w - 1 - used), P_note, False)], None))
                out.append(([("  ", banner, False), ('▀' * note_w, P_frame, False)], None))
            # the keys: a column on the color of the box
            out += [([("  ", banner, False), (f" {k:<{key_w - 2}} ", P_note, True), (f"  {a}", P_action, False)], None)
                    for k, a in items]
            out.append(([], None))
        return out[:-1] if out else out

    rows_free = height - 2 - 2 * my - 2  # the banner: the margins, the title and the empty row under it
    columns = [column(sections)]
    def widths_of(cols):
        return [max([sum(len(t) for t, _, _ in segs) for segs, _ in c] + [0]) for c in cols]

    if len(columns[0]) > rows_free:  # too tall: the general keys in a second column, if it fits the width
        two = [column(sections[:-1]), column(sections[-1:])]
        if sum(widths_of(two)) + 4 + 2 * mx <= width - 2:
            columns = two
    widths = widths_of(columns)
    rows = max(len(c) for c in columns)
    w = min(sum(widths) + 4 * (len(columns) - 1) + 2 * mx, width - 2)
    h = min(rows + 2 + 2 * my, height - 2)
    visible = max(h - 2 - 2 * my, 1)

    # still too tall: it scrolls, ▲ ▼ say how many rows are out of view
    screenState.help_scroll = max(0, min(screenState.help_scroll, rows - visible))
    first = screenState.help_scroll
    top, left = (height - h) // 2, (width - w) // 2
    if screenState.help_open and screenState.help_drawn_scroll != first:
        stdscr.redrawln(top, h)  # its rows move: without it ncurses scrolls the terminal (rule 13)
    screenState.help_drawn_scroll = first

    win = stdscr.subwin(h, w, top, left)
    for y in range(h):
        try:
            ELEMENTS.create_text(win, UIgraph.Point(0, y), ' ' * w, banner)
        except curses.error:  # the last cell of a window: drawn, but the cursor cannot move past it
            pass
    ELEMENTS.create_text(win, UIgraph.Point(mx, my), 'keys', banner, True)
    x = mx
    for c, cw in zip(columns, widths):
        for y, (segs, P_fill) in enumerate(c[first:first + visible]):
            room = max(w - x - 2, 0)
            cx = x
            for text, P_seg, bold in segs:
                text = text[:max(room - (cx - x), 0)]
                if text:
                    ELEMENTS.create_text(win, UIgraph.Point(cx, my + 2 + y), text, P_seg, bold)
                cx += len(text)
            if P_fill is not None and cx < x + min(cw, room):
                ELEMENTS.create_text(win, UIgraph.Point(cx, my + 2 + y), ' ' * (x + min(cw, room) - cx), P_fill)
        x += cw + 4
    if first > 0:
        ELEMENTS.create_text(win, UIgraph.Point(mx, my + 1), f"▲ {first} more", banner)
    if rows - first - visible > 0 and my + 2 + visible < h:
        ELEMENTS.create_text(win, UIgraph.Point(mx, my + 2 + visible), f"▼ {rows - first - visible} more", banner)
    return rows > visible


QUIT_EVERYTHING = 'turn everything off'  # the third button of the quit banner, when a roto started the service


def quit_banner_lines(screenState: ScreenState, service_pid=None) -> list:
    """The question, the work that stops with roto (the threads of the screens) and, when a roto
    (this one or an earlier one) started the service, what each button does with it
    (EXPLORING: services)"""
    with screenState.lock:
        running = sorted({t.name for t in screenState.running_threads if t.is_alive()})
    lines = ["Quit rototiller?"]
    if running:
        lines.append(f"still running, it stops: {', '.join(running)}")
    if service_pid:
        lines.append(f"quit: the service (pid {service_pid}) goes on recording, with Splash and the node scout if they are on")
        lines.append(f"{QUIT_EVERYTHING}: it stops too, with the Splash and the node scout it runs")
    return lines


# ctrl-r with a dev flag (CONF.SHOW_LEVEL not 'ready'): a light quit (this roto only: no banner,
# the service goes on) and the rototiller script starts roto again, with the same flags; the new
# roto walks the path to the screen again (internal/release.md)
RELOAD_WAIT_FRAMES = 90  # frames a step of the path waits for its scope to be made (3 s at 30 fps)


def reload_path(scope: Scope) -> list:
    """The path from the main menu (the first scope without a parent) to scope: for each step its
    key in the sub scopes of the scope before, its cursors and its tab (data['tab'], screens with tabs and a 2d selection). It stops
    before a scope that is not a sub scope of its parent (a banner, a screen opened on the fly)"""
    chain = []
    while scope is not None:
        chain.append(scope)
        scope = scope.parent_scope
    chain.reverse()
    path = []
    for parent, child in zip(chain, chain[1:]):
        key = next((k for k, s in parent.sub_scopes.items() if s is child), None)
        if key is None:
            break
        step = {'key': key, 'cursor': child.cursor, 'cursor_x': child.cursor_x}
        if isinstance(child.data.get('tab'), int):
            step['tab'] = child.data['tab']
        path.append(step)
    return path


def save_reload_path(screenState: ScreenState):
    """ctrl-r: the path to the screen shown (under the quit banner, its screen) in CONF.RELOAD_FILE"""
    scope = screenState.quit_from or screenState.activeScope
    try:
        CONF.RELOAD_FILE.parent.mkdir(parents=True, exist_ok=True)
        CONF.RELOAD_FILE.write_text(json.dumps(reload_path(scope)))
    except OSError as e:
        logging(debug_logger, "DEBUG", f"RELOAD path not saved: {e}")


def load_reload_path() -> list:
    """The path saved by the last ctrl-r, read once: the file is removed"""
    try:
        path = json.loads(CONF.RELOAD_FILE.read_text())
        CONF.RELOAD_FILE.unlink()
        return path if isinstance(path, list) else []
    except (OSError, ValueError):
        return []


def reload_step(screenState: ScreenState, path: list) -> bool:
    """One step of the path: the next scope, once its parent (the active scope) has made it, is
    selected and activated with its cursors; when the screen went into it by itself (a table
    active when its screen opens), only its cursors. False when it is not there yet"""
    parent = screenState.activeScope
    step = path[0]
    child = parent.sub_scopes.get(step['key'])
    above = parent.parent_scope
    if child is None and above is not None and above.sub_scopes.get(step['key']) is parent:
        child, parent = parent, above
    if child is None:
        return False
    parent.select_sub_scope(child)
    child.cursor, child.cursor_x = step['cursor'], step['cursor_x']
    if 'tab' in step:
        child.data['tab'] = step['tab']
    screenState.activeScope = child
    path.pop(0)
    return True


LOADING_SHOW_AFTER = 0.5  # s a thread must run before the loading banner appears
LOADING_MIN_SHOW = 1.0  # s the loading banner stays visible once shown


class LoadingBannerState:
    """Debounces the top-right loading banner: hides threads that finish within show_after
    seconds, and keeps the banner visible for at least min_show seconds once shown."""

    def __init__(self, show_after: float = LOADING_SHOW_AFTER, min_show: float = LOADING_MIN_SHOW):
        self.show_after = show_after
        self.min_show = min_show
        self._seen = {}  # id(thread) -> first seen monotonic timestamp (fallback when _started_at missing)
        self._shown_at = None
        self._last_names = []

    def update(self, live_threads: list, now: float) -> list:
        live_ids = {id(t) for t in live_threads}
        self._seen = {tid: ts for tid, ts in self._seen.items() if tid in live_ids}
        ready_names = []
        for thr in live_threads:
            started = getattr(thr, '_started_at', None)
            if started is None:
                started = self._seen.setdefault(id(thr), now)
            if now - started >= self.show_after:
                ready_names.append(str(thr.name))
        if ready_names:
            if self._shown_at is None:
                self._shown_at = now
            self._last_names = ready_names
            return ready_names
        if self._shown_at is not None and now - self._shown_at < self.min_show:
            return self._last_names
        self._shown_at = None
        self._last_names = []
        return []


REORG_GLITCH_POLL = 2  # seconds between two reads of the events DB, for the reorgs


def glitch_on_reorg(screenState: ScreenState):
    """Start the déjà vu effect (screenState.glitch_start) when a reorg event arrives: the events
    of the chain puzzle scanner (WDB.events_after), written by the process that owns it, the
    service or this roto. Only the reorgs after roto opened; one effect at a time. In its own
    daemon thread, forever"""
    last_id = None
    while True:
        time.sleep(REORG_GLITCH_POLL)
        try:
            if last_id is None:
                last_id = WDB.last_event_id()  # where to start: the reorgs before roto opened do not count
                continue
            events = WDB.events_after(last_id)
        except Exception as e:
            logging(debug_logger, "DEBUG", f"REORG GLITCH events not read: {e}")
            continue
        if not events:
            continue
        last_id = events[-1]['id']
        reorgs = [e for e in events if e['type'] == 'reorg']
        if reorgs:
            logging(debug_logger, "DEBUG", f"REORG GLITCH {reorgs[-1]['data']}")
            if screenState.glitch_start is None:
                screenState.glitch_start = time.monotonic()


def interFace(stdscr):

    quit_everything = False  # the quit banner's turn everything off: the service this roto started stops too
    try:
        #### cursor init ####
        key = 0
        curses.curs_set(0)  # set cursor visibility
        stdscr.nodelay(True)
        stdscr.erase()
        stdscr.refresh()
        # Enable mouse events
        curses.mousemask(curses.ALL_MOUSE_EVENTS)
        flow_control_off()


        ### wallets states ###
        data_lock = threading.Lock()
        fingers_state: List[FingerState] = []
        fingers_list: List[int] = []
        finger_active: List[int] = [0]
        count_server = [0]
        coins_data: Dict[str, CoinPriceData] = {}

        ### timing ###
        frame_start = None
        frame_end = None
        frame_time = 0
        frame_time_max = 0
        frame_time_display = 0
        frame_time_total = 0
        frame_time_real_display = 0
        frame_time_real_max = 0
        frame_time_curses_max = 0
        frame_time_curses_display = 0


        ### check full node ###
        node_status = RPC.call_rpc_node('healthz')

        ####### init daemon client ########

        try:
            daemon_dispatcher = SERVICES.SocketDispatcher()

            def sync_status(data):
                sync = data['data']['blockchain_state']['sync']
                logging(debug_logger, "DEBUG", f"DYSPHER : sync status → {sync}")

            daemon_dispatcher.subscribe(TYPES.DaemonEvent.GET_BLOCKCHAIN_STATE, sync_status)

            # TODO: add shutdown event
            daemon_thread = None
            daemon_thread = threading.Thread(target=SERVICES.DaemonWebSocketClient.create_and_run_client,
                                             args=(daemon_dispatcher, ),
                                             daemon=True)
            daemon_thread.start()
        except Exception as e:
            CONF.logging(CONF.debug_logger, "DEBUG", f'UI interFace: no daemon: {e}')
            UTILS.logging_traceback("UI interFace")
            logging(debug_logger, "DEBUG", f"DAEMON exception: {e}")


        ####### init DBs ########
        # watchlist csv
        path = CONF.USER_ADDX_WATCHLIST
        if not path.exists():
            # write and empty file
            empty_line = [('#address', 'name', 'some notes')]
            WDB.save_csv(path, empty_line)

        # blockchain cache
        cache_conn = WDB.get_connection(CONF.DB_CACHED_BLOCKCHAIN)
        try:
            WDB.create_cache_blockchain_db(cache_conn)
        except Exception as e:
            CONF.logging(CONF.debug_logger, "DEBUG", f'UI interFace: hole: {e}')

        cache_conn.close()

        logging(debug_logger, "DEBUG", f"DB '{CONF.DB_CACHED_BLOCKCHAIN}' initialized successfully.")

        # one updater for all the cached addresses: on every new block it reads only the coins
        # created and spent in the new blocks. At startup it catches up the followed addresses,
        # then builds the watchlist addresses not followed yet
        def watchlist_puzzle_hashes():
            puzzle_hashes = []
            for line in WDB.load_csv_no_comments(CONF.USER_ADDX_WATCHLIST):
                add = line[0]
                try:
                    if add.startswith(CONF.ADD_PREFIX):
                        puzzle_hashes.append(bytes(decode_puzzle_hash(add)))
                    else:
                        puzzle_hashes.append(bytes(UTILS.ensure_bytes32(add)))
                except Exception:
                    logging(debug_logger, "DEBUG", f"watchlist: not a valid address {add}")
            return puzzle_hashes

        cache_updater = WDB.CacheUpdater()
        cache_updater_thread = threading.Thread(target=cache_updater.start,
                                                args=(watchlist_puzzle_hashes(),),
                                                daemon=True)
        cache_updater_thread.setName("cache updater start")
        cache_updater_thread.start()
        first_setup = SERVICES.needs_first_start_setup()
        daemon_dispatcher.subscribe(TYPES.DaemonEvent.NEW_BLOCK, cache_updater.on_new_block)
        # the live scanners read each new block at once (EXPLORING: services, internal/services.md)
        wake_scanners = SCAN.wake_on_block(
            [SCAN.CHAIN_SCANNER, SCAN.MEMPOOL_SCANNER, SCAN.TAIL_LIVE_SCANNER, PRICE.LIVE_SCANNER])
        daemon_dispatcher.subscribe(TYPES.DaemonEvent.NEW_BLOCK, wake_scanners)
        daemon_dispatcher.subscribe(TYPES.DaemonEvent.GET_BLOCKCHAIN_STATE, wake_scanners)  # while the node syncs

        def chain_state(data):
            logging(debug_logger, "DEBUG", f"CHAIN STATE update ... ... ... ...")
            logging(debug_logger, "DEBUG", f"CHAIN STATE {data} ")
            peak = data['data']['blockchain_state']['peak']
            peak_height = peak['height']
            peak_hash = peak['header_hash']
            prev_hash = peak['prev_hash']
            prev_tx_hash = peak['prev_transaction_block_hash']
            prev_tx_height = peak['prev_transaction_block_height']
            logging(debug_logger, "DEBUG", f"heihgt {peak_height}, header hash {peak_hash}, previous hash {prev_hash}")

            # the reorgs: glitch_on_reorg, from the events of the chain puzzle scanner

        daemon_dispatcher.subscribe(TYPES.DaemonEvent.GET_BLOCKCHAIN_STATE, chain_state)

        logging(debug_logger, "DEBUG", f"DB ENDEDE without ERRRORSSS")
        logging(debug_logger, "DEBUG", f"DB '{CONF.DB_CACHED_BLOCKCHAIN}' initialized successfully.")

        #### wallet data ###
        ## load data from WDB
        ## create the WDB or load the data
        #conn = sqlite3.connect(DB_WDB, timeout=SQL_TIMEOUT)
        #WDB.create_wallet_db(conn)
        #logging(debug_logger, "DEBUG", f"WDB '{DB_WDB}' initialized successfully.")
        #SERVICES.load_WDB_data(conn, fingers_state, fingers_list, coins_data, finger_active)
        #conn.close()


        wallet_thread = None
        #wallet_thread = threading.Thread(target=SERVICES.fetch_wallet,
        #                                 args=(data_lock,
        #                                       fingers_state,
        #                                       fingers_list,
        #                                       finger_active,
        #                                       coins_data,
        #                                       count_server),
        #                                 daemon=True)
        ##### WALLET STOPPED
        #wallet_thread.start()

        ### spend_bundles data ###
        conn = sqlite3.connect(DB_SB, timeout=SQL_TIMEOUT)
        WDB.create_spend_bundle_db(conn)
        logging(debug_logger, "DEBUG", f"NODE STATE {DB_SB}' initialized successfully.")
        conn.close()

        ### background services (enabled in db/user/settings.json; delayed until first-start setup is confirmed) ###
        if not first_setup:
            SERVICES.start_enabled_services()

        screenState = ScreenState()
        screenState.daemon_socket_dispatcher = daemon_dispatcher
        threading.Thread(target=glitch_on_reorg, args=(screenState,), daemon=True, name='reorg glitch').start()
        screenState.cache_updater = cache_updater
        screenState.active_pk = [finger_active[0], screenState.active_pk[1]]

        ### TODO to fun
        try:
            fullNodeState: FullNodeState = FullNodeState(DB_BLOCKCHAIN_RO)

            node_state_thread = threading.Thread(target=fullNodeState.update_state,
                                                 args=(screenState,), daemon=True)
            node_state_thread.start()
        except Exception as e:
            logging(debug_logger, "DEBUG", f"UI interFace: full node state init failed: {e}")
            UTILS.logging_traceback("UI interFace")


        # Start colors in curses
        curses.start_color()
        init_colors(screenState)

    except Exception as e:
        CONF.logging(CONF.debug_logger, "DEBUG", f'UI interFace: problems with services starting and colors creation: {e}')
        UTILS.logging_traceback("UI interFace")

    # create the intro and the main menu scopes
    scopeIntro: Scope = Scope('intro', SCREENS.screen_intro, screenState)
    scopeMainMenu: Scope = Scope('main_menu', SCREENS.screen_main_menu, screenState)

    scopeMainMenu.exec = ScopeActions.activate_scope
    scopeMainMenu.keyboard_exec = KEYBOARD.default_execution
    # after a ctrl-r: the path to the screen it was on, walked one step a frame
    pending_path = load_reload_path() if CONF.SHOW_LEVEL != 'ready' else []
    pending_wait = 0
    if first_setup and not pending_path:
        scopeSetup: Scope = Scope('first_services_setup', SCREENS.screen_services_setup, screenState)
        scopeSetup.exec = ScopeActions.activate_scope
        scopeSetup.keyboard_exec = KEYBOARD.default_execution
        scopeSetup.parent_scope = scopeIntro
        scopeSetup.data['first_start'] = True
        scopeSetup.data['next_scope'] = scopeMainMenu
        scopeIntro.sub_scopes[scopeSetup.name] = scopeSetup
    else:
        scopeIntro.sub_scopes[scopeMainMenu.name] = scopeMainMenu
    scopeIntro.keyboard_exec = KEYBOARD.default_execution
    screenState.activeScope = scopeIntro
    if pending_path:  # the path starts at the main menu (it has no parent: esc does not go back to the intro)
        screenState.activeScope = scopeMainMenu
        logging(debug_logger, "DEBUG", f"RELOAD path: {[step['key'] for step in pending_path]}")

    loading_banner = LoadingBannerState()
    try:

        frame_start = time.perf_counter()
        while not key:

            # keyboard input processing
            activeScope: Scope = screenState.activeScope
            keyboardState = KeyboardState()
            KEYBOARD.processing(stdscr, screenState, keyboardState, activeScope)

            # ctrl-r with a dev flag: a light quit and a restart on the same screen (RELOAD)
            if keyboardState.reload and CONF.SHOW_LEVEL != 'ready':
                save_reload_path(screenState)
                global RELOAD
                RELOAD = True
                break
            # the path of the last ctrl-r: a key stops it, a step that does not come stops it
            if pending_path:
                if ([k for k in keyboardState.keys if k != chr(curses.KEY_RESIZE)]  # a resize is no key
                        or keyboardState.enter or keyboardState.esc):
                    logging(debug_logger, "DEBUG", f"RELOAD path stopped by a key, {len(pending_path)} steps left")
                    pending_path = []
                elif reload_step(screenState, pending_path):
                    pending_wait = 0
                    activeScope = screenState.activeScope
                else:
                    pending_wait += 1
                    if pending_wait > RELOAD_WAIT_FRAMES:
                        logging(debug_logger, "DEBUG", f"RELOAD path stopped: no {pending_path[0]['key']}")
                        pending_path = []

            # the keys banner: ? opens it, ↑↓ and page up/down scroll it when it does not fit, any
            # other key closes it (the key does nothing else)
            if screenState.help_open:
                if keyboardState.moveUp or keyboardState.moveDown:
                    screenState.help_scroll += 1 if keyboardState.moveDown else -1
                elif keyboardState.pageUp or keyboardState.pageDown:
                    screenState.help_scroll += HELP_PAGE if keyboardState.pageDown else -HELP_PAGE
                elif ([k for k in keyboardState.keys if k != chr(curses.KEY_RESIZE)]  # a resize does not close it
                      or keyboardState.enter or keyboardState.esc):
                    screenState.help_open = False
                keyboardState = KeyboardState()
            elif keyboardState.help:
                screenState.help_open = True
                screenState.help_scroll = 0
                keyboardState = KeyboardState()

            # the quit banner: ctrl-q (anywhere) or q (outside a text field) opens it; y or its
            # quit button quits; n, esc or cancel close it
            if screenState.quit_from is not None and not quit_banner_open(screenState):
                screenState.quit_from = None
            quit_from = screenState.quit_from
            if quit_from is None and keyboardState.quit:
                screenState.quit_from = quit_from = activeScope
                banner_scope = ELEMENTS.confirm_banner_scope(screenState, quit_from, QUIT_BANNER)
                # the third button only when a roto started the service, decided when it opens
                banner_scope.data['service_here'] = SERVICES.SERVICE.roto_started_pid()
                banner_scope.cursor_x = 2 if banner_scope.data['service_here'] else 1  # cancel is selected
                screenState.activeScope = banner_scope
                keyboardState = KeyboardState()  # the key only opens the banner
            elif quit_from is not None:
                if keyboardState.yank:  # y
                    break
                if 'n' in keyboardState.keys:
                    screenState.activeScope = quit_from
                    screenState.quit_from = quit_from = None
                    keyboardState = KeyboardState()

            stdscr.erase()

            ### check service threads
            if node_status and not node_state_thread.is_alive():
                node_status = False

            ### update wallet data. (ADD A LOCK HERE)
            for fs in fingers_state:
                screenState.public_keys[fs.fingerprint] = fs
            if screenState.active_pk[0] == 0:
                screenState.active_pk = [finger_active[0], screenState.active_pk[1]]

            ### update coin data
            with data_lock:
                screenState.coins_data = coins_data

            ### check windows size
            height, width = stdscr.getmaxyx()
            new_size = UIgraph.Point(width, height)
            screenState.screen_resized = False
            if screenState.screen_size != new_size:
                screenState.screen_size = new_size
                screenState.screen_resized = True
            windowDim = f"width={width}; height={height}"
            # the 32 and 16 can
            if quit_from is not None and (width < 80 or height < 24 or not node_status):
                break  # no screen under the banner (too small, no node): nothing to keep
            if width < 80 or height < 24:
                if width < 32 or height < 4:
                    break
                else:
                    dinky = stdscr.subwin(height, width, 0, 0)
                    dinky.bkgd(' ', curses.color_pair(screenState.colorPairs["nonode"]))

                    #text = "am i a dinky puppy terminal?"
                    #dinky.addstr(height // 2, width // 2 - len(text) // 2, text)
                    p_h = UIgraph.Point(0, height // 2 - 1)
                    text = "What am I, some dinky puppy terminal?"
                    ELEMENTS.create_text_aligned(dinky, p_h, text, screenState.colorPairs["nonode"], bold=True, align_h=1, align_v=0)
                    p_h += UIgraph.Point(0,1)
                    text = "I can't even get these punch cards to fit in!"
                    ELEMENTS.create_text_aligned(dinky, p_h, text, screenState.colorPairs["nonode"], bold=True, align_h=1, align_v=0)
            elif not node_status:
                nonode = stdscr.subwin(height, width, 0, 0)
                nonode.bkgd(' ', curses.color_pair(screenState.colorPairs["footer"]))
                text = "no active full node founded"
                P_color = screenState.colorPairs["nonode"]
                p = UIgraph.Point(width // 2 - len(text) // 2, height // 2)
                ELEMENTS.create_blinking_text(nonode, p, text, P_color, bold=True)

                ### check for the node at least once every 2 seconds
                node_status = RPC.call_rpc_node('healthz')
                if node_status:
                    ### TODO to fun
                    try:
                        fullNodeState: FullNodeState = FullNodeState(DB_BLOCKCHAIN_RO)

                        node_state_thread = threading.Thread(target=fullNodeState.update_state,
                                                             args=(screenState,), daemon=True)
                        node_state_thread.start()
                    except:
                        pass
            else:
                header = stdscr.subwin(1, width, 0, 0)
                P_header = screenState.colorPairs["header_W"]
                header.bkgd(' ', curses.color_pair(P_header))
                title = 'rototiller'
                fing_name = ""
                if screenState.active_pk[0] != 0:
                    try:
                        active_finger = screenState.active_pk[0]
                        pk_state: PkState = screenState.public_keys[active_finger]
                        fing_name = str(active_finger) + " - " + pk_state.label
                    except:
                        fing_name = str(active_finger)

                header.addstr(0, 0, f"{title} | {fing_name}")
                # text right aligned on the main screen
                # fps = f"fps: {fps} | second per frame: {frame_time_display}; "
                fps = 0
                fps_real = 0
                curses_percent = 0
                if frame_time_display > 0:
                    fps = 1 / frame_time_display
                    curses_percent = frame_time_curses_display / frame_time_display
                if frame_time_real_display > 0:
                    fps_real = 1 / frame_time_real_display
                fps = f"fps eff./real: {fps:.1f} / {fps_real:.1f} "
                if width > 100:
                    fps = fps + f"| blit time ratio: {curses_percent*100:.1f}% | "
                window_info = {'preview': "dev | ", 'dev': "deep-dev | "}.get(CONF.SHOW_LEVEL, "") + fps + windowDim  # the flag of the script
                y, x = 0, width - len(window_info) - 1
                header.addstr(y, x, window_info)


                nLinesHeader = (len(title) + len(windowDim)) // width + 1
                screenState.headerLines = nLinesHeader


                # helper footer: one line (footer_line), the keys of the last frame's screen
                if not screenState.help_open:  # open, the footer is its own: keep the screen's keys
                    screenState.footer_keys = footer_items(screenState.footer_text)
                    screenState.help_notes_shown = screenState.help_notes
                    screenState.help_sections_shown = screenState.help_sections
                screenState.help_notes = []
                screenState.help_sections = {}
                footerText = footer_line(screenState.footer_text, width)
                screenState.footer_text = ""
                nLines = 1
                footer = stdscr.subwin(nLines, width, height-nLines, 0)
                P_footer = screenState.colorPairs["footer"]
                P_footer = P_header
                footer.bkgd(' ', curses.color_pair(P_footer))
                footer.addstr(0, 0, footerText)

                # message footer
                if len(screenState.footer_message) > 0:
                    if screenState.footer_message_counter == 0:
                        screenState.footer_message_counter = time.time()
                    footer_message_text = 'MESSAGE: ' + screenState.footer_message
                    nLines_message = int(len(footer_message_text) / width + 1)
                    nLines += nLines_message
                    footer_message = stdscr.subwin(nLines_message, width, height-nLines, 0)
                    footer_message.bkgd(' ', curses.color_pair(P_footer) | curses.A_REVERSE)
                    ELEMENTS.create_text_aligned(footer_message, UIgraph.Point(0,0), footer_message_text, P_footer, bold=False, inv_color=True, align_h=1)

                    #footer_message.addstr(0, 0, footer_message_text)
                    if (time.time() - screenState.footer_message_counter) > 10:
                        screenState.footer_message_counter = 0
                        screenState.footer_message = ''



                # debug footer
                extraLines = 1
                nLinesDebug = 0
                if WALLET_DEBUG_FOOTER:
                    footerTextDebug = f"server count: {count_server[0]}"
                    if len(fingers_list) >= 1:
                        footerTextDebug += f", finger 0: {fingers_list[0]}"
                    if len(fingers_list) >= 2:
                        footerTextDebug += f" finger 1: {fingers_list[1]}"
                    if len(fingers_list) >= 2:
                        footerTextDebug += f" numbers of wallets [0]: {len(fingers_state[0].wallets)}"
                        footerTextDebug += f" numbers of wallets [1]: {len(fingers_state[1].wallets)}"
                    with data_lock:
                        footerTextDebug += f" number of coins_data: {len(coins_data)}"
                    nLinesDebug = int(len(footerTextDebug) / width + 1)

                    # colors count
                    n_curses_colors = len(screenState.cursesColors.colors)
                    n_curses_colors_idx = screenState.cursesColors.colorsIndex
                    n_curses_pairs = len(screenState.cursesColors.pairs)
                    n_curses_pairs_idx = screenState.cursesColors.pairsIndex

                    footer_colors = f'n. of colors: {n_curses_colors}; n. of pairs: {n_curses_pairs}'
                    footer_colors += f' colors n_idx: {n_curses_colors_idx}'
                    footer_colors += f' pairs n_idx: {n_curses_pairs_idx}'

                    DEBUG_TEXT = f"obj: {DEBUG_OBJ.text} and class {DEBUGtiller.DebugGlobals.cc_text}"

                    if len(DEBUG_TEXT) > 0:
                        extraLinesDebug = int(len(DEBUG_TEXT) / width + 1)
                        extraLines += extraLinesDebug

                    footerDebug = stdscr.subwin(nLinesDebug + extraLines, width,
                                                height-nLines-nLinesDebug - extraLines,
                                                0)
                    footerDebug.bkgd(' ', curses.color_pair(screenState.colorPairs["footer"]))
                    footerDebug.addstr(0, 0, footer_colors)
                    footerDebug.addstr(1, 0, footerTextDebug)
                    if len(DEBUG_TEXT) > 0:
                        footerDebug.addstr(2, 0, DEBUG_TEXT)

                screenState.footerLines = nLines + nLinesDebug - 1



                # screen selection
                if quit_from is not None:
                    # under the quit banner: the screen as it was, without the keys
                    banner_scope = screenState.activeScope
                    screenState.activeScope = quit_from
                    quit_from.screen(stdscr, KeyboardState(), screenState, fullNodeState)
                    screenState.activeScope = banner_scope
                    screenState.footer_text = "| quit=y cancel=n "
                elif not SCREENS.screen_visible(activeScope.screen):
                    # a screen not shown in this run (a link to it): one line, esc goes back
                    SCREENS.screen_not_in_version(stdscr, keyboardState, screenState, fullNodeState)
                else:
                    activeScope.screen(stdscr, keyboardState,
                                       screenState, fullNodeState)
                # the banners the elements of the screen asked for (the copy banner of a table,
                # y): on top of the screen. A screen can run them itself, e.g. before a part it
                # draws over its tables; then the list is empty here
                for _, action in screenState.pending_action:
                    action()
                screenState.pending_action = []
                # the colors of a banner (ui-rules, 5 and 15): quitting loses nothing, so not red;
                # dark text: quit orange (it loses nothing, a warning), cancel green
                if screenState.help_open and quit_from is None:
                    scrolls = help_banner(stdscr, screenState)
                    screenState.footer_text = ("| scroll=↑↓ pgup pgdn " if scrolls else "") + "| close=any key "
                if quit_from is not None:
                    service_here = ELEMENTS.confirm_banner_scope(
                        screenState, quit_from, QUIT_BANNER).data.get('service_here', False)
                    # turn everything off stops the service too: red, white text (quit loses nothing: orange)
                    answer = ELEMENTS.create_confirm_banner(
                        stdscr, screenState, quit_from, QUIT_BANNER, quit_banner_lines(screenState, service_here),
                        'quit', fit=True, C_confirm=screenState.colors['orange_ee'],
                        C_button_text=screenState.colors['background'],  # cancel: green (the default)
                        extra_text=QUIT_EVERYTHING if service_here else None,
                        C_extra=screenState.colors['red'], C_extra_text=screenState.colors['white'])
                    if answer == 'extra':
                        quit_everything = True
                        break
                    if answer:
                        break

                # keyboard execution
                activeScope.keyboard_exec(screenState, keyboardState, activeScope)
                for item_key, item_exec in activeScope.custom_keyboard_exec.items():
                    item_exec(screenState, keyboardState, activeScope)

                # LOADING: show only threads running >= 0.5 s, keep visible for >= 1 s once shown
                live_threads = []
                with screenState.lock:
                    for i in range(len(screenState.running_threads) - 1, -1, -1):
                        thr: threading.Thread = screenState.running_threads[i]
                        if thr.is_alive():
                            live_threads.append(thr)
                        else:
                            screenState.running_threads.pop(i)
                shown_names = loading_banner.update(live_threads, time.monotonic())
                if shown_names:
                    names_text = ''.join(f' | {n}' for n in shown_names)
                    win_loading = stdscr.subwin(2, width, 1, 0)  # height 2 to avoid the bug of the last char of a win
                    P_loading = screenState.colorPairs["footer"]

                    now = int(time.time())
                    n_points = now % 4
                    loading_text = f"{names_text} - loading{'.' * n_points}{' ' * (3 - n_points)}"
                    # with many threads it is longer than the window: keep its end
                    if len(loading_text) > width - 3:
                        loading_text = '…' + loading_text[-(width - 4):]
                    loading_len = len(loading_text) + 3

                    y, x = 0, width - loading_len
                    win_loading.addstr(y, x, loading_text, curses.color_pair(P_loading))

            # the déjà vu effect, on the frame as drawn
            if screenState.glitch_start is not None:
                # random waves, the same in every frame of the run (the start is the seed)
                waves = UIgraph.glitch_waves(screenState.glitch_start,
                                             sorted(set(screenState.colorPairs.values())))
                elapsed = time.monotonic() - screenState.glitch_start
                if elapsed < UIgraph.glitch_seconds(waves):
                    UIgraph.scan_glitch(stdscr, elapsed, waves)
                else:
                    screenState.glitch_start = None

            frame_curses_start = time.perf_counter()
            #curses.doupdate()
            stdscr.refresh()
            frame_curses_end = time.perf_counter()

            # curses fps
            frame_time = frame_curses_end - frame_curses_start
            if frame_time > frame_time_max:
                frame_time_curses_max = frame_time


            # effective fps
            frame_end = time.perf_counter()
            frame_time = frame_end - frame_start
            if frame_time > frame_time_max:
                frame_time_max = frame_time

            # cap frame rate
            fps = 30
            sleep_time = 1/fps - frame_time
            if sleep_time > 0:
                time.sleep(sleep_time)

            # real fps
            # frame_time_real_display = 0
            # frame_time_real_max = 0
            frame_end = time.perf_counter()
            frame_time = frame_end - frame_start
            if frame_time > frame_time_real_max:
                frame_time_real_max = frame_time


            # TODO: on gnome terminal esc is slow, Why? the frame time is alwasy the same, also the frame after the escaped one
            # if keyboardState.esc == True:
            #     logging(debug_logger, "DEBUG", f"ESC: frame rate {frame_time}")
            # else:
            #     logging(debug_logger, "DEBUG", f"N: frame rate {frame_time}")


            # update counter
            if frame_time_total > 0.1:  # update rate
                frame_time_total = 0

                # curses
                frame_time_curses_display = frame_time_curses_max
                frame_time_curses_max = 0

                # effective
                frame_time_display = frame_time_max
                frame_time_max = 0

                # real
                frame_time_real_display = frame_time_real_max
                frame_time_real_max = 0


            frame_time_total += frame_time

            frame_start = time.perf_counter()

    except Exception:
        # printed under curses, the traceback is lost: kept in the log, and printed by the
        # rototiller script once curses is closed (CRASH)
        global CRASH
        CRASH = traceback.format_exc()
        logging(debug_logger, "DEBUG", f"main loop crashed:\n{CRASH}")

    SERVICES.stop_splash()
    if quit_everything:
        SERVICES.SERVICE.stop_started()  # and with it the Splash it runs


# the traceback of a crash of the main loop, printed when roto is closed
CRASH = None
# ctrl-r with a dev flag: the main loop ended for a reload, the rototiller script starts roto again
RELOAD = False


def background_service_pid():
    """The pid of the service still running when roto is closed, None when nothing runs
    (EXPLORING: services): its lock, or the one this roto started (it takes the lock a moment
    after it starts)"""
    service = SERVICES.SERVICE
    return (service.lock.owner_pid() if service.running() else
            service.process.pid if service.started_here() else None)


# the figlet of the terminal when roto is closed: the service goes on, or everything is off
QUIT_FIGLET_SERVICE_ON, QUIT_FIGLET_ALL_OFF = 'roto out', 'roto over and out'


def quit_figlet(pid) -> str:
    return QUIT_FIGLET_SERVICE_ON if pid else QUIT_FIGLET_ALL_OFF


def quit_message(pid) -> str:
    """What roto says on the terminal when it is closed, under the figlet: whether the service
    goes on in the background (pid: background_service_pid)"""
    if pid:
        return (f"rototiller closed. The service (pid {pid}) is still running in the background: "
                f"it keeps recording the chain and the mempool.")
    return "rototiller closed. Nothing is running in the background."


def curses_main_loop():
    # reduce the esc delay
    os.environ.setdefault('ESCDELAY', '25')
    curses.set_escdelay(25)  # reduce esc delay

    # if tmux try to reduce the delay
    if "TMUX" in os.environ:
        try:
            import subprocess
            subprocess.run(["tmux", "set-option", "-s", "escape-time", "25"], check=True)
        except (subprocess.SubprocessError, FileNotFoundError):
            pass

    # start curses
    curses.wrapper(interFace)
