"""The names of the CATs: the only place that asks for them.

Two sources today, Dexie and Spacescan, saved in CONF.DB_CAT_NAMES (table cat_name_source, one row a
CAT a source). A name is checked when the two agree on the ticker. Another source (a decentralized
name system) is one more fetcher in SOURCES: the screens read only load_cat_names.
"""
import sqlite3
import time
import unicodedata

import requests

import src.CONFtiller as CONF
from src.CONFtiller import logging, debug_logger

REFRESH_AFTER = 60 * 60  # seconds: the sources are asked again after this
REQUEST_TIMEOUT = 60
DEXIE_PAGE_SIZE = 100


def fetch_dexie() -> list:
    """[(asset_id, ticker, name, denom)] of the CATs on Dexie (without type=cat the list has also
    the NFT collections)"""
    out = []
    page = 1
    while True:
        r = requests.get(f"https://api.dexie.space/v1/assets?type=cat&page_size={DEXIE_PAGE_SIZE}&page={page}",
                         timeout=REQUEST_TIMEOUT).json()
        assets = r.get('assets') or []
        out += [(a['id'].lower(), a.get('code'), a.get('name'), a.get('denom')) for a in assets]
        if not assets or len(out) >= r.get('count', 0):
            return out
        page += 1


def fetch_spacescan() -> list:
    """[(asset_id, ticker, name, denom)] of the CATs on Spacescan (it has no denom)"""
    r = requests.get("https://api.spacescan.io/tokens", timeout=REQUEST_TIMEOUT).json()
    if r.get('status') != 'success':
        raise RuntimeError(f"spacescan answered {r.get('status')}")
    return [(c['asset_id'].lower(), c.get('symbol'), c.get('name'), None) for c in r.get('cats') or []]


SOURCES = {'dexie': fetch_dexie, 'spacescan': fetch_spacescan}


def connect(db_path=None):
    conn = sqlite3.connect(db_path or CONF.DB_CAT_NAMES, timeout=CONF.SQL_TIMEOUT)
    conn.execute("CREATE TABLE IF NOT EXISTS cat_name_source (asset_id TEXT, source TEXT, ticker TEXT, "
                 "name TEXT, denom INT, updated INT, PRIMARY KEY (asset_id, source))")
    return conn


def last_update(conn) -> dict:
    """source -> the time of its last fetch"""
    return dict(conn.execute("SELECT source, MAX(updated) FROM cat_name_source GROUP BY source").fetchall())


def clean_asset_id(asset_id):
    """The asset id as 64 lowercase hex characters, None when it is not 32 bytes (Spacescan has
    ids with a space or 0x in front, cut ones, and 'undefined')"""
    a = str(asset_id or '').strip().lower().removeprefix('0x')
    try:
        return a if len(bytes.fromhex(a)) == 32 else None
    except ValueError:
        return None


def refresh(db_path=None, force=False, progress=None) -> dict:
    """Ask the sources that were not asked for REFRESH_AFTER (all of them with force) and save
    what they answer. A source that fails keeps its old rows. Returns source -> error text"""
    errors = {}
    conn = connect(db_path)
    try:
        updated = last_update(conn)
        now = int(time.time())
        for source, fetch in SOURCES.items():
            if not force and now - (updated.get(source) or 0) < REFRESH_AFTER:
                continue
            if progress:
                progress(source)
            try:
                rows = fetch()
            except Exception as e:
                errors[source] = str(e)
                logging(debug_logger, "DEBUG", f"CAT names from {source} failed: {e}")
                continue
            rows = [(clean_asset_id(a), t, n, d) for a, t, n, d in rows]
            rows = [r for r in rows if r[0] is not None]
            with conn:
                conn.execute("DELETE FROM cat_name_source WHERE source = ?", (source,))
                conn.executemany("INSERT OR REPLACE INTO cat_name_source VALUES (?, ?, ?, ?, ?, ?)",
                                 [(a, source, t, n, d, now) for a, t, n, d in rows])
    finally:
        conn.close()
    return errors


def same_text(a, b) -> bool:
    """The same ticker or name written another way: case, spaces, quotes, emoji variation marks"""
    def norm(s):
        s = unicodedata.normalize('NFKC', s or '').casefold()
        return ''.join(ch for ch in s if not ch.isspace() and ch not in '"\'️⚠')
    return norm(a) == norm(b) and norm(a) != ''


def load_cat_names(db_path=None) -> dict:
    """asset id hex (no 0x) -> {'ticker', 'name', 'denom', 'sources': {source: (ticker, name)},
    'checked': both sources have it with the same ticker, 'shared_ticker': another CAT has the
    same ticker in a source}. The ticker and name are Dexie's when it has them"""
    try:
        conn = connect(db_path)
        try:
            rows = conn.execute("SELECT asset_id, source, ticker, name, denom FROM cat_name_source").fetchall()
        finally:
            conn.close()
    except sqlite3.Error as e:
        logging(debug_logger, "DEBUG", f"no CAT names: {e}")
        return {}

    cats = {}
    for asset_id, source, ticker, name, denom in rows:
        c = cats.setdefault(asset_id, {'sources': {}, 'denom': None})
        c['sources'][source] = (ticker, name)
        if denom:
            c['denom'] = denom

    by_ticker = {}
    for asset_id, c in cats.items():
        for ticker, _ in c['sources'].values():
            if ticker:
                by_ticker.setdefault((ticker or '').strip().casefold(), set()).add(asset_id)
    first = list(SOURCES)
    for asset_id, c in cats.items():
        src = c['sources']
        best = next((src[s] for s in first if s in src and src[s][0]), None) or \
            next((src[s] for s in first if s in src), (None, None))
        c['ticker'], c['name'] = best
        c['checked'] = len(src) == len(SOURCES) and all(same_text(t, best[0]) for t, _ in src.values())
        c['shared_ticker'] = any(len(by_ticker.get((t or '').strip().casefold(), ())) > 1
                                 for t, _ in src.values() if t)
    return cats


def display_names(cats: dict = None) -> dict:
    """asset id hex (no 0x) -> 'name (TICKER)', with '(not checked)' when the sources do not
    agree on it (the puzzle detail shows it next to a curried asset id)"""
    cats = load_cat_names() if cats is None else cats
    out = {}
    for asset_id, c in cats.items():
        text = f"{c['name']} ({c['ticker']})" if c['ticker'] else (c['name'] or '')
        if not c['checked']:
            text += ' (not checked)'
        out[asset_id] = text
    return out


def cat_name(asset_id: str, cats: dict = None):
    """{'ticker', 'name', 'denom', 'checked', ...} of one CAT, None when no source knows it"""
    cats = load_cat_names() if cats is None else cats
    return cats.get(str(asset_id).lower().removeprefix('0x'))
