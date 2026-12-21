"""The trades PRICEtiller reads from the chain, checked against Dexie (PLAN: CAT prices from
the spends).

An integration test, nothing is stored: it scans the last PRICE_TEST_DAYS days (default 2) of
the node DB with PRICEtiller, fetches from Dexie the offers completed and the trades of the same
window, and checks that Dexie's are found in ours. Skipped without the node DB or Dexie.

    .venv/bin/pytest tests/test_prices_dexie.py -s
    PRICE_TEST_DAYS=7 .venv/bin/pytest tests/test_prices_dexie.py -s
    PRICE_TEST_END=2025-03-31 PRICE_TEST_DAYS=7 .venv/bin/pytest tests/test_prices_dexie.py -s

PRICE_TEST_END is a height or a day (YYYY-MM-DD, UTC): the window is the DAYS before it. Dexie
gives only its last 10,000 completed offers (100 pages, back to 2026-08-22 on 2026-11-16): an
older window checks the trades only (the offers test is skipped).

Each run adds its result to RECORD_PATH (logs/dexie_checks.json, not in git): the window, the
counts, and every Dexie offer and trade not found, so we see if the misses grow. Not written with
PRICE_TEST_RECORD=0.

What Dexie has that we do not: nothing, by design. What we have that Dexie does not: the trades
of CATs not listed there, Forge swaps not routed by Dexie, each part of a routed trade. So the
test is one-way: Dexie's items found in ours. Measured 2026-11-14 on the last 30 days: 99.0% of
the offers (2,763 of 2,791), 99.4% of the trades; March 2025: 95.4% of the trades. After the
side search by spend bundle (2026-11-15): 99.8% of the offers (2,785 of 2,791).
"""
import calendar
import json
import os
import re
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import requests

import src.CONFtiller as CONF
import src.PRICEtiller as PR
import src.SCANtiller as SCAN

DAYS = float(os.environ.get('PRICE_TEST_DAYS', 2))
END = os.environ.get('PRICE_TEST_END')  # a height or YYYY-MM-DD; the window ends there (default: the tip)
RECORD = os.environ.get('PRICE_TEST_RECORD', '1') != '0'
RECORD_PATH = Path('logs/dexie_checks.json')
HEIGHTS_A_DAY = 4_608  # a block every 18.75 s
TIP_MARGIN = 100  # heights left out at the tip: Dexie marks an offer completed a little after the block
OFFERS_MIN = 0.97  # Dexie's completed offers found with both halves equal (measured 99.8%)
TRADES_MIN = 0.95  # Dexie's trades found (measured 99.4% and 95.4%)
MIN_SAMPLE = 20  # fewer Dexie items than this: the window is too quiet to judge
TIME_TOL = 600  # s between the block time and Dexie's trade time
POOL_XCH_TOL = 0.10  # a pool swap: Dexie gives what the user paid, with the front end's fee
DEXIE = 'https://api.dexie.space'
LP_PREFIX = 'TIBET-'  # Dexie's code of a TibetSwap LP token (TIBET-BEPE-XCH)
HEX64 = re.compile(r'^[0-9a-f]{64}$')


# ---- Dexie ----

def dexie_get(path: str, **params) -> dict:
    """GET a Dexie API path, with retries (429: wait)"""
    for k in range(6):
        try:
            r = requests.get(f'{DEXIE}{path}', params=params, timeout=60)
            if r.status_code == 429:
                time.sleep(5 * (k + 1))
                continue
            r.raise_for_status()
            return r.json()
        except requests.RequestException:
            time.sleep(3 * (k + 1))
    raise RuntimeError(f'Dexie: {path} {params}')


def dexie_offers(start: int, end: int) -> list:
    """Dexie's completed offers spent in the heights [start, end): newest first, page by page,
    until a whole page is older than start"""
    out = []
    for page in range(1, 101):
        offers = dexie_get('/v1/offers', status=4, page_size=100, page=page).get('offers') or []
        if not offers:
            break
        heights = [o['spent_block_index'] for o in offers if o.get('spent_block_index') is not None]
        out += [o for o in offers if o.get('spent_block_index') is not None and start <= o['spent_block_index'] < end]
        if heights and max(heights) < start:
            break
        time.sleep(0.2)
    return out


def dexie_trades(start_ts: int, end_ts: int) -> list:
    """Dexie's trades (offers and pool swaps, against XCH) between the times [start_ts, end_ts),
    of the tickers with a volume in the last 7 or 30 days"""
    tickers = dexie_get('/v2/prices/tickers')['tickers']
    # the tickers traded lately: only for a window that ends now (an old window: all of them)
    volume = None if END else 'target_volume_7d' if DAYS <= 7 else 'target_volume_30d' if DAYS <= 30 else None
    tickers = [t for t in tickers if volume is None or float(t.get(volume) or 0) > 0]

    def trades_of(ticker):
        out, spans = [], [(start_ts * 1000, end_ts * 1000)]
        while spans:
            s, e = spans.pop()
            d = dexie_get('/v2/prices/historical_trades', ticker_id=f"{ticker['base_id']}_xch", start_time=s,
                          end_time=e, limit=1000)
            trades = d.get('trades') or []
            if len(trades) >= 1000 and e - s > 60_000:  # a full page: split the span
                m = (s + e) // 2
                spans += [(s, m), (m, e)]
                continue
            for x in trades:
                x['base_id'] = ticker['base_id']
                x['base_code'] = ticker['base_code']
            out += trades
        return out

    with ThreadPoolExecutor(max_workers=4) as pool:
        lists = list(pool.map(trades_of, tickers))
    seen, out = set(), []
    for x in (t for lst in lists for t in lst):
        key = (x['trade_id'], x['trade_timestamp'], x['base_volume'])
        if key not in seen and start_ts * 1000 <= x['trade_timestamp'] < end_ts * 1000:
            seen.add(key)
            out.append(x)
    return out


# ---- the window and the scan ----

def block_timestamp(conn, height: int) -> int:
    """The time of the first transaction block at or after height"""
    from chia_rs import BlockRecord
    for h, blob in conn.execute("SELECT height, block_record FROM full_blocks WHERE in_main_chain = 1 "
                                "AND height >= ? ORDER BY height LIMIT 200", (height,)):
        ts = BlockRecord.from_bytes(blob).timestamp
        if ts is not None:
            return int(ts)
    raise RuntimeError(f'no transaction block from {height}')


def height_at(conn, timestamp: int, tip: int) -> int:
    """The first height whose transaction block is at or after timestamp (a binary search)"""
    lo, hi = 0, tip
    while hi - lo > 200:
        mid = (lo + hi) // 2
        if block_timestamp(conn, mid) < timestamp:
            lo = mid
        else:
            hi = mid
    return hi


@pytest.fixture(scope='session')
def record(window):
    """The result of this run, added to RECORD_PATH at the end of the session"""
    start, end, start_ts, end_ts = window
    rec = {'run_at': time.strftime('%Y-%m-%d %H:%M', time.gmtime()), 'days': DAYS, 'heights': [start, end],
           'dates': [time.strftime('%Y-%m-%d %H:%M', time.gmtime(t)) for t in (start_ts, end_ts)]}
    yield rec
    if RECORD and ('offers' in rec or 'trades' in rec):
        runs = json.loads(RECORD_PATH.read_text()) if RECORD_PATH.exists() else []
        runs.append(rec)
        RECORD_PATH.parent.mkdir(exist_ok=True)
        RECORD_PATH.write_text(json.dumps(runs, indent=1) + '\n')
        print(f'recorded in {RECORD_PATH}')


@pytest.fixture(scope='session')
def window():
    """(start, end, start time, end time): the DAYS days before END (default: the tip of the node
    DB, short of TIP_MARGIN)"""
    if not Path(CONF.blockchain_db_path).exists():
        pytest.skip(f'no node DB at {CONF.blockchain_db_path}')
    try:
        dexie_get('/v2/prices/tickers')
    except RuntimeError:
        pytest.skip('Dexie not reachable')
    conn = SCAN.node_connection()
    try:
        tip = conn.execute("SELECT MAX(height) FROM full_blocks WHERE in_main_chain = 1").fetchone()[0]
        if END is None:
            end = tip - TIP_MARGIN
        elif END.isdigit():
            end = min(int(END), tip - TIP_MARGIN)
        else:
            end = min(height_at(conn, calendar.timegm(time.strptime(END, '%Y-%m-%d')), tip), tip - TIP_MARGIN)
        start = end - int(DAYS * HEIGHTS_A_DAY)
        start_ts, end_ts = block_timestamp(conn, start), block_timestamp(conn, end)
    finally:
        conn.close()
    print(f'\nwindow: heights {start:,} → {end:,} ({DAYS:g} days, tip {tip:,}), '
          f'{time.strftime("%Y-%m-%d %H:%M", time.gmtime(start_ts))} → {time.strftime("%Y-%m-%d %H:%M", time.gmtime(end_ts))} UTC')
    return start, end, start_ts, end_ts


@pytest.fixture(scope='session')
def scan(window):
    """(fills, trades, stats) of PRICEtiller on the window"""
    start, end, _, _ = window
    t = time.time()
    result = PR.scan_range(start, end, workers=CONF.PUZZLE_SCAN_WORKERS)
    fills, trades, stats = result['fills'], result['trades'], result['stats']
    stats['seconds'] = round(time.time() - t)
    print(f'scan: {stats}, ours: {dict(Counter((x["venue"], x["kind"]) for x in trades))}')
    return fills, trades, stats


@pytest.fixture(scope='session')
def offers(window):
    start, end, _, _ = window
    out = dexie_offers(start, end)
    print(f'dexie offers completed in the window: {len(out)}')
    return out


@pytest.fixture(scope='session')
def dtrades(window):
    _, _, start_ts, end_ts = window
    out = dexie_trades(start_ts, end_ts)
    print(f'dexie trades in the window: {len(out)}')
    return out


# ---- the comparison ----

def mojos(asset: str, amount) -> int:
    return round(float(amount) * (PR.XCH_MOJOS if asset == PR.XCH else PR.CAT_MOJOS))


def xch_cat(flows: dict):
    """(cat, cat mojos, xch mojos) of an XCH-CAT trade, None for the rest"""
    if len(flows) != 2 or PR.XCH not in flows:
        return None
    cat = next(a for a in flows if a != PR.XCH)
    return cat, abs(flows[cat]), abs(flows[PR.XCH])


def short(amounts: dict) -> dict:
    return {a[:8]: v for a, v in amounts.items()}


def test_scan_reads_every_block(scan):
    _, _, stats = scan
    assert stats['blocks'] > 0
    assert stats['errors'] == 0


def test_dexie_offers_are_found(scan, offers, record):
    """Each completed offer of Dexie (XCH and CATs, not NFTs) is a side of ours: it received what
    the maker requested and gave what the maker offered"""
    fills, _, _ = scan
    by_height = defaultdict(list)
    for height, _, _, received, gave in fills:
        by_height[height].append((received, gave))
    res, misses = Counter(), []
    for o in offers:
        items = o['offered'] + o['requested']
        if any(i.get('is_nft') or 'amount' not in i or not (i['id'] == PR.XCH or HEX64.match(i['id'])) for i in items):
            res['nft or other'] += 1
            continue
        requested = {i['id']: mojos(i['id'], i['amount']) for i in o['requested']}
        offered = {i['id']: mojos(i['id'], i['amount']) for i in o['offered']}
        sides = [s for s in by_height[o['spent_block_index']] if s[0] == requested]
        if any(s[1] == offered for s in sides):
            res['found'] += 1
        else:
            res['gave differs' if sides else 'not found'] += 1
            misses.append(f"{o['spent_block_index']} {o['id']}: offered {short(offered)} for {short(requested)}"
                          + (f", ours gave {short(sides[0][1])}" if sides else ''))
    checked = sum(v for k, v in res.items() if k != 'nft or other')
    print(f'dexie offers: {dict(res)}')
    if checked < MIN_SAMPLE:
        pytest.skip(f'only {checked} Dexie offers in the window (Dexie gives its last 10,000)')
    found = res['found'] / checked
    record['offers'] = {'checked': checked, 'found': res['found'], 'counts': dict(res), 'misses': misses}
    assert found >= OFFERS_MIN, f'{found:.1%} of {checked} found; misses:\n' + '\n'.join(misses[:20])


def test_dexie_trades_are_found(scan, dtrades, record):
    """Each trade of Dexie (an offer or a pool swap against XCH) is a trade of ours, at the block
    time, with the same CAT amount; the XCH equal for an offer, within the front end's fee for a
    pool. A TibetSwap LP token not found is liquidity added or removed through an offer: Dexie
    gives it as an LP/XCH trade, we keep its legs (XCH + CAT + LP, actions): counted apart, not
    checked (2026-11-16: 81 of 95 misses in 2025-03, 92 of 132 in 2024-06)"""
    _, trades, _ = scan
    ours = [t for t in trades if t['kind'] in ('trade', 'swap') and xch_cat(t['flows'])]
    index = defaultdict(list)
    for k, t in enumerate(ours):
        cat, c, _ = xch_cat(t['flows'])
        index[(cat, c)].append(k)
    matched, res, misses = set(), Counter(), []
    for x in dtrades:
        cat = x['base_id']
        c, xch, when = mojos(cat, x['base_volume']), mojos(PR.XCH, x['target_volume']), x['trade_timestamp'] / 1000
        hit = None
        for k in index.get((cat, c), ()):
            t = ours[k]
            if k in matched or abs(t['timestamp'] - when) > TIME_TOL:
                continue
            got = xch_cat(t['flows'])[2]
            if got == xch or (t['venue'] != 'offer' and abs(got - xch) <= POOL_XCH_TOL * max(got, xch)):
                hit = k
                break
        if hit is None and x['base_code'].startswith(LP_PREFIX):
            res['lp legs'] += 1  # liquidity through an offer: legs for us (XCH + CAT + LP), not a trade
        elif hit is None:
            res['not found'] += 1
            misses.append(f"{x['base_code']} {cat[:8]} {x['base_volume']} for {x['target_volume']} XCH at "
                          f"{time.strftime('%Y-%m-%d %H:%M', time.gmtime(when))} ({x['type']}) {x.get('trade_id')}")
        else:
            matched.add(hit)
            res['found ' + ours[hit]['venue']] += 1
    print(f'dexie trades: {dict(res)}; ours on dexie: '
          f'{dict(Counter((t["venue"], k in matched) for k, t in enumerate(ours)))}')
    checked = len(dtrades) - res['lp legs']
    if checked < MIN_SAMPLE:
        pytest.skip(f'only {checked} Dexie trades in the window')
    found = 1 - res['not found'] / checked
    record['trades'] = {'checked': checked, 'found': checked - res['not found'], 'counts': dict(res),
                        'misses': misses}
    assert found >= TRADES_MIN, f'{found:.1%} of {checked} found; misses:\n' + '\n'.join(misses[:20])
