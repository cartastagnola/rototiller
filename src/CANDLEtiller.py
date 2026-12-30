"""EXPLORING: CAT prices (internal/cat-prices.md).

Candles: the trades of a pair of assets (a CAT in XCH, or a CAT in another CAT) grouped by a
time frame, and the candle graph element.

The trades come from the chain at the block time (we can not be more precise): a trade is
(timestamp, price, base amount, quote amount, side). The price is quote per base, e.g. XCH per CAT.
From UIgraph.Candle / initCandles / menu (the Dexie test program), rewritten: a bucket without
trades is a gap (no candle, the time axis stays even), one price only and no trades do not crash,
the labels are real prices.

The graph: one column a candle, half a row of resolution (▀ ▄ cut in two with the light and heavy
box lines), newest on the right. It is an element: enter goes into it, ←→ move the selected
candle, i o change the time frame (shorter, longer), 0 goes back to the newest candle.
"""
from __future__ import annotations

import itertools
import curses
import math
import time
import statistics
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import List, Optional

import src.UIgraph as UIgraph
import src.KEYBOARDtiller as KEYBOARD
import src.HEATMAPtiller as HEAT
import src.COLORStiller as COLORS
from src.TYPEStiller import Scope, ScopeActions, ScreenState, KeyboardState

# the time frames of the candles: (name, seconds)
TIME_FRAMES = [('1m', 60), ('5m', 300), ('15m', 900), ('1h', 3600), ('4h', 4 * 3600), ('1d', 86400),
               ('1w', 7 * 86400)]
WEEK_OFFSET = 3 * 86400  # 1970-01-01 is a Thursday: weeks start on Monday
VOLUME_BLOCKS = ' ▁▂▃▄▅▆▇█'
# the colors of the candles and the volume: COLORStiller, graphs
CANDLE_UP_RGB = COLORS.CANDLE_UP
CANDLE_DOWN_RGB = COLORS.CANDLE_DOWN
VOLUME_RGB = COLORS.CANDLE_VOLUME
GRID_CHAR = '╌'  # the line at each price label
# the background of the candles alternates two shades by time band, as the heat map: its graph
# background (tab_soft) and the same color HEATMAP_AXIS_LIGHTNESS lighter in OKLab
BAND_LIGHTNESS = 0.08  # ELEMENTS.HEATMAP_AXIS_LIGHTNESS
GRID_LIGHTNESS = 0.16  # the dashed price lines: the background this much lighter
DAY = 86400
# the time bands of each time frame, with the rules of the heat map (HEAT.COLUMN_BAND, TOP_BAND,
# ELEMENTS.HEATMAP_BAND_TEXT): (column band, top band, strftime of a column band, of a top band,
# (the first top label, a top label at the start of a day) or None). The column bands shade the
# graph; a label is short and only where it fits in its band with a space after it
TIME_BANDS = {'1m': (900, 3600, '%M', '%Hh', ('%m-%d %Hh', '%m-%d')),
              '5m': (3600, DAY, '%H', '%a %Y-%m-%d', None),
              '15m': (3600, DAY, '%H', '%a %Y-%m-%d', None),
              '1h': (DAY, 'month', '%d', '%Y-%m', None),
              '4h': (DAY, 'month', '%d', '%Y-%m', None),
              '1d': ('month', 'year', '%m', '%Y', None),
              '1w': ('month', 'year', '%m', '%Y', None)}
INFO_GAP = 2  # the columns between the value of the selection and the time frame names
VOLUME_ROWS = 2  # the rows of the volume bars, under the candles, when the graph has room
MIN_GRAPH_ROWS = 4
# off-scale trades (mark_off_scale): left out of the candle's prices, a mark on the graph's edge
OFF_SCALE_FACTOR = 3.0  # this many times above or below the median of the trades around it
OFF_SCALE_SHARE = 0.10  # and worth less than this part of their volume
OFF_SCALE_NEIGHBORS = 20  # the trades on each side that give the median
OFF_SCALE_MIN_NEIGHBORS = 4  # with fewer trades around, nothing is marked
OFF_SCALE_UP, OFF_SCALE_DOWN = '▲', '▼'


@dataclass
class Trade:
    timestamp: int  # the block time
    price: float  # quote per base
    base_amount: float = 0.0  # e.g. the CAT
    quote_amount: float = 0.0  # e.g. the XCH
    side: Optional[str] = None  # 'buy', 'sell' (the base bought or sold) or None (an offer)
    venue: Optional[str] = None  # where it was traded: 'offer', 'tibet', 'forge' (None: made up)
    height: Optional[int] = None  # the block
    off_scale: bool = False  # far from the price around it and small (mark_off_scale): not in the candle's prices


@dataclass
class Candle:
    start: int  # the first second of its bucket
    tf: int
    open: float
    close: float
    high: float
    low: float
    trades: int = 0
    base_volume: float = 0.0
    quote_volume: float = 0.0
    buy_volume: float = 0.0  # quote volume of the buys (the side is known only for a pool swap)
    sell_volume: float = 0.0
    off: list = field(default_factory=list)  # its off-scale trades (counted in the volume, not in the prices)
    only_off: bool = False  # only off-scale trades: its prices are theirs, it is drawn only when selected
    full: Optional[tuple] = None  # (open, close, high, low) with the off-scale trades

    @property
    def up(self) -> bool:
        return self.close >= self.open

    def with_off(self) -> 'Candle':
        """The candle with its off-scale trades in its prices (itself when it has none)"""
        if not self.full:
            return self
        o, c, h, lo = self.full
        return replace(self, open=o, close=c, high=h, low=lo)


def bucket_start(timestamp: int, tf: int) -> int:
    offset = WEEK_OFFSET if tf == 7 * 86400 else 0
    return (timestamp + offset) // tf * tf - offset


def make_candles(trades: List[Trade], tf: int, min_quote: float = 0.0) -> List[Optional[Candle]]:
    """One entry a bucket of tf seconds, from the bucket of the first trade to the one of the
    last: a Candle, or None when the bucket has no trade (a gap). The trades are taken in the order
    of time, and in their order for the same time (the trades of one block share its time).
    A trade worth less than min_quote (dust: a 28 mojo sale, a test swap) counts in the volume
    but does not set the prices; a bucket with only such trades is a gap. An off-scale trade
    (Trade.off_scale) counts in the volume too, and sets only the prices of Candle.full; a bucket
    with only off-scale trades (and dust) has their prices, with only_off"""
    trades = sorted(trades, key=lambda t: t.timestamp)  # stable: a block keeps its order
    if not trades:
        return []
    first = bucket_start(trades[0].timestamp, tf)
    last = bucket_start(trades[-1].timestamp, tf)
    out: List[Optional[Candle]] = [None] * ((last - first) // tf + 1)
    buckets = {}
    for t in trades:
        buckets.setdefault((bucket_start(t.timestamp, tf) - first) // tf, []).append(t)
    for i, ts in buckets.items():
        priced = [t for t in ts if t.quote_amount >= min_quote]
        normal = [t for t in priced if not t.off_scale]
        src = normal or priced
        if not src:
            continue  # dust only: a gap
        c = out[i] = Candle(first + i * tf, tf, src[0].price, src[-1].price, max(t.price for t in src),
                            min(t.price for t in src), trades=len(ts),
                            base_volume=sum(t.base_amount for t in ts), quote_volume=sum(t.quote_amount for t in ts),
                            buy_volume=sum(t.quote_amount for t in ts if t.side == 'buy'),
                            sell_volume=sum(t.quote_amount for t in ts if t.side == 'sell'))
        c.off = [t for t in priced if t.off_scale]
        c.only_off = not normal
        if c.off:
            c.full = (priced[0].price, priced[-1].price, max(t.price for t in priced), min(t.price for t in priced))
    # the gaps at the ends (dust only) are not candles
    while out and out[-1] is None:
        out.pop()
    start = next((k for k, c in enumerate(out) if c is not None), len(out))
    return out[start:]


def mark_off_scale(trades: List[Trade], min_quote: float = 0.0) -> int:
    """Set Trade.off_scale on the trades that would make the graph unreadable: a price more than
    OFF_SCALE_FACTOR times from the median of the OFF_SCALE_NEIGHBORS trades on each side (not the
    trade) and a small trade: what it is worth at that median, the smaller of its two halves, under
    OFF_SCALE_SHARE of their quote volume (an absurd price inflates one half, so the other is
    measured). A real move has many trades or volume: it is not marked. Dust (under min_quote)
    is not looked at, it does not set prices. Returns how many are marked"""
    priced = sorted((t for t in trades if t.quote_amount >= min_quote and t.price > 0), key=lambda t: t.timestamp)
    for t in trades:
        t.off_scale = False
    n = OFF_SCALE_NEIGHBORS
    marked = 0
    for k, t in enumerate(priced):
        near = priced[max(0, k - n):k] + priced[k + 1:k + 1 + n]
        if len(near) < OFF_SCALE_MIN_NEIGHBORS:
            continue
        ref = statistics.median(x.price for x in near)
        if ref <= 0 or ref / OFF_SCALE_FACTOR <= t.price <= ref * OFF_SCALE_FACTOR:
            continue
        worth = min(t.base_amount * ref, t.quote_amount)
        if worth <= OFF_SCALE_SHARE * (sum(x.quote_amount for x in near) + worth):
            t.off_scale = True
            marked += 1
    return marked


def from_dexie_trades(dexie_trades: list) -> List[Trade]:
    """The trades of the Dexie history (UIgraph's old format: price, base_volume, target_volume,
    trade_timestamp in seconds, type)"""
    return [Trade(int(d['trade_timestamp']), float(d['price']), float(d.get('base_volume', 0)),
                  float(d.get('target_volume', 0)), d.get('type')) for d in dexie_trades]


def default_time_frame(trades: List[Trade], columns: int) -> int:
    """The index in TIME_FRAMES of the shortest frame that shows all the trades in at most 3
    screens of columns"""
    if not trades:
        return 3
    span = max(t.timestamp for t in trades) - min(t.timestamp for t in trades)
    for i, (_, tf) in enumerate(TIME_FRAMES):
        if span // tf + 1 <= 3 * max(columns, 1):
            return i
    return len(TIME_FRAMES) - 1


def price_decimals(value: float, significant: int = 4) -> int:
    """The decimals that show `significant` digits of value (0 for big values)"""
    if value == 0 or not math.isfinite(value):
        return 2
    return max(0, significant - 1 - math.floor(math.log10(abs(value))))


def format_price(value: float, significant: int = 4) -> str:
    return f"{value:,.{price_decimals(value, significant)}f}"


def nice_ticks(low: float, high: float, count: int) -> list:
    """About `count` round values (1, 2, 5 times a power of ten) between low and high"""
    if count < 1 or high <= low:
        return []
    raw = (high - low) / count
    power = 10 ** math.floor(math.log10(raw))
    steps = [m * power for m in (0.1, 0.2, 0.5, 1, 2, 5, 10)]
    # the smallest round step that gives at most `count` + 1 ticks (and at least 2)
    for step in steps:
        first = math.ceil(low / step) * step
        n = int(math.floor((high - first) / step + 1e-9)) + 1
        if 2 <= n <= count + 1:
            return [first + k * step for k in range(n)]
    return [low, high]


def tick_label(value: float, ticks: list) -> str:
    """A tick with the decimals of the step between the ticks"""
    step = abs(ticks[1] - ticks[0]) if len(ticks) > 1 else abs(value)
    decimals = max(0, -math.floor(math.log10(step))) if step > 0 else 2
    return f"{value:,.{decimals}f}"


def band_id(t: int, unit) -> int:
    """The band of `unit` (seconds, 'month' or 'year') that holds t; two bands next to each other
    have a different parity (UTC, as the candles)"""
    if unit == 'month':
        d = time.gmtime(t)
        return d.tm_year * 12 + d.tm_mon - 1
    if unit == 'year':
        return time.gmtime(t).tm_year
    return t // unit


def band_row(starts: list, unit, fmt: str, day_fmt=None) -> list:
    """The bands of `unit` on the columns that start at `starts`: [band id, first column, columns,
    text], as ELEMENTS.heatmap_band_row. The text is '' when it does not fit in its band with a
    space after it. With day_fmt (first, new day): a band at the start of a day has only the day,
    the first label shown has the day too"""
    bands = []
    for x, t in enumerate(starts):
        b = band_id(t, unit)
        if bands and bands[-1][0] == b:
            bands[-1][2] += 1
        else:
            bands.append([b, x, 1, time.gmtime(t)])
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


def selection_label_rows(c: Candle, y_of, rows: int) -> list:
    """[(row, letter, price)] of the open, high, low and close of the selected candle on the price
    axis, from the top: high, then open and close in their order, then low. Each on the row of its
    price, or the next free one when two prices share a row (a small candle)"""
    up = c.close >= c.open
    order = [('H', c.high), ('C', c.close), ('O', c.open), ('L', c.low)] if up else \
        [('H', c.high), ('O', c.open), ('C', c.close), ('L', c.low)]
    wanted = [y_of(v) // 2 for _, v in order]
    placed = []
    for w in wanted:  # top to bottom, each under the one before
        placed.append(max(w, placed[-1] + 1) if placed else w)
    over = placed[-1] - (rows - 1)
    if over > 0:  # past the bottom: up again, from the last one
        placed[-1] -= over
        for k in range(len(placed) - 2, -1, -1):
            placed[k] = min(placed[k], placed[k + 1] - 1)
    return [(r, letter, v) for r, (letter, v) in zip(placed, order) if r >= 0]


def time_frames_width() -> int:
    """The columns of the time frame names on the top bar"""
    return sum(len(n) + 2 for n, _ in TIME_FRAMES)


def candle_char(body_up: bool, body_low: bool, wick_up: bool, wick_low: bool) -> str:
    """The character of one row of a candle, from what is in its upper and lower half"""
    if body_up and body_low:
        return '┃'
    if body_up:
        return '╿' if wick_low else '╹'
    if body_low:
        return '╽' if wick_up else '╻'
    if wick_up and wick_low:
        return '│'
    if wick_up:
        return '╵'
    if wick_low:
        return '╷'
    return ' '


def candle_rows(candle: Candle, y_of) -> dict:
    """row -> character of a candle; y_of(price) is its half row (0 at the top). An open equal to
    the close (no body) is drawn as a line across, with the wick that goes on above or below"""
    top, bottom = y_of(candle.high), y_of(candle.low)
    body_top, body_bottom = sorted((y_of(candle.open), y_of(candle.close)))
    rows = {}
    if body_top == body_bottom and candle.open == candle.close:
        row = body_top // 2
        for r in range(top // 2, bottom // 2 + 1):
            if r == row:
                continue
            halves = [(2 * r + h) for h in (0, 1)]
            rows[r] = candle_char(False, False, top <= halves[0] <= bottom, top <= halves[1] <= bottom)
        above, below = top < 2 * row, bottom > 2 * row + 1
        rows[row] = '┿' if above and below else '┷' if above else '┯' if below else '━'
        return rows
    for r in range(top // 2, bottom // 2 + 1):
        up, low = 2 * r, 2 * r + 1
        rows[r] = candle_char(body_top <= up <= body_bottom, body_top <= low <= body_bottom,
                              top <= up <= bottom, top <= low <= bottom)
    return rows


def trades_text(n: int) -> str:
    return f"{n:,} trade" if n == 1 else f"{n:,} trades"


def put(win, y: int, x: int, text: str, pair: int, bold: bool = False):
    """addstr that does not raise at the right and bottom edges"""
    h, w = win.getmaxyx()
    if y < 0 or y >= h or x >= w or x < 0:
        return
    text = text[:w - x]
    try:
        win.addstr(y, x, text, curses.color_pair(pair) | (curses.A_BOLD if bold else 0))
    except curses.error:
        pass  # the bottom right cell


def create_candle_graph(win, screenState: ScreenState, keyboardState: KeyboardState, parent_scope: Scope,
                        name: str, pos: UIgraph.Point, size: UIgraph.Point, trades: List[Trade],
                        quote: str = 'XCH', base: str = 'CAT', top_left: int = None,
                        min_quote: float = 0.0) -> Scope:
    """The candle graph of `trades` (prices in `quote` for one `base`), laid out as the heat map
    (ELEMENTS.create_time_heatmap, docs/ui-rules.md 9 and 10):
    - 2 rows above pos (the row of the tab titles), at the right: the value of the selection and
      the names of the time frames, white on the tab background, the row under them in it too;
      the value stops at top_left (the end of the tabs): shorter, then not drawn;
    - pos: the top bands, then the column bands (dark on white over the selected candle);
    - the candles on the column bands' two shades, the price labels on the right (and the open,
      high, low, close of the selected candle on their rows), the volume bars when there is room;
    - the bottom line, white under the selected candle.
    The right line goes from the top bar to the bottom line, and the bottom line is the frame:
    both only while the graph is selected. It uses size.y rows from pos. A trade worth less than
    min_quote does not set the prices (make_candles). Returns its scope"""
    scope_name = f"{parent_scope.id}_{name}"
    if scope_name not in screenState.scopes:
        scope = Scope(scope_name, parent_scope.screen, screenState)
        scope.parent_scope = parent_scope
        scope.main_scope = parent_scope
        scope.exec = ScopeActions.activate_scope
        scope.exec_own = lambda s, *args: s
        scope.keyboard_exec = KEYBOARD.heatmap_execution  # enter and esc only, the rest is here
        parent_scope.sub_scopes[scope_name] = scope
    scope: Scope = screenState.scopes[scope_name]
    scope.set_visible()
    scope.base_point = pos
    data = scope.data
    active = screenState.activeScope is scope
    framed = active or scope.selected()

    colors = screenState.colors
    cc = screenState.cursesColors

    def rgb(color_name):
        return UIgraph.customColors_findByValue(cc, colors[color_name])

    def pair(fg_rgb, bg_rgb):
        return UIgraph.addCustomColorTuple((tuple(fg_rgb), tuple(bg_rgb)), cc)

    def lighter(color, amount):
        L, a, b = HEAT.rgb_to_oklab(color)
        out = tuple(int(round(v)) for v in HEAT.oklab_to_rgb((L + amount, a, b)))
        UIgraph.addCustomColor(out, cc)
        return out

    for c in (CANDLE_UP_RGB, CANDLE_DOWN_RGB, VOLUME_RGB):
        UIgraph.addCustomColor(c, cc)
    soft = rgb("tab_soft")
    shades = [soft, lighter(soft, BAND_LIGHTNESS)]
    grid = lighter(soft, GRID_LIGHTNESS)
    white, yellow, tab_dark = rgb("white"), rgb("yellow_bee"), rgb("tab_dark")
    P_up = [pair(CANDLE_UP_RGB, s) for s in shades]
    P_down = [pair(CANDLE_DOWN_RGB, s) for s in shades]
    P_volume = [pair(VOLUME_RGB, s) for s in shades]
    P_cursor = [pair(yellow, s) for s in shades]
    off_color = rgb("orange_ee")
    P_off = [pair(off_color, s) for s in shades]
    P_off_bar = pair(off_color, soft)  # the warning on the top bar (tab background)
    P_grid = [pair(grid, s) for s in shades]
    P_axis = [pair(white, s) for s in shades]
    P_axis_selection = pair(tab_dark, white)
    P_label = pair(rgb("gray"), soft)
    P_label_selected = pair(yellow, soft)
    P_selection = UIgraph.addCustomColorTuple((colors["white"], colors["background"]), cc)
    P_frame = screenState.colorPairs["body" if active else "win_selected"]
    P_scale = screenState.colorPairs["title"]
    P_scale_selected = screenState.colorPairs["xch"]

    x_right = pos.x + size.x - 1  # the right line
    width = size.x - 1
    rows = size.y - 3  # the two band rows and the bottom line
    volume_rows = VOLUME_ROWS if rows >= MIN_GRAPH_ROWS + VOLUME_ROWS + 4 else 0
    rows -= volume_rows
    graph_y = pos.y + 2
    bottom_y = graph_y + rows + volume_rows

    def right_line():
        for y in (pos.y - 2, pos.y - 1):
            put(win, y, x_right, '▌' if framed else ' ', P_frame if framed else P_scale)
        for y in range(pos.y, bottom_y):
            put(win, y, x_right, '▌' if framed else ' ', P_frame)
        put(win, bottom_y, pos.x, ('▀' * width + '▘') if framed else ' ' * size.x, P_frame)

    def top_bar(info_texts, tf_idx):
        """the time frame names at the right end, the first value that fits on their left"""
        x_names = x_right - time_frames_width()
        x = x_names
        put(win, pos.y - 1, x, ' ' * (x_right - x), P_scale)
        for n, (tname, _) in enumerate(TIME_FRAMES):
            put(win, pos.y - 2, x, f" {tname} ", P_scale_selected if n == tf_idx else P_scale, True)
            x += len(tname) + 2
        x_min = pos.x if top_left is None else top_left
        for info in info_texts:
            text, warning = info if isinstance(info, tuple) else (info, '')
            text = f" {text} " if text else ' '
            warning = f"{warning} " if warning else ''
            x0 = x_names - INFO_GAP - len(text) - len(warning)
            if x0 >= x_min:
                put(win, pos.y - 2, x0, text, P_scale, True)
                put(win, pos.y - 2, x0 + len(text), warning, P_off_bar, True)
                put(win, pos.y - 1, x0, ' ' * (len(text) + len(warning)), P_scale)
                break

    def empty(text):
        for y in range(pos.y, bottom_y):
            put(win, y, pos.x, ' ' * width, P_axis[0])
        put(win, graph_y + rows // 2, pos.x + 1, text, P_axis[0])
        top_bar([], data.get('tf_idx', 3))
        right_line()
        return scope

    if not trades:
        data['candles'] = []
        return empty("no trades")

    # the time frame and the candles (built again only when the trades or the frame change)
    if 'tf_idx' not in data:
        data['tf_idx'] = default_time_frame(trades, width - 12)
    key = (id(trades), len(trades), data['tf_idx'], min_quote)
    if data.get('candles_key') != key:
        data['candles_key'] = key
        data['candles'] = make_candles(trades, TIME_FRAMES[data['tf_idx']][1], min_quote)
    candles: List[Optional[Candle]] = data['candles']
    if not candles:
        return empty(f"only trades under {format_price(min_quote)} {quote}")
    tf_name, tf = TIME_FRAMES[data['tf_idx']]
    if 'sel' not in data or data.get('follow', True):
        data['sel'] = len(candles) - 1

    if active:
        keys = keyboardState.keys
        if keyboardState.moveLeft:
            data['sel'] -= 1
        if keyboardState.moveRight:
            data['sel'] += 1
        if '0' in keys:
            data['sel'] = len(candles) - 1
        if 'g' in keys:  # the dashed lines at the price labels
            data['grid'] = not data.get('grid', True)
        for k, step in (('i', -1), ('o', 1)):
            if k in keys and 0 <= data['tf_idx'] + step < len(TIME_FRAMES):
                # keep the time of the selection in the new frame
                sel_time = candles[0].start + min(max(data['sel'], 0), len(candles) - 1) * tf
                data['tf_idx'] += step
                tf_name, tf = TIME_FRAMES[data['tf_idx']]
                data['candles_key'] = (id(trades), len(trades), data['tf_idx'], min_quote)
                candles = data['candles'] = make_candles(trades, tf, min_quote)
                data['sel'] = (bucket_start(sel_time, tf) - candles[0].start) // tf
        screenState.footer_text += (f"| candle=←→ | time frame=i o | newest=0 "
                                    f"| price lines=g ({'on' if data.get('grid', True) else 'off'}) ")
    elif scope.selected():
        screenState.footer_text += "| graph=enter "
    data['sel'] = min(max(data['sel'], 0), len(candles) - 1)
    data['follow'] = data['sel'] == len(candles) - 1
    sel = data['sel']
    first_start = candles[0].start
    # the selected candle with off-scale trades has them in its prices, and the scale follows it
    # (only while the keys go to the graph: not when the screen opens on it); the others leave
    # them out, with a mark on the edge
    expanded = sel if active and candles[sel] is not None and candles[sel].off else None

    def view(i):
        c = candles[i]
        return c.with_off() if c is not None and i == expanded else c

    # the visible candles give the price range, the labels its width: twice, so they agree
    label_w = 10
    first = data.get('first', 0)
    for _ in range(3):
        columns = max(width - label_w, 1)
        if sel < first:
            first = sel
        elif sel >= first + columns:
            first = sel - columns + 1
        first = min(max(first, 0), max(len(candles) - columns, 0))
        visible = range(first, min(first + columns, len(candles)))
        shown = [view(i) for i in visible if candles[i] is not None and (not candles[i].only_off or i == expanded)] or \
            [c for c in candles if c is not None and not c.only_off] or [c for c in candles if c is not None]
        low, high = min(c.low for c in shown), max(c.high for c in shown)
        max_volume = max([candles[i].quote_volume for i in visible if candles[i] is not None] or
                         [c.quote_volume for c in shown])
        if high == low:  # one price only: a band around it
            pad = abs(high) * 0.01 or 1.0
            low, high = low - pad, high + pad
        pad = (high - low) * 0.04
        low, high = low - pad, high + pad
        ticks = nice_ticks(low, high, max(rows // 3, 2))
        labels = [tick_label(t, ticks) for t in ticks]
        # the prices of a selected candle too, with their letter, so the width does not jump
        widest = max([len(format_price(v)) for v in (low, high)] +
                     ([len(format_price(max_volume, 3))] if volume_rows else [])) + 2
        label_w = max([len(s) for s in labels] + [widest, 6]) + 2
    data['first'] = first
    shown_columns = min(columns, len(candles) - first)
    offset = columns - shown_columns  # short history: the candles on the right, empty time on the left
    starts = [first_start + (first + x - offset) * tf for x in range(columns)]
    column_unit, top_unit, column_fmt, top_fmt, day_fmt = TIME_BANDS[tf_name]
    shade = [band_id(t, column_unit) % 2 for t in starts]
    halves = rows * 2

    def y_of(price):
        return min(max(int(round((high - price) / (high - low) * (halves - 1))), 0), halves - 1)

    # the band rows: the top bands, then the column bands (dark on white over the selection)
    for y, unit, fmt, first_fmt in ((pos.y, top_unit, top_fmt, day_fmt), (pos.y + 1, column_unit, column_fmt, None)):
        put(win, y, pos.x, ' ' * width, P_axis[0])
        for b, x, n, text in band_row(starts, unit, fmt, first_fmt):
            put(win, y, pos.x + x, f"{text:<{n}}", P_axis[b % 2])
    sel_x = sel - first + offset
    if 0 <= sel_x < columns and framed:
        row_text = ''.join(f"{text:<{n}}" for _, _, n, text in band_row(starts, column_unit, column_fmt))
        put(win, pos.y + 1, pos.x + sel_x, row_text[sel_x], P_axis_selection)

    # the background of the candles and the volume, and the dashed price lines
    grid_rows = {y_of(t) // 2 for t in ticks} if data.get('grid', True) else set()
    bands = []  # (first column, columns, shade): a band is drawn in one go
    for k, band in itertools.groupby(shade):
        bands.append((bands[-1][0] + bands[-1][1] if bands else 0, len(list(band)), k))
    for r in range(rows + volume_rows):
        line = graph_y + r
        for x, n, k in bands:
            put(win, line, pos.x + x, (GRID_CHAR if r in grid_rows else ' ') * n,
                P_grid[k] if r in grid_rows else P_axis[k])
        put(win, line, pos.x + columns, ' ' * label_w, P_axis[0])

    # the price labels, and the prices of the selected candle on their rows (they win the row)
    label_x = pos.x + columns
    c_sel = view(sel) if framed else None
    taken = {}
    if c_sel is not None:
        taken = {r: f"{letter} {format_price(v)}" for r, letter, v in selection_label_rows(c_sel, y_of, rows)}
    for t, s in zip(ticks, labels):
        r = y_of(t) // 2
        if r not in taken:
            put(win, graph_y + r, label_x, s.rjust(label_w - 1), P_label)
    for r, text in taken.items():
        put(win, graph_y + r, label_x, text.rjust(label_w - 1), P_label_selected, True)

    # the volume labels: the biggest bar in gray on the top row, the selected one on the row of its top
    def volume_level(c):
        return round(c.quote_volume / max_volume * (volume_rows * 8)) if max_volume > 0 else 0

    sel_volume = None  # (row, text) of the selected candle's volume
    if volume_rows and max_volume > 0:
        if c_sel is not None:
            vr = volume_rows - 1 - (max(volume_level(c_sel), 1) - 1) // 8
            sel_volume = (rows + vr, f"V {format_price(c_sel.quote_volume, 3)}")
        if sel_volume is None or sel_volume[0] != rows:
            put(win, graph_y + rows, label_x, format_price(max_volume, 3).rjust(label_w - 1), P_label)
        if sel_volume is not None:
            put(win, graph_y + sel_volume[0], label_x, sel_volume[1].rjust(label_w - 1), P_label_selected, True)

    # the candles and the volume bars
    for x in range(shown_columns):
        i = first + x
        c = candles[i]
        if c is None:
            continue
        x += offset
        k = shade[x]
        P = P_cursor[k] if i == sel and framed else (P_up[k] if c.up else P_down[k])
        if not c.only_off or i == expanded:
            for r, ch in candle_rows(view(i), y_of).items():
                if ch != ' ':
                    put(win, graph_y + r, pos.x + x, ch, P)
        if c.off and i != expanded:  # its off-scale trades: a mark on the edge they are beyond
            mid = (high + low) / 2
            top, bottom = (mid, mid) if c.only_off else (c.high, c.low)
            if any(t.price > top for t in c.off):
                put(win, graph_y, pos.x + x, OFF_SCALE_UP, P_off[k], True)
            if any(t.price < bottom for t in c.off):
                put(win, graph_y + rows - 1, pos.x + x, OFF_SCALE_DOWN, P_off[k], True)
        if volume_rows and max_volume > 0:
            level = volume_level(c)
            for vr in range(volume_rows):
                part = min(max(level - (volume_rows - 1 - vr) * 8, 0), 8)
                if part:
                    put(win, graph_y + rows + vr, pos.x + x, VOLUME_BLOCKS[part],
                        P_cursor[k] if i == sel and framed else P_volume[k])

    # TEST: the same prices next to the selected candle, on its right (on its left near the edge)
    beside = dict(taken)
    if sel_volume is not None:
        beside[sel_volume[0]] = sel_volume[1]
    if beside and 0 <= sel_x < columns:
        w = max(len(t) for t in beside.values()) + 2
        x0 = sel_x + 1 if sel_x + 1 + w <= columns else sel_x - w
        if x0 >= 0:
            for r, text in beside.items():
                text = f" {text:<{w - 2}} " if x0 > sel_x else f" {text:>{w - 2}} "
                for j, ch in enumerate(text):
                    x = x0 + j
                    put(win, graph_y + r, pos.x + x, ch, P_cursor[shade[x]], True)

    # the right line and the bottom line (white under the selected candle)
    right_line()
    if framed and 0 <= sel_x < columns:
        put(win, bottom_y, pos.x + sel_x, '▀', P_selection)

    # the top bar: the value of the selection (shorter when there is no room), the time frames
    c = candles[sel]
    when = f"{datetime.fromtimestamp(first_start + sel * tf, timezone.utc):%Y-%m-%d %H:%M}"
    if c is None:
        infos = [f"{when} · no trades"]
    elif c.off:  # the warning stays when the rest is shortened
        n = len(c.off)
        warning = f"{n} off-scale trade{'s' if n > 1 else ''}" + ('' if sel == expanded else ', not in the scale')
        infos = [(f"{when} · {trades_text(c.trades)} · {format_price(c.quote_volume, 3)} {quote} ·", warning),
                 (f"{when} ·", warning), ('', warning), ('', f"{n} off-scale")]
    else:
        infos = [f"{when} · {trades_text(c.trades)} · {format_price(c.quote_volume, 3)} {quote}",
                 f"{when} · {trades_text(c.trades)}", when[5:]]
    top_bar(infos, data['tf_idx'])
    return scope


# TEST (the candle test screen): trades made up, to see the graph on every shape of data
SAMPLE_SETS = ['random walk', 'pump and dump', 'one price', 'gaps', 'one trade', 'tiny prices', 'no trades']


def sample_trades(kind: str, now: int = None) -> List[Trade]:
    """Made up trades: a block every ~52 s carries a trade now and then"""
    import random
    rng = random.Random(kind)
    now = int(now or time.time())
    out = []

    def walk(n, start_price, span, vol, drift=0.0, t0=None):
        p = start_price
        t0 = now - span if t0 is None else t0
        for k in range(n):
            ts = t0 + int(span * k / n) + rng.randint(0, 50)
            p *= math.exp(rng.gauss(drift, vol))
            base = rng.expovariate(1 / 50)
            out.append(Trade(ts, p, base, base * p, rng.choice(['buy', 'sell', None])))

    match kind:
        case 'random walk':
            walk(3000, 0.04, 30 * 86400, 0.01)
        case 'pump and dump':
            walk(600, 0.002, 10 * 86400, 0.01, t0=now - 30 * 86400)
            walk(300, out[-1].price, 2 * 86400, 0.02, drift=0.01, t0=now - 20 * 86400)
            walk(900, out[-1].price, 18 * 86400, 0.015, drift=-0.004, t0=now - 18 * 86400)
        case 'one price':
            for k in range(200):
                out.append(Trade(now - 5 * 86400 + k * 2000, 0.05, 10, 0.5, None))
        case 'gaps':
            for day in (40, 39, 25, 24, 23, 5, 1):
                walk(40, out[-1].price if out else 1.2, 86400, 0.02, t0=now - day * 86400)
        case 'one trade':
            out.append(Trade(now - 3600, 0.0412, 100, 4.12, 'buy'))
        case 'tiny prices':
            walk(2000, 0.00000123, 20 * 86400, 0.02)
        case 'no trades':
            pass
    return out
