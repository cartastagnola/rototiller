import ast
import json
import zstd
import copy
import traceback
import sqlite3
import time
import hashlib
import re
import shutil
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from enum import IntEnum
from typing import List, Tuple, Dict, Union, Callable

##### Data chunk loader
import threading

try:
    from chia.types.full_block import FullBlock
    from chia.consensus.block_record import BlockRecord
    from chia.types.spend_bundle import SpendBundle
    from chia.types.spend_bundle_conditions import SpendBundleConditions, SpendConditions
except ImportError:
    try:
        from chia_rs import FullBlock, BlockRecord, SpendBundle, SpendBundleConditions, SpendConditions
    except ImportError:
        raise ImportError("this chia-blockchain version is not supported: no FullBlock, BlockRecord, SpendBundle") from None

from chia_rs import CoinSpend, Coin
from chia_rs import Program as RsProgram
from chia.types.blockchain_format.program import Program as PyProgram
from chia_rs.sized_bytes import bytes32
from chia_rs.sized_ints import uint16, uint32, uint64, uint128
from clvm.casts import int_from_bytes, int_to_bytes
from chia.types.condition_opcodes import ConditionOpcode

from chia_rs import (ELIGIBLE_FOR_DEDUP, ELIGIBLE_FOR_FF, BLSCache, ConsensusConstants,
    G2Element, supports_fast_forward, validate_clvm_and_signature)

from chia.consensus.default_constants import DEFAULT_CONSTANTS
from chia.util.bech32m import decode_puzzle_hash, encode_puzzle_hash
from chia.wallet.singleton import SINGLETON_LAUNCHER_PUZZLE_HASH

from src.UTILStiller import timestamp_to_date
from src.CONFtiller import (
    debug_logger, logging, XCH_FAKETAIL, XCH_PREFIX, XCH_MOJO, CAT_MOJO, SQL_TIMEOUT, DB_SB)
import src.TYPEStiller as TYPES

import src.RPCtiller as RPC
import src.UTILStiller as UTILS
import src.PUZZLEtiller as PUZ
import src.CONFtiller as CONF




import csv
import os
from pathlib import Path



def print_json(dict):
    pass


def reconstruct_block_from_bytes(block_bytes: bytes):
    return FullBlock.from_bytes(zstd.decompress(block_bytes)).to_json_dict()


def reconstruct_block_record_from_bytes(block_bytes: bytes):
    return BlockRecord.from_bytes(block_bytes).to_json_dict()


# Load and save csv
def load_csv(path: Path):
    """Load all the row in the CSV file."""
    with open(path, newline="", encoding="utf-8") as f:
        #f = [row for row in f if not row.strip().startswith("#")]
        reader = csv.reader(f, quotechar="'", skipinitialspace=True)
        #next(reader, None)  # jump the first line
        return list(reader)


def load_csv_no_comments(path: Path):
    """Load a CSV file, skipping any lines that start with #."""
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.reader(
            (row for row in f if not row.strip().startswith("#")),
            quotechar="'",
            skipinitialspace=True
        )
        return list(reader)


def save_csv(path: Path, rows: list[tuple[str, str, str]]):
    """Write the rows, quoted with ' like load_csv reads them (a note with a comma)"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")

    with tmp_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, quotechar="'")
        writer.writerows(rows)
        f.flush()
        os.fsync(f.fileno())

    os.replace(tmp_path, path)


def get_connection(db_path):
    conn = sqlite3.connect(db_path, uri=True, timeout=CONF.SQL_TIMEOUT)
    conn.execute("PRAGMA journal_mode=WAL;")  # allow writing and reading concurrently
    conn.execute("PRAGMA synchronous=NORMAL;")  # Recommended for WAL mode
    return conn


# the state of a saved offer: NULL (not read yet), then one of SPLASH_STATUSES. closed: one of its
# coins was spent, taken or cancelled not found (an offer that asks nothing has no nonce)
SPLASH_STATUSES = ('active', 'taking', 'taken', 'cancelled', 'closed', 'expired', 'unreadable')
SPLASH_RECHECK_BLOCKS = 32  # an offer that ended in the last blocks is checked again: a reorg can undo it
SPLASH_BUNDLE_LINK_BLOCKS = 32  # an ended offer gets its bundle up to this many blocks later (the recorder confirms it late)
SPLASH_ENDED = ('taken', 'cancelled', 'closed', 'expired')
SPLASH_OFFER_COLUMNS = (
    ('status', 'TEXT'),            # SPLASH_STATUSES, NULL: not read or not checked yet
    ('offered', 'TEXT'),           # JSON [[asset, kind, amount]]: asset 'xch' or its id hex, amount in mojos
    ('requested', 'TEXT'),         # the same, what the maker asks
    ('expires_height', 'INTEGER'),  # the offer can not be taken from this height on
    ('expires_time', 'REAL'),       # the offer can not be taken in a block from this time on
    ('closed_height', 'INTEGER'),   # the height where one of its coins was spent (taken or cancelled)
    ('nonce', 'BLOB'),              # the nonce of its requested payments: the taker's settlement spend carries it
    ('bundle_hash', 'BLOB'),        # the bundle of the spend bundle DB that ended it (confirmed), or takes it (pending)
    ('ended_at', 'REAL'),           # when it stopped being active (the time of that block, or of the expiry)
    ('checked_height', 'INTEGER'),  # the chain tip of its last check
    ('partial_coin', 'BLOB'),       # a partial offer: the coin its text names (NULL: a normal offer)
    ('amount_left', 'INTEGER'),     # a partial offer: what is left of the offered amount, in mojos
    ('keep', 'INTEGER NOT NULL DEFAULT 0'),  # 1: in the offer watchlist, protected from policy deletes
)
SPLASH_READ_VERSION = 1  # user_version of the DB; 1: the partial offers are read
PARTIAL_MAX_FILLS = 10_000  # follow_partial_offer: no offer is followed longer


def splash_connection(db_path=None):
    """Open the local Splash offers database and ensure its schema exists."""
    path = Path(db_path or CONF.DB_SPLASH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=CONF.SQL_TIMEOUT)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS splash_offers ("
        "offer_digest TEXT PRIMARY KEY, "
        "offer TEXT NOT NULL, "
        "first_seen REAL NOT NULL, "
        "last_seen REAL NOT NULL, "
        "sightings INTEGER NOT NULL DEFAULT 1)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_splash_offers_last_seen "
                 "ON splash_offers(last_seen DESC)")
    # the state of an offer (SPLASH_STATUSES), read from the offer once (its coins, what it offers and
    # requests, when it expires) and checked on chain at each block (check_splash_offers)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(splash_offers)")}
    for name, kind in SPLASH_OFFER_COLUMNS:
        if name not in columns:
            conn.execute(f"ALTER TABLE splash_offers ADD COLUMN {name} {kind}")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_splash_offers_status ON splash_offers(status)")
    conn.execute("CREATE TABLE IF NOT EXISTS splash_offer_coins (coin_id BLOB NOT NULL, offer_digest TEXT NOT NULL, "
                 "PRIMARY KEY (coin_id, offer_digest)) WITHOUT ROWID")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_splash_offer_coins_offer ON splash_offer_coins(offer_digest)")
    conn.commit()
    return conn


def save_splash_offer(offer: str, db_path=None, seen_at=None, on_unchecked=None) -> str:
    """Save an offer received from Splash; repeated offers update sightings and last_seen.
    on_unchecked: optional callback called after commit/close when the offer is new or still unchecked."""
    if not isinstance(offer, str) or not offer.strip():
        raise ValueError("offer must be a non-empty string")
    offer = offer.strip()
    offer_digest = hashlib.sha256(offer.encode("utf-8")).hexdigest()
    seen_at = time.time() if seen_at is None else float(seen_at)
    conn = splash_connection(db_path)
    status = None
    try:
        conn.execute(
            "INSERT INTO splash_offers (offer_digest, offer, first_seen, last_seen, sightings) "
            "VALUES (?, ?, ?, ?, 1) "
            "ON CONFLICT(offer_digest) DO UPDATE SET "
            "last_seen=excluded.last_seen, sightings=splash_offers.sightings + 1",
            (offer_digest, offer, seen_at, seen_at),
        )
        conn.commit()
        row = conn.execute("SELECT status FROM splash_offers WHERE offer_digest = ?", (offer_digest,)).fetchone()
        status = row[0] if row is not None else None
    finally:
        conn.close()
    if on_unchecked is not None and status is None:
        on_unchecked()
    return offer_digest


SPLASH_DATE_FILTER = re.compile(r"(?:^|\s)(after|before):(\S+)")


def split_splash_dates(text: str):
    """Take the date words of a saved offers filter out of its text: ``after:YYYY-MM-DD`` and
    ``before:YYYY-MM-DD`` (UTC, on last_seen; before includes its whole day). Returns
    (the text without them, after timestamp or None, before timestamp or None)"""
    after = before = None
    for boundary, date_text in SPLASH_DATE_FILTER.findall(text):
        try:
            date = datetime.strptime(date_text, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError as e:
            raise ValueError("date filters must use YYYY-MM-DD") from e
        if boundary == "after":
            after = date.timestamp()
        else:
            before = (date + timedelta(days=1)).timestamp()
    return SPLASH_DATE_FILTER.sub(" ", text).strip(), after, before


SPLASH_SIDE_FILTER = re.compile(r"(?:^|\s)(gives|asks|pair):(\S+)")


def split_splash_sides(text: str):
    """Take the side words of a saved offers filter out of its text: ``gives:<asset>``,
    ``asks:<asset>`` and ``pair:<asset>/<asset>`` (either way round); an asset is a ticker, xch or
    an asset id. Returns (the text without them, [(word, [assets])])"""
    sides = []
    for word, value in SPLASH_SIDE_FILTER.findall(text):
        assets = value.split('/') if word == 'pair' else [value]
        if word == 'pair' and (len(assets) != 2 or not all(assets)):
            raise ValueError("pair: must be two assets, like pair:SBX/XCH")
        sides.append((word, assets))
    return SPLASH_SIDE_FILTER.sub(" ", text).strip(), sides


def splash_offer_assets(db_path=None) -> dict:
    """The assets the saved offers give or ask, XCH and the CATs (not the NFTs): asset ('xch' or the
    CAT's asset id hex) -> how many offers use it"""
    conn = splash_connection(db_path)
    try:
        rows = conn.execute("""
            SELECT asset, COUNT(*) FROM (
                SELECT DISTINCT o.offer_digest AS digest, json_extract(j.value, '$[0]') AS asset
                FROM splash_offers o,
                     json_each(COALESCE(o.offered, '[]')) j
                WHERE json_extract(j.value, '$[1]') IN ('XCH', 'CAT')
                UNION
                SELECT DISTINCT o.offer_digest, json_extract(j.value, '$[0]')
                FROM splash_offers o,
                     json_each(COALESCE(o.requested, '[]')) j
                WHERE json_extract(j.value, '$[1]') IN ('XCH', 'CAT'))
            GROUP BY asset""").fetchall()
    finally:
        conn.close()
    return dict(rows)


def splash_bundle_fees(sb_conn, bundle_hashes: list) -> dict:
    """bundle hash (hex) -> its fee in mojos, as the spend bundle DB saved it (None: not known)"""
    out = {}
    for i in range(0, len(bundle_hashes), 500):
        part = [bytes.fromhex(h) for h in bundle_hashes[i:i + 500]]
        for bundle_hash, fee in sb_conn.execute(
                f"SELECT spend_bundle_hash, fee FROM spend_bundles WHERE spend_bundle_hash IN ({','.join('?' * len(part))})",
                part):
            out[bytes(bundle_hash).hex()] = fee
    return out


def load_splash_offers(groups=(), after=None, before=None, limit: int = 200, db_path=None,
                       status: str = None, aliases: dict = None, sides: list = None) -> list:
    """The newest saved offers that match a parsed filter (ELEMENTS.parse_filter: groups of
    (negated, text); one group is enough, every word of it must be in the digest, the offer or what
    it gives or asks) and the date bounds of split_splash_dates, newest first; with status, only
    those (SPLASH_STATUSES, or 'unchecked'). aliases: a word (casefolded) -> asset ids ('xch' or
    the id hex): a ticker matches the offers that give or ask one of them, not the offer text.
    sides: the side words of split_splash_sides, every one must match (an asset not in aliases is
    taken as an asset id)"""
    conn = splash_connection(db_path)
    try:
        conditions, params = [], []
        if status == 'unchecked':
            conditions.append("status IS NULL")
        elif status:
            conditions.append("status = ?")
            params.append(status)
        if after is not None:
            conditions.append("last_seen >= ?")
            params.append(after)
        if before is not None:
            conditions.append("last_seen < ?")
            params.append(before)
        ors = []
        for group in groups:
            ands = []
            for negated, text in group:
                assets = (aliases or {}).get(text.casefold())
                if assets:  # a ticker: the asset ids in what it gives or asks
                    both = "(COALESCE(offered, '') || COALESCE(requested, ''))"
                    ands.append(f"{'NOT ' if negated else ''}(" + " OR ".join(f"{both} LIKE ?" for _ in assets) + ")")
                    params += [f'%"{a}"%' for a in assets]
                    continue
                # LIKE ignores the case of ASCII letters (offers and digests are ASCII)
                escaped = re.sub(r"([\\%_])", r"\\\1", text)
                ands.append(f"(offer_digest || ' ' || offer || ' ' || COALESCE(offered, '') || ' ' || "
                            f"COALESCE(requested, '')) {'NOT ' if negated else ''}LIKE ? ESCAPE '\\'")
                params.append(f"%{escaped}%")
            if ands:
                ors.append("(" + " AND ".join(ands) + ")")
        if ors:
            conditions.append("(" + " OR ".join(ors) + ")")

        def side(column: str, asset: str) -> str:
            ids = (aliases or {}).get(asset.casefold()) or [asset.lower().removeprefix('0x')]
            params.extend(f'%"{a}"%' for a in ids)
            return "(" + " OR ".join(f"COALESCE({column}, '') LIKE ?" for _ in ids) + ")"
        for word, assets in sides or ():
            if word == 'uses':  # the asset selector of the screen: given or asked
                conditions.append(f"({side('offered', assets[0])} OR {side('requested', assets[0])})")
            elif word == 'gives':
                conditions.append(side('offered', assets[0]))
            elif word == 'asks':
                conditions.append(side('requested', assets[0]))
            else:
                a, b = assets
                conditions.append(f"(({side('offered', a)} AND {side('requested', b)}) OR "
                                  f"({side('offered', b)} AND {side('requested', a)}))")
        where = f"WHERE {' AND '.join(conditions)} " if conditions else ""
        rows = conn.execute(
            "SELECT offer_digest, offer, first_seen, last_seen, sightings, status, offered, requested, "
            "expires_height, expires_time, closed_height, ended_at, bundle_hash, partial_coin, amount_left "
            f"FROM splash_offers {where}"
            "ORDER BY last_seen DESC LIMIT ?",
            (*params, int(limit)),
        ).fetchall()
        return [
            {"offer_digest": row[0], "offer": row[1], "first_seen": row[2],
             "last_seen": row[3], "sightings": row[4], "status": row[5],
             "offered": json.loads(row[6]) if row[6] else None,
             "requested": json.loads(row[7]) if row[7] else None,
             "expires_height": row[8], "expires_time": row[9], "closed_height": row[10], "ended_at": row[11],
             "bundle_hash": bytes(row[12]).hex() if row[12] else None,
             "partial": row[13] is not None, "amount_left": row[14]}
            for row in rows
        ]
    finally:
        conn.close()


def splash_offer_count(db_path=None) -> int:
    conn = splash_connection(db_path)
    try:
        return conn.execute("SELECT COUNT(*) FROM splash_offers").fetchone()[0]
    finally:
        conn.close()


def read_splash_offer(offer: str) -> dict:
    """What an offer string holds for its state: the coins whose spend ends it (taken or cancelled,
    Offer.get_cancellation_coins), what it offers and requests ([[asset, kind, amount]], asset 'xch'
    or the asset id hex, kind CAT, singleton (an NFT), ...) and its expiry: the smallest absolute
    max_height and max_time of its coins (a relative one, after the coin's creation, is not read), and
    the nonce of its requested payments (one per offer: Offer.notarize_payments), None when it asks nothing.
    A partial offer (PUZ.read_partial_offer): its coin (also in partial_coin), its whole amount and what
    that costs, no nonce (PUZ.is_partial_fill tells its fills)"""
    if PUZ.is_partial_offer(offer):
        partial = PUZ.read_partial_offer(offer)
        given, asked = partial['price']
        cost = -(-partial['amount'] * asked // given)  # rounded up, as the taker pays

        def side(asset, amount):
            return [[asset, 'XCH' if asset == 'xch' else 'CAT', amount]]
        return {'coins': [partial['coin_id']], 'partial_coin': partial['coin_id'], 'nonce': None,
                'offered': side(partial['offered'], partial['amount']), 'requested': side(partial['requested'], cost),
                'expires_height': partial['expires_height'], 'expires_time': partial['expires_time']}
    from chia.wallet.trading.offer import Offer
    parsed = Offer.from_bech32(offer)
    try:
        offered, requested, infos, _ = parsed.summary()
    except Exception as e:  # rare: chia can not follow every spend; the coins and expiry still count
        logging(debug_logger, "DEBUG", f"SPLASH offer summary failed: {e}")
        offered, requested, infos = {}, {}, {}

    def sides(amounts: dict) -> list:
        return [[str(asset), (infos.get(asset) or {}).get('type', 'XCH' if asset == 'xch' else ''), int(amount)]
                for asset, amount in amounts.items()]

    heights, times = [], []
    for valid in parsed.valid_times().values():
        if valid.max_height is not None:
            heights.append(int(valid.max_height))
        if valid.max_time is not None:
            times.append(int(valid.max_time))
    nonces = [bytes(p.nonce) for payments in parsed.get_requested_payments().values() for p in payments]
    return {'coins': [bytes(c.name()) for c in parsed.get_cancellation_coins()],
            'nonce': nonces[0] if nonces else None,
            'offered': sides(offered), 'requested': sides(requested),
            'expires_height': min(heights) if heights else None,
            'expires_time': min(times) if times else None}


def read_new_splash_offers(conn, limit: int = 500) -> int:
    """Read the offers not read yet (read_splash_offer), the oldest first: their coins in
    splash_offer_coins, what they offer and request, their expiry. An offer that can not be read is
    `unreadable`. Returns how many were read"""
    if conn.execute("PRAGMA user_version").fetchone()[0] < SPLASH_READ_VERSION:
        # a partial offer saved before they were read is unreadable: read it now. Here and not in
        # splash_connection: only the service reads, so an older one still running can not undo it
        conn.execute("UPDATE splash_offers SET status = NULL, offered = NULL, requested = NULL, ended_at = NULL "
                     "WHERE status = 'unreadable' AND offer LIKE 'partial1%'")
        conn.execute(f"PRAGMA user_version = {SPLASH_READ_VERSION}")
        conn.commit()
    rows = conn.execute("SELECT offer_digest, offer FROM splash_offers WHERE status IS NULL AND offered IS NULL "
                        "ORDER BY first_seen LIMIT ?", (int(limit),)).fetchall()
    for digest, offer in rows:
        try:
            info = read_splash_offer(offer)
        except Exception as e:
            logging(debug_logger, "DEBUG", f"SPLASH offer {digest[:12]} not read: {e}")
            conn.execute("UPDATE splash_offers SET status = 'unreadable', offered = '[]', requested = '[]', "
                         "ended_at = last_seen WHERE offer_digest = ?", (digest,))
            continue
        conn.executemany("INSERT OR IGNORE INTO splash_offer_coins (coin_id, offer_digest) VALUES (?, ?)",
                         [(coin_id, digest) for coin_id in info['coins']])
        conn.execute("UPDATE splash_offers SET offered = ?, requested = ?, expires_height = ?, expires_time = ?, "
                     "nonce = ?, partial_coin = ? WHERE offer_digest = ?",
                     (json.dumps(info['offered']), json.dumps(info['requested']), info['expires_height'],
                      info['expires_time'], info.get('nonce'), info.get('partial_coin'), digest))
    conn.commit()
    return len(rows)


def read_new_splash_offers_at(db_path, limit: int = 500) -> int:
    """read_new_splash_offers in its own connection: for a worker process (SERVICES.SplashOfferJob).
    chia's offer code holds chia_rs objects that only the thread that made them may use: a thread
    that did not import chia first panics, a process of its own does not"""
    conn = splash_connection(db_path)
    try:
        return read_new_splash_offers(conn, limit)
    finally:
        conn.close()


def node_tip(node_conn) -> tuple:
    """(height, timestamp) of the newest transaction block of the node DB"""
    row = node_conn.execute("SELECT confirmed_index, timestamp FROM coin_record WHERE confirmed_index = "
                            "(SELECT MAX(confirmed_index) FROM coin_record) LIMIT 1").fetchone()
    return (row[0], row[1]) if row else (0, 0)


def node_height_time(node_conn, height: int, cache: dict = None):
    """The timestamp of the first transaction block at or after a height, None past the tip"""
    if cache is not None and height in cache:
        return cache[height]
    row = node_conn.execute("SELECT timestamp FROM coin_record WHERE confirmed_index >= ? "
                            "ORDER BY confirmed_index LIMIT 1", (int(height),)).fetchone()
    value = row[0] if row else None
    if cache is not None and value is not None:
        cache[height] = value
    return value


def splash_close_kind(coins: list, spent: dict, nonce, block_solutions) -> str:
    """Taken or cancelled, for an offer with a spent coin. coins: its coins; spent: coin -> height of
    the spent ones; block_solutions(height): the solutions (bytes) of the spends of that block, None
    when it can not be read.
    - cancelled: a coin still unspent, or coins spent in different blocks (taking it spends them all
      in one bundle);
    - taken: all spent in one block where a spend (the taker's settlement payment) carries the
      nonce of its requested payments;
    - cancelled: all spent in one block, without the nonce (also a coin of it spent by another
      offer of the same maker, taken);
    - closed: not found (no nonce, the block not read)"""
    heights = {spent[c] for c in coins if c in spent}
    if len(heights) > 1 or any(c not in spent for c in coins):
        return 'cancelled'
    if not nonce or not heights:
        return 'closed'
    solutions = block_solutions(heights.pop())
    if solutions is None:
        return 'closed'
    return 'taken' if any(bytes(nonce) in s for s in solutions) else 'cancelled'


def follow_partial_offer(node_conn, coin_id: bytes) -> tuple:
    """The coins of a partial offer on chain: every fill spends its coin and makes it again (the same
    puzzle hash) with the amount left, until all of it is taken or the maker claws it back. Returns
    (its coins, the amount left in the last one in mojos, the height that spent the last one). The amount
    is None when its first coin is not on chain, the height None while the last one is unspent"""
    coins, amount = [bytes(coin_id)], None
    for _ in range(PARTIAL_MAX_FILLS):
        row = node_conn.execute("SELECT puzzle_hash, amount, spent_index FROM coin_record WHERE coin_name = ?",
                                (coins[-1],)).fetchone()
        if row is None:
            return coins, amount, None
        puzzle_hash, amount, spent_index = row[0], int.from_bytes(row[1], 'big'), row[2]
        if not spent_index or spent_index < 0:
            return coins, amount, None
        child = next((bytes(name) for name, left in node_conn.execute(
            "SELECT coin_name, amount FROM coin_record WHERE coin_parent = ? AND puzzle_hash = ?",
            (coins[-1], puzzle_hash)) if any(left)), None)  # (a coin of 0 mojos is no offer)
        if child is None:
            return coins, amount, spent_index
        coins.append(child)
    return coins, amount, None


def partial_close_kind(solution) -> str:
    """How the last coin of a partial offer was spent (its solution, None: not read): taken (a fill took
    all that was left), cancelled (the maker clawed it back) or closed (not found)"""
    fill = PUZ.is_partial_fill(solution) if solution is not None else None
    return 'closed' if fill is None else 'taken' if fill else 'cancelled'


def check_splash_offers(conn, node_conn, block_solutions=None, sb_conn=None, coin_solution=None,
                        only_new: bool = False) -> dict:
    """The state of the read offers not ended yet (status NULL, active or taking), and of the ones that
    ended in the last SPLASH_RECHECK_BLOCKS (a reorg can undo it), at the node's tip:
    - taken, cancelled (splash_close_kind with block_solutions, else closed): one of its coins was
      spent before it expired;
    - expired: the tip reached its expiry height or time, without a spend before;
    - active (or taking, as mark_splash_takings left it): else, also when its coins are not on chain yet.
    A partial offer is followed from fill to fill (follow_partial_offer): it is active, with its
    amount_left, until its last coin is spent (partial_close_kind, with coin_solution(height, coin id): the
    solution of that spend, None when it can not be read).
    With sb_conn (the spend bundle DB), the ended ones get the bundle that ended them (link_splash_bundles).
    only_new: check only the read offers with status IS NULL (and skip re-scanning already-ended offers).
    Returns {status: count} of the offers checked, without the ended ones that did not change"""
    tip_height, tip_time = node_tip(node_conn)
    if only_new:
        rows = conn.execute("SELECT offer_digest, expires_height, expires_time, nonce, status, closed_height, partial_coin "
                            "FROM splash_offers WHERE offered IS NOT NULL AND status IS NULL").fetchall()
        if not rows:
            return {}
    else:
        recheck_from = max(tip_height - SPLASH_RECHECK_BLOCKS, 0)
        rows = conn.execute("SELECT offer_digest, expires_height, expires_time, nonce, status, closed_height, partial_coin "
                            "FROM splash_offers WHERE offered IS NOT NULL AND (status IS NULL "
                            "OR status IN ('active', 'taking') "
                            "OR (status IN ('taken', 'cancelled', 'closed') AND closed_height >= ?) "
                            "OR (status = 'expired' AND ended_at >= ?))",
                            (recheck_from, node_height_time(node_conn, recheck_from) or 0)).fetchall()
        if not rows:
            if sb_conn is not None:
                link_splash_bundles(conn, sb_conn, [], tip_height)
            return {}
    coins = {}
    digests = [r[0] for r in rows]
    for i in range(0, len(digests), 500):
        part = digests[i:i + 500]
        for coin_id, digest in conn.execute(
                f"SELECT coin_id, offer_digest FROM splash_offer_coins WHERE offer_digest IN ({','.join('?' * len(part))})",
                part):
            coins.setdefault(digest, []).append(coin_id)
    every_coin = list({c for cs in coins.values() for c in cs})
    spent = {}
    for i in range(0, len(every_coin), 500):
        part = every_coin[i:i + 500]
        for coin_id, spent_index in node_conn.execute(
                f"SELECT coin_name, spent_index FROM coin_record WHERE coin_name IN ({','.join('?' * len(part))})",
                part):
            if spent_index and spent_index > 0:
                spent[bytes(coin_id)] = spent_index
    times, counts, updates = {}, {}, []
    for digest, expires_height, expires_time, nonce, current, was_closed, partial_coin in rows:
        left = None
        if partial_coin is not None:
            chain, left, end = follow_partial_offer(node_conn, partial_coin)
            heights = [end] if end is not None else []
        else:
            heights = [spent[c] for c in coins.get(digest, []) if c in spent]
        if was_closed is not None and heights and min(heights) == was_closed:
            continue  # ended, still at that block (its solutions are not read again)
        status, closed_height, ended_at = 'taking' if current == 'taking' else 'active', None, None
        if heights:
            closed_height = min(heights)
            closed_time = node_height_time(node_conn, closed_height, times)
            before_height = expires_height is None or closed_height < expires_height
            before_time = expires_time is None or closed_time is None or closed_time < expires_time
            if before_height and before_time:
                if partial_coin is not None:
                    kind = partial_close_kind(coin_solution(closed_height, chain[-1]) if coin_solution else None)
                    left = 0 if kind == 'taken' else left
                else:
                    kind = (splash_close_kind(coins.get(digest, []), spent, nonce, block_solutions)
                            if block_solutions else 'closed')
                status, ended_at = kind, closed_time
        if status in ('active', 'taking') and expires_height is not None and tip_height >= expires_height:
            status, ended_at = 'expired', node_height_time(node_conn, expires_height, times) or tip_time
        if status in ('active', 'taking') and expires_time is not None and tip_time >= expires_time:
            status, ended_at = 'expired', expires_time
        if status not in ('taken', 'cancelled', 'closed'):
            closed_height = None
        if status == current == 'expired':
            continue
        if partial_coin is not None:  # the coins of its fills too: the mempool and its bundle are found by them
            conn.executemany("INSERT OR IGNORE INTO splash_offer_coins (coin_id, offer_digest) VALUES (?, ?)",
                             [(c, digest) for c in chain])
        counts[status] = counts.get(status, 0) + 1
        updates.append((status, closed_height, ended_at, tip_height, digest, left))
    # the bundle of a taking offer was pending: link_splash_bundles gives an ended one its confirmed bundle
    conn.executemany("UPDATE splash_offers SET status = ?1, closed_height = ?2, ended_at = ?3, checked_height = ?4, "
                     "amount_left = ?6, "
                     "bundle_hash = CASE WHEN ?1 = 'taking' THEN bundle_hash END WHERE offer_digest = ?5", updates)
    conn.commit()
    if sb_conn is not None:
        ended = [(u[4], u[1]) for u in updates if u[1] is not None]
        if not only_new or ended:
            link_splash_bundles(conn, sb_conn, ended, tip_height)
    return counts


def _sb_bundles_spending(sb_conn, coin_ids: list, where: str, params: tuple = ()) -> list:
    """(coin id, bundle id, bundle hash) of the saved bundles that spend these coins, with a
    condition on the bundle (b.status, b.block_height)"""
    out = []
    for i in range(0, len(coin_ids), 500):
        part = coin_ids[i:i + 500]
        out += [(bytes(c), b, bytes(h)) for c, b, h in sb_conn.execute(
            "SELECT s.coin_id, b.id, b.spend_bundle_hash FROM coin_spends s JOIN spend_bundles b ON b.id = s.spend_bundle_id "
            f"WHERE s.coin_id IN ({','.join('?' * len(part))}) AND {where}", (*part, *params))]
    return out


def link_splash_bundles(conn, sb_conn, ended: list, tip_height: int) -> int:
    """The bundle that ended an offer, from the spend bundle DB (its mempool recorder): the confirmed
    bundle that spent one of its coins at closed_height. ended: (digest, closed_height) of the
    offers ended now; the ones ended in the last SPLASH_BUNDLE_LINK_BLOCKS without a bundle are tried
    again (the recorder marks a bundle confirmed when it reads the block, maybe after this check).
    About 1 in 10 is never found: a bundle the recorder did not see. Returns how many were linked"""
    items = dict(ended)
    for digest, height in conn.execute(
            "SELECT offer_digest, closed_height FROM splash_offers WHERE closed_height >= ? AND bundle_hash IS NULL",
            (tip_height - SPLASH_BUNDLE_LINK_BLOCKS,)):
        items.setdefault(digest, height)
    linked = 0
    for digest, height in items.items():
        coins = [bytes(r[0]) for r in conn.execute("SELECT coin_id FROM splash_offer_coins WHERE offer_digest = ?",
                                                   (digest,))]
        found = _sb_bundles_spending(sb_conn, coins, "b.status = 'confirmed' AND b.block_height = ?", (height,))
        if found:
            conn.execute("UPDATE splash_offers SET bundle_hash = ? WHERE offer_digest = ?", (found[0][2], digest))
            linked += 1
    conn.commit()
    return linked


def mark_splash_takings(conn, sb_conn) -> dict:
    """The offers being taken now: active offers with a coin spent by a pending bundle of the spend
    bundle DB that carries their nonce (the taker's settlement payment; for a partial offer, that fills
    its coin: PUZ.is_partial_fill) are `taking`, with that bundle; a taking offer whose bundle left the
    mempool without a block (replaced, conflict, expired) is active again. A pending cancel leaves the offer active: the block tells. Returns
    {'taking': n, 'active again': n}"""
    rows = conn.execute("SELECT o.offer_digest, o.status, o.nonce, c.coin_id, o.partial_coin FROM splash_offers o "
                        "JOIN splash_offer_coins c ON c.offer_digest = o.offer_digest "
                        "WHERE o.status IN ('active', 'taking')").fetchall()
    offers, by_coin = {}, {}
    for digest, status, nonce, coin_id, partial_coin in rows:
        offers[digest] = (status, nonce, partial_coin is not None)
        by_coin.setdefault(bytes(coin_id), []).append(digest)
    solutions, taking = {}, {}
    for coin_id, bundle_id, bundle_hash in _sb_bundles_spending(sb_conn, list(by_coin), "b.status = 'pending'"):
        if bundle_id not in solutions:
            solutions[bundle_id] = {bytes(r[0]): bytes(r[1]) for r in sb_conn.execute(
                "SELECT coin_id, solution FROM coin_spends WHERE spend_bundle_id = ? AND solution IS NOT NULL",
                (bundle_id,))}
        for digest in by_coin[coin_id]:
            _, nonce, partial = offers[digest]
            if partial:
                if PUZ.is_partial_fill(solutions[bundle_id].get(coin_id, b'')):
                    taking[digest] = bundle_hash
            elif nonce and any(bytes(nonce) in s for s in solutions[bundle_id].values()):
                taking[digest] = bundle_hash
    again = [d for d, (status, _, _) in offers.items() if status == 'taking' and d not in taking]
    conn.executemany("UPDATE splash_offers SET status = 'taking', bundle_hash = ? WHERE offer_digest = ?",
                     [(h, d) for d, h in taking.items() if offers[d][0] != 'taking'])
    conn.executemany("UPDATE splash_offers SET status = 'active', bundle_hash = NULL WHERE offer_digest = ?",
                     [(d,) for d in again])
    conn.commit()
    return {'taking': len(taking), 'active again': len(again)}


# the times of a keep policy by age (storage screens, the 'after' list): days -> label
KEEP_AFTERS = {7: "1 week", 30: "1 month", 365: "1 year"}


def keep_after_days(setting: str, default: int) -> int:
    """The days of a keep policy by age, from its setting (one of KEEP_AFTERS, else default)"""
    days = CONF.load_setting(setting, default)
    return days if days in KEEP_AFTERS else default


def keep_label(keeps: dict, keep: str, days: int) -> str:
    """A keep policy in words, with its time when it deletes by age"""
    label = keeps.get(keep, keep)
    return f"{label} after {KEEP_AFTERS.get(days, f'{days} days')}" if keep in KEEPS_BY_AGE else label


# the keep policy of the saved offers (setting CONF.SPLASH_OFFERS_KEEP, its time
# CONF.SPLASH_OFFERS_KEEP_AFTER), applied by the daily maintenance
SPLASH_KEEPS = {
    'everything': "keep everything",
    'active': "keep only the active offers",
    'days': "delete the ended offers",
}


def splash_keep_days() -> int:
    return keep_after_days(CONF.SPLASH_OFFERS_KEEP_AFTER, CONF.SPLASH_OFFERS_KEEP_DAYS)


def _splash_keep_where(keep: str, now: float = None, days: int = None):
    """The WHERE of the offers a keep policy deletes, with its parameters; None: it deletes nothing.
    'except_watchlist' deletes every offer with keep = 0; 'all' deletes every offer (including watched)."""
    if keep == 'all':
        return "1 = 1", ()
    if keep == 'except_watchlist':
        return "keep = 0", ()
    if keep == 'active':
        return f"keep = 0 AND status IN ({', '.join(repr(s) for s in SPLASH_ENDED + ('unreadable',))})", ()
    if keep == 'days':
        days = CONF.SPLASH_OFFERS_KEEP_DAYS if days is None else days
        limit = (time.time() if now is None else now) - days * 86400
        return (f"keep = 0 AND ((status IN ({', '.join(repr(s) for s in SPLASH_ENDED)}) AND ended_at < ?) "
                "OR (status = 'unreadable' AND last_seen < ?))",
                (limit, limit))
    return None


def splash_storage_stats(conn, keep: str = None, days: int = None) -> dict:
    """The saved offers by status ('unchecked': not read or not checked yet), watched count, and how
    many the keep policy / clear except watchlist deletes now"""
    by_status = {(s or 'unchecked'): n for s, n in
                 conn.execute("SELECT status, COUNT(*) FROM splash_offers GROUP BY status")}
    watched = conn.execute("SELECT COUNT(*) FROM splash_offers WHERE keep = 1").fetchone()[0]
    where = _splash_keep_where(keep, days=days) if keep else None
    to_delete = conn.execute(f"SELECT COUNT(*) FROM splash_offers WHERE {where[0]}", where[1]).fetchone()[0] \
        if where else 0
    total = sum(by_status.values())
    return {'total': total, 'by_status': by_status, 'watched': watched,
            'except_watchlist': total - watched, 'to_delete': to_delete}


def delete_splash_offers(conn, keep: str, now: float = None, days: int = None) -> int:
    """Delete the offers that a keep policy (SPLASH_KEEPS) does not keep, with their coins, 2,000
    per transaction. Returns how many"""
    where = _splash_keep_where(keep, now, days)
    if where is None:
        return 0
    total = 0
    while True:
        digests = [r[0] for r in conn.execute(f"SELECT offer_digest FROM splash_offers WHERE {where[0]} LIMIT 2000",
                                              where[1])]
        if not digests:
            return total
        marks = ','.join('?' * len(digests))
        conn.execute(f"DELETE FROM splash_offer_coins WHERE offer_digest IN ({marks})", digests)
        conn.execute(f"DELETE FROM splash_offers WHERE offer_digest IN ({marks})", digests)
        conn.commit()
        total += len(digests)


# EXPLORING: services (internal/services.md)
EVENT_TYPES = ('trade', 'tail_run', 'cat_minted', 'reverted', 'reorg')


def events_connection(db_path=None):
    """The events DB (CONF.DB_EVENTS): what the live scanners saw confirmed at the tip, in order
    (id), for the event socket (SERVICES.EventServer) and anyone reading the table"""
    path = Path(db_path or CONF.DB_EVENTS)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=CONF.SQL_TIMEOUT)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                 "type TEXT NOT NULL, height INTEGER, created_at REAL NOT NULL, data TEXT NOT NULL)")
    conn.commit()
    return conn


def add_events(events: list, db_path=None) -> int:
    """Save events: (type, height, data dict) each, in order. Returns the last id"""
    if not events:
        return None
    for kind, _, _ in events:
        if kind not in EVENT_TYPES:
            raise ValueError(f"not an event type: {kind}")
    now = time.time()
    conn = events_connection(db_path)
    try:
        with conn:
            conn.executemany("INSERT INTO events (type, height, created_at, data) VALUES (?, ?, ?, ?)",
                             [(k, h, now, json.dumps(d, sort_keys=True)) for k, h, d in events])
            return conn.execute("SELECT MAX(id) FROM events").fetchone()[0]
    finally:
        conn.close()


def events_after(after_id: int, limit: int = 500, db_path=None, conn=None) -> list:
    """The events with an id after after_id, oldest first: dicts (id, type, height, time, data).
    after_id None: none (the caller starts from last_event_id)"""
    own = conn is None
    conn = conn or events_connection(db_path)
    try:
        rows = conn.execute("SELECT id, type, height, created_at, data FROM events WHERE id > ? ORDER BY id LIMIT ?",
                            (after_id or 0, int(limit))).fetchall()
        return [dict(id=i, type=k, height=h, time=t, data=json.loads(d)) for i, k, h, t, d in rows]
    finally:
        if own:
            conn.close()


def last_event_id(db_path=None, conn=None) -> int:
    own = conn is None
    conn = conn or events_connection(db_path)
    try:
        # the last id given (AUTOINCREMENT keeps it in sqlite_sequence), also when a trim emptied the table
        row = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'events'").fetchone()
        return row[0] if row else 0
    finally:
        if own:
            conn.close()


def trim_events(keep_days: float = None, db_path=None) -> int:
    """Delete the events older than keep_days (CONF.EVENTS_KEEP_DAYS). Returns how many"""
    keep_days = CONF.EVENTS_KEEP_DAYS if keep_days is None else keep_days
    conn = events_connection(db_path)
    try:
        with conn:
            return conn.execute("DELETE FROM events WHERE created_at < ?",
                                (time.time() - keep_days * 86400,)).rowcount
    finally:
        conn.close()


def row_events(kind: str, old_rows, new_rows, data_of) -> list:
    """The events of a range read again: a row that is new is a `kind` event, a row that is gone
    (a reorg took its block away) a reverted one. data_of(row) -> (height, data dict)"""
    old, new = set(old_rows), set(new_rows)
    out = []
    for row in sorted(old - new, key=lambda r: (r[0], repr(r))):  # rows start with their height
        height, data = data_of(row)
        out.append(('reverted', height, dict(data, of=kind)))
    for row in sorted(new - old, key=lambda r: (r[0], repr(r))):
        height, data = data_of(row)
        out.append((kind, height, data))
    return out


def create_cache_blockchain_db(conn):
    """Create a partial local enriched db of the blockchain"""

    # add db version
    # add info about last update?
    #### spent coin, do not need update
    #### unspent coin, add column last time checked?

    CACHED_DB_VERSION = 0

    try:
        cursor = conn.cursor()
        # DB verison

        cursor.execute(
            "CREATE TABLE IF NOT EXISTS cached_DB_version ("
            "key TEXT PRIMARY KEY, "
            "value INT "
            ");"
        )
        logging(debug_logger, "DEBUG", "WDB cached error A")

        # INIT the version if it is empty
        cursor.execute(
            f"INSERT OR IGNORE INTO cached_DB_version (key, value) "
            f"VALUES ('version', {CACHED_DB_VERSION});"
        )
        logging(debug_logger, "DEBUG", "WDB cached error B")

        # address summary
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS cached_address_info ("
            "puzzle_hash BLOB PRIMARY KEY, "
            "last_height INT, "
            "balance INT, "
            "total_coin_count INT, "
            "unspent_coin_count INT, "
            "total_hinted_count INT, "
            "unspent_hinted_count INT, "
            "last_opened REAL);"
        )
        ensure_cache_last_opened(conn)

        # coin_records
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS cached_coin_record ("
            "coin_name BLOB PRIMARY KEY, "
            "confirmed_index BIGINT, "
            "spent_index BIGINT, "
            "coinbase INT, "
            "puzzle_hash BLOB, "
            "coin_parent BLOB, "
            "amount BIGINT, "
            "timestamp BIGINT, "
            "record_type INT, "  # 0-full, 1-partial (for children) # lets see, i could not be needed
            "parent_puzzle_hash BLOB, "  # at the moment we will keep it. We will see if to store the full coin data later
            "child_count INT, "
            "coin_type INT, "
            "coin_type_metadata BLOB, "  # like tail
            "full_memo BLOB, "
            "hint BLOB, "
            # coin sent from the same puzzle hash, computed by sqlite, used in the indexes for the remove_self filter
            "is_self INT GENERATED ALWAYS AS (COALESCE(parent_puzzle_hash = puzzle_hash, 0)) VIRTUAL);"
        )

        # add is_self to caches created before it existed
        columns = [row[1] for row in cursor.execute("PRAGMA table_xinfo(cached_coin_record);")]
        if 'is_self' not in columns:
            cursor.execute(
                "ALTER TABLE cached_coin_record ADD COLUMN "
                "is_self INT GENERATED ALWAYS AS (COALESCE(parent_puzzle_hash = puzzle_hash, 0)) VIRTUAL;"
            )

        cursor.execute(
            "CREATE TABLE IF NOT EXISTS cached_memo_progress ("
            "puzzle_hash BLOB PRIMARY KEY, "
            "last_confirmed_index BIGINT "
            ");"
        )

        # where the cache updater arrived, for all the followed addresses (one row)
        # the header hash is used to detect reorgs
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS cached_sync_state ("
            "id INTEGER PRIMARY KEY CHECK (id = 0), "
            "height BIGINT, "
            "header_hash BLOB);"
        )

        # the blocks the cache updater processed last (CacheUpdater.HISTORY), to find where a reorg forked
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS cached_sync_history ("
            "height BIGINT PRIMARY KEY, "
            "header_hash BLOB);"
        )

        # addresses another process asked the cache queue for (CacheUpdater.request), taken by the owner
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS cached_build_requests ("
            "puzzle_hash BLOB PRIMARY KEY, "
            "follow INT);"
        )

        # one-time corrections of caches built by older code (CacheUpdater.fix_once)
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS cached_fixes ("
            "name TEXT PRIMARY KEY, "
            "done_at REAL);"
        )

        # addresses kept up to date by the cache updater, added once their first build is done
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS cached_followed ("
            "puzzle_hash BLOB PRIMARY KEY);"
        )

        # the puzzle hashes the coins of an address are hinted to (hints: 32 bytes each, joined), as
        # read up to height: only for an address where reading them all takes long
        # (SCREENS.load_hint_addresses), then only its new coins are read
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS cached_hint_addresses ("
            "puzzle_hash BLOB PRIMARY KEY, height INT, hints BLOB);"
        )

        # a puzzle hash that coins hinted to an address use (a CAT, an NFT...), read once from the
        # node (one RPC call): the facts of the chain, its type and label are computed when shown
        # (classify_hinted_reveal), so they follow the catalog. puzzle_reveal: the puzzle of a
        # spent coin of the puzzle hash (it never changes: the hash commits to it), or with
        # reveal_of_parent 1 the puzzle of a coin's parent (provisional: read again once a coin
        # is spent; a CAT bought in an offer has an offer CAT as parent). metadata: the CAT tail
        # or the NFT launcher id; verified: 1 when the hint was checked (a CAT hash rebuilt from
        # the tail and the hint). puzzle_type and layered_name: what older rotos read, as
        # classified when saved
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS cached_hinted_puzzle_type ("
            "puzzle_hash BLOB PRIMARY KEY, "
            "puzzle_type TEXT, "
            "metadata BLOB, "
            "layered_name TEXT, "
            "verified INT, "
            "puzzle_reveal BLOB, "
            "reveal_of_parent INT);"
        )
        columns = [row[1] for row in cursor.execute("PRAGMA table_info(cached_hinted_puzzle_type);")]
        for column in ('puzzle_reveal BLOB', 'reveal_of_parent INT'):  # added 2026-12-04 (T5)
            if column.split()[0] not in columns:
                cursor.execute(f"ALTER TABLE cached_hinted_puzzle_type ADD COLUMN {column};")

        logging(debug_logger, "DEBUG", "WDB cached error C")
        # indexes
        # used by the address loaders (inbound and outbound): sort by confirmed_index and apply
        # the filters reading only the index (the first time, on a big existing cache, building them takes a while)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_cache_inbound ON cached_coin_record("
                       "puzzle_hash, confirmed_index, spent_index, is_self);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_cache_outbound ON cached_coin_record("
                       "parent_puzzle_hash, confirmed_index, record_type, spent_index, is_self);")
        # the old one column indexes: the two above start with the same column and serve the same
        # lookups (~865 MB on a 5.6 GB cache). Dropped on the DBs made before; the file keeps its
        # size until a VACUUM, the freed pages are reused by new rows
        cursor.execute("DROP INDEX IF EXISTS idx_puzzle_hash;")
        cursor.execute("DROP INDEX IF EXISTS idx_parent_puzzle_hash;")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_confirmed_index ON cached_coin_record(confirmed_index);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_spent_index ON cached_coin_record(spent_index);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_coin_type_metadata ON cached_coin_record(coin_type_metadata);")
        #cursor.execute("CREATE INDEX IF NOT EXISTS idx_cache_fetch ON cached_coin_record (puzzle_hash, confirmed_index, spent_index")  # new to check
        ## coin type
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_coin_type ON cached_coin_record(coin_type);")
        ## parent coin id
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_parent ON cached_coin_record(coin_parent);")

        conn.commit()
        cursor.close()

    except sqlite3.Error as e:
        CONF.logging(CONF.debug_logger, "DEBUG", f'WDB create_cache_blockchain_db: Error creating the cached DB: {e}')
        logging(debug_logger, "DEBUG", f"WDB error while creating the cached DB: {e}")
        logging(debug_logger, "DEBUG", "WDB cached error _________________________________________")
        logging(debug_logger, "DEBUG", "WDB cached error _________________________________________")
        logging(debug_logger, "DEBUG", "WDB cached error _________________________________________")


def create_wallet_db(conn):
    """Creates the wallet database file if it doesn't already exist.
    coin_store.py in chia/full_node"""

    try:
        cursor = conn.cursor()

        # public key TABLE pk_state
        # subTable: wallet_state
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS pk_state ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "fingerprint int NOT NULL,"
            "label TEXT NOT NULL,"
            "public_key BLOB UNIQUE NOT NULL);")

        # wallet state TABLE wallet_state
        ## subTable addresses (if they are observable or not)
        ## subTable coins
        ## subTable transactions
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS wallet_state ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "pk_state_id INTEGER NOT NULL,"
            "tail INTEGER NOT NULL,"
            "block_height BLOB NOT NULL,"
            "confirmed_wallet_balance BLOB NOT NULL,"
            "spendable_balance BLOB NOT NULL,"
            "unspent_coin_count INT NOT NULL,"
            "FOREIGN KEY (pk_state_id) REFERENCES pk_state (id) ON DELETE CASCADE,"
            "UNIQUE (pk_state_id, tail))"
        )

        # asset name TABLE asset_name
        ## subTable asset_price
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS asset_name ("
            "tail BLOB PRIMARY KEY NOT NULL UNIQUE, "
            "name TEXT NOT NULL,"
            "ticker TEXT,"
            "description TEXT,"
            "preview_url TEXT,"
            "tags TEXT,"
            "twitter TEXT,"
            "discord TEXT,"
            "website TEXT)"
        )
        # add chia asset
        insert_asset(conn, XCH_FAKETAIL, 'chia', 'XCH')

        # asset price data TABLE asset_price
        # subTable historic asset price
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS asset_price ("
            "timestamp BIGINT PRIMARY KEY NOT NULL,"
            "tail NOT NULL,"
            "price REAL NOT NULL,"
            "currency TEXT NOT NULL,"
            "FOREIGN KEY (tail) REFERENCES asset_name (tail) ON DELETE CASCADE,"
            "UNIQUE (tail, timestamp, currency))"
        )

        # historic asset price TABLE historic_asset_price
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS historic_asset_price ("
            "asset_price_id INT NOT NULL,"
            "price REALE NOT NULL,"
            "timestamp BIGINT UNIQUE NOT NULL)"
        )

        # addresses TABLE
        ## native in the sense that are really on that address and not a ref like CAT or NFT
        ## could be enough the derivation path?
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS addresses ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "pk_state_id INTEGER NOT NULL,"
            "address TEXT NOT NULL,"
            "hd_path_root TEXT NOT NULL,"
            "hd_path_index INT NOT NULL,"
            "hardened BOOL NOT NULL,"
            "active_coins INT NOT NULL,"
            "active_coins_native INT NOT NULL,"
            "times_used INT NOT NULL,"
            "times_used_native INT NOT NULL,"
            "block_height BLOB NOT NULL)"
        )

        # TODO
        # for CAT create a new table that store only the used adx for each asset with all the statistics

        # table with the timestamp of the last update of particular tables
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS table_timestamps ("
            "table_name TEXT PRIMARY KEY UNIQUE NOT NULL,"
            "timestamp BIGINT NOT NULL)"
        )

        conn.commit()
    except sqlite3.Error as e:
        CONF.logging(CONF.debug_logger, "DEBUG", f'WDB create_wallet_db: Error creating the wallet database: {e}')
        logging(debug_logger, "DEBUG", f"WDB error while creating the database: {e}")
        logging(debug_logger, "DEBUG", "WDB error _________________________________________")
        logging(debug_logger, "DEBUG", "WDB error _________________________________________")
        logging(debug_logger, "DEBUG", "WDB error _________________________________________")


def insert_cache_address_info(conn, puzzle_hash, last_height, balance, total_coin_count,
                              unspent_coin_count, total_hinted_count=None, unspent_hinted_count=None):
    cursor = conn.cursor()
def ensure_cache_last_opened(conn):
    """Ensure cached_address_info has last_opened; existing rows default to now so nothing is wiped."""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(cached_address_info);")}
    if 'last_opened' not in cols:
        conn.execute("ALTER TABLE cached_address_info ADD COLUMN last_opened REAL;")
        conn.execute("UPDATE cached_address_info SET last_opened = ? WHERE last_opened IS NULL;", (time.time(),))
        conn.commit()


def touch_cache_address_opened(db_path, puzzle_hash, now: float = None):
    """Record when an address was last opened in the viewer."""
    now = time.time() if now is None else now
    try:
        conn = get_connection(db_path)
        try:
            ensure_cache_last_opened(conn)
            conn.execute("UPDATE cached_address_info SET last_opened = ? WHERE puzzle_hash = ?;",
                         (now, bytes(puzzle_hash)))
            conn.commit()
        finally:
            conn.close()
    except sqlite3.Error:
        pass


CACHE_KEEPS = {
    'everything': "keep everything",
    'watchlist': "keep only watchlist",
    'unused': "delete unused addresses",
}


def cache_keep() -> str:
    keep = CONF.load_setting(CONF.CACHE_KEEP, 'everything')
    return keep if keep in CACHE_KEEPS else 'everything'


def cache_keep_days() -> int:
    return keep_after_days(CONF.CACHE_KEEP_AFTER, CONF.CACHE_KEEP_DAYS)


def watchlist_address_hashes(path=None) -> set:
    """Puzzle hashes (bytes) of valid addresses in the address watchlist CSV."""
    p = Path(path or CONF.USER_ADDX_WATCHLIST)
    if not p.exists():
        return set()
    from chia.util.bech32m import decode_puzzle_hash
    out = set()
    for line in load_csv_no_comments(p):
        if not line or not line[0]:
            continue
        addr = line[0].strip()
        try:
            if addr.startswith(CONF.ADD_PREFIX):
                out.add(bytes(decode_puzzle_hash(addr)))
            else:
                out.add(bytes(UTILS.ensure_bytes32(addr)))
        except Exception:
            continue
    return out


def cache_addresses_to_delete(conn, keep: str, days: int = None, watchlist: set = None,
                              now: float = None) -> list:
    """Puzzle hashes in cached_address_info that match a keep policy (watchlist addresses are kept)."""
    if keep == 'everything':
        return []
    ensure_cache_last_opened(conn)
    wl = watchlist_address_hashes() if watchlist is None else {bytes(h) for h in watchlist}
    rows = conn.execute("SELECT puzzle_hash, last_opened FROM cached_address_info;").fetchall()
    if keep in ('watchlist', 'except_watchlist'):
        return [bytes(ph) for ph, _ in rows if bytes(ph) not in wl]
    if keep == 'unused':
        days = CONF.CACHE_KEEP_DAYS if days is None else days
        limit = (time.time() if now is None else now) - days * 86400
        return [bytes(ph) for ph, last_opened in rows
                if bytes(ph) not in wl and (last_opened or 0) < limit]
    return []


def delete_cache_addresses(conn, puzzle_hashes: list, vacuum: bool = False) -> int:
    """Delete multiple cached addresses (without compacting between each). Returns count deleted."""
    deleted = 0
    for ph in puzzle_hashes:
        delete_cache_address(conn, ph, vacuum=False)
        deleted += 1
    if vacuum and deleted:
        shrink_cache_db(conn)
    return deleted


def insert_cache_address_info(conn, puzzle_hash, last_height, balance, total_coin_count,
                              unspent_coin_count, total_hinted_count, unspent_hinted_count,
                              last_opened=None):
    cursor = conn.cursor()
    ensure_cache_last_opened(conn)
    opened = time.time() if last_opened is None else last_opened
    cursor.execute(
        "INSERT INTO cached_address_info ("
        "puzzle_hash, last_height, balance, total_coin_count, "
        "unspent_coin_count, total_hinted_count, unspent_hinted_count, last_opened) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(puzzle_hash) DO UPDATE SET "
        "last_height = excluded.last_height, "
        "balance = excluded.balance, "
        "total_coin_count = excluded.total_coin_count, "
        "unspent_coin_count = excluded.unspent_coin_count, "
        "total_hinted_count = excluded.total_hinted_count, "
        "unspent_hinted_count = excluded.unspent_hinted_count, "
        "last_opened = COALESCE(cached_address_info.last_opened, excluded.last_opened);",
        (puzzle_hash, last_height, balance, total_coin_count, unspent_coin_count,
         total_hinted_count, unspent_hinted_count, opened)
    )
    conn.commit()


def retrive_cache_address_info(conn, puzzle_hash):
    cursor = conn.cursor()
    cursor.execute(
        "SELECT "
        "last_height, balance, total_coin_count, "
        "unspent_coin_count, total_hinted_count, unspent_hinted_count "
        "FROM cached_address_info "
        "WHERE puzzle_hash = ?;",
        (puzzle_hash,)
    )
    item = cursor.fetchone()
    return item


def retrive_cache_db_stats(conn, db_path: Path):
    """Size of the cache DB and the addresses stored in it.
       The size of an address is an estimate: its share of the rows times the DB size.
       The rows of an address are its coins and the coins it created (children and phantom)."""
    page_size = conn.execute("PRAGMA page_size;").fetchone()[0]
    page_count = conn.execute("PRAGMA page_count;").fetchone()[0]
    db_size = page_size * page_count
    wal_path = Path(f"{db_path}-wal")
    wal_size = wal_path.stat().st_size if wal_path.exists() else 0
    file_size = Path(db_path).stat().st_size + wal_size

    total_rows = conn.execute("SELECT COUNT(*) FROM cached_coin_record;").fetchone()[0]

    ensure_cache_last_opened(conn)
    addresses = []
    for puzzle_hash, last_height, balance, last_opened in conn.execute(
            "SELECT puzzle_hash, last_height, balance, last_opened FROM cached_address_info;").fetchall():
        coins = conn.execute(
            "SELECT COUNT(*) FROM cached_coin_record INDEXED BY idx_cache_inbound WHERE puzzle_hash = ?;",
            (puzzle_hash,)).fetchone()[0]
        created = conn.execute(
            "SELECT COUNT(*) FROM cached_coin_record INDEXED BY idx_cache_outbound WHERE parent_puzzle_hash = ?;",
            (puzzle_hash,)).fetchone()[0]
        # coins sent to itself are counted in both
        self_coins = conn.execute(
            "SELECT COUNT(*) FROM cached_coin_record INDEXED BY idx_cache_inbound WHERE puzzle_hash = ? AND is_self = 1;",
            (puzzle_hash,)).fetchone()[0]
        rows = coins + created - self_coins
        size = db_size * rows // total_rows if total_rows else 0
        addresses.append({'puzzle_hash': bytes(puzzle_hash), 'last_height': last_height, 'balance': balance,
                          'last_opened': last_opened, 'coins': coins, 'created': created, 'rows': rows, 'size': size})

    addresses.sort(key=lambda a: a['size'], reverse=True)
    return {'file_size': file_size, 'wal_size': wal_size, 'db_size': db_size,
            'total_rows': total_rows, 'addresses': addresses}


CACHE_DATA_TABLES = ("cached_coin_record", "cached_address_info", "cached_memo_progress",
                     "cached_sync_state", "cached_followed", "cached_hinted_puzzle_type", "cached_hint_addresses")


def load_hint_hashes(conn, puzzle_hash):
    """(the puzzle hashes the coins of an address are hinted to, the height they were read at), None
    when they are not saved"""
    row = conn.execute("SELECT hints, height FROM cached_hint_addresses WHERE puzzle_hash = ?", (puzzle_hash,)).fetchone()
    return ([bytes(row[0][i:i + 32]) for i in range(0, len(row[0]), 32)], row[1]) if row else None


def save_hint_hashes(conn, puzzle_hash, hashes: list, height: int):
    with conn:
        conn.execute("INSERT OR REPLACE INTO cached_hint_addresses VALUES (?, ?, ?)", (puzzle_hash, height, b''.join(hashes)))


def followed_height(cache_conn, puzzle_hash):
    """The height an address is up to date at in the cache, None when it is not followed"""
    row = cache_conn.execute("SELECT s.height FROM cached_sync_state s, cached_followed f WHERE f.puzzle_hash = ?",
                             (puzzle_hash,)).fetchone()
    return row[0] if row else None


def new_coin_hints(db_conn, cache_conn, puzzle_hash, above: int) -> list:
    """The hints of the coins of a followed address confirmed above a height: the coins from the cache,
    by its index, their hints from the node DB"""
    coins = [row[0] for row in cache_conn.execute(
        "SELECT coin_name FROM cached_coin_record INDEXED BY idx_cache_inbound WHERE puzzle_hash = ? "
        "AND confirmed_index > ?", (puzzle_hash, above))]
    hints = set()
    for i in range(0, len(coins), 500):
        part = coins[i:i + 500]
        hints.update(bytes(row[0]) for row in db_conn.execute(
            f"SELECT DISTINCT hint FROM hints WHERE coin_id IN ({','.join('?' * len(part))}) AND hint != ?",
            (*part, puzzle_hash)))
    return list(hints)


def load_hinted_puzzle_types(conn) -> dict:
    """puzzle_hash -> HintedPuzzle of the hinted puzzle hashes already read from the node
       (classify_hinted_group); a row saved before the reveal was kept (2026-12-04) is left out:
       it is read again"""
    rows = conn.execute("SELECT puzzle_hash, puzzle_reveal, reveal_of_parent, metadata, verified "
                        "FROM cached_hinted_puzzle_type WHERE puzzle_reveal IS NOT NULL").fetchall()
    return {bytes(r[0]): HintedPuzzle(bytes(r[1]), bool(r[2]), bytes(r[3]) if r[3] is not None else None, bool(r[4]))
            for r in rows}


def save_hinted_puzzle_type(conn, puzzle_hash, hinted: 'HintedPuzzle'):
    c = classify_hinted_reveal(hinted)  # for the older rotos, which read these two
    conn.execute("INSERT OR REPLACE INTO cached_hinted_puzzle_type (puzzle_hash, puzzle_type, metadata, "
                 "layered_name, verified, puzzle_reveal, reveal_of_parent) VALUES (?,?,?,?,?,?,?)",
                 (bytes(puzzle_hash), c['puzzle_type'], hinted.metadata, c['label'], int(hinted.verified),
                  hinted.reveal, int(hinted.of_parent)))
    conn.commit()


@dataclass(frozen=True)
class HintedPuzzle:
    """What the chain tells of a hinted puzzle hash (classify_hinted_group): its reveal, or its
    parent's (of_parent: provisional), the CAT tail or NFT launcher id, the hint checked"""
    reveal: bytes
    of_parent: bool
    metadata: bytes
    verified: bool


def classify_hinted_reveal(hinted: HintedPuzzle) -> dict:
    """{puzzle_type, label} of a hinted puzzle hash, with the catalog and rules of now: from its
    own reveal the label of the puzzle (SCAN.catalog_classification); from its parent's only
    the type, which they share (a CAT comes from a CAT), with the label of the type"""
    import src.SCANtiller as SCAN  # SCANtiller imports this module
    program = PyProgram.from_bytes(hinted.reveal)
    fingerprint, _ = SCAN.classify_puzzle(program)
    c = SCAN.catalog_classification(fingerprint, hinted.reveal)
    puzzle_type = c['puzzle_type'][0] or None
    if hinted.of_parent:
        return dict(puzzle_type=puzzle_type, label=PUZ.value_label('puzzle_type', puzzle_type) if puzzle_type else None)
    return dict(puzzle_type=puzzle_type, label=c['label'])


def classify_hinted_group(hint, group: dict) -> HintedPuzzle:
    """What the chain tells of a puzzle hash of coins hinted to an address (a group of
       FetchMaker.get_hinted_groups), with one RPC call: the puzzle of a spent coin of the group,
       else the puzzle of the parent of one of its coins (a CAT comes from a CAT, an NFT from its
       previous state: of_parent). metadata: the CAT tail or the NFT launcher id; verified: True
       when the CAT hash rebuilt from the tail and the hint is the puzzle hash (CAT1, CAT2: the
       hint is the inner puzzle hash; not a revocable CAT, whose inner puzzle is the revocation
       layer)"""
    from chia.wallet.util.curry_and_treehash import (curry_and_treehash, calculate_hash_of_quoted_mod_hash,
                                                     shatree_atom)
    of_parent = group['spent_coin'] is None
    coin_id, height = group['coin'] if of_parent else group['spent_coin']
    out = RPC.call_rpc_node('get_puzzle_and_solution', coin_id=coin_id.hex(), height=height)
    program = PyProgram.fromhex(out['puzzle_reveal'])
    names, hashes = PUZ.puzzle_layers(program)
    c = PUZ.classify_fingerprint('|'.join(hashes), program)
    puzzle_type, asset = c['puzzle_type'][0] or None, c['asset'][0]

    metadata, verified = None, False
    try:
        _, args = program.uncurry()
        if asset in PUZ.TOKEN_ASSETS:
            metadata = args.at('rf').as_atom()  # (MOD_HASH TAIL_HASH INNER_PUZZLE)
            mod_hash = next((bytes.fromhex(h) for h, a in PUZ.CAT_ASSETS.items() if a == asset), None)
            if mod_hash is not None:
                rebuilt = curry_and_treehash(calculate_hash_of_quoted_mod_hash(bytes32(mod_hash)),
                                             shatree_atom(mod_hash), shatree_atom(metadata), bytes32(bytes(hint)))
                verified = bytes(rebuilt) == bytes(group['puzzle_hash'])
        elif puzzle_type == 'NFT':
            metadata = args.first().at('rf').as_atom()  # SINGLETON_STRUCT (MOD_HASH LAUNCHER_ID . LAUNCHER_PH)
    except Exception:
        UTILS.logging_traceback("HINTED CLASSIFY metadata")
    return HintedPuzzle(bytes(program), of_parent, metadata, verified)


def clear_cache_db(conn):
    """Delete every address and coin of the cache DB (the tables stay), then VACUUM so the
       file shrinks. Use CacheUpdater.clear(), it stops the updater while the cache is emptied"""
    for table in CACHE_DATA_TABLES:
        conn.execute(f"DELETE FROM {table};")
    conn.commit()
    shrink_cache_db(conn)


def shrink_cache_db(conn):
    """VACUUM after a big delete, so the file shrinks. The delete is already committed: if the
       VACUUM fails (e.g. the DB is busy) the free pages stay in the file and are reused later"""
    try:
        conn.execute("VACUUM;")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
    except sqlite3.OperationalError as e:
        logging(debug_logger, "DEBUG", f"cache VACUUM skipped: {e}")


def delete_cache_address(conn, puzzle_hash, vacuum=True):
    """Delete one address from the cache DB: its coins and the coins it created, except the
       rows another cached address still uses (a coin sent between two cached addresses).
       Use CacheUpdater.remove(), it stops the updater while the rows are deleted"""
    puzzle_hash = bytes(puzzle_hash)
    others = "SELECT puzzle_hash FROM cached_address_info WHERE puzzle_hash != ?"
    conn.execute(
        "DELETE FROM cached_coin_record INDEXED BY idx_cache_inbound WHERE puzzle_hash = ? "
        f"AND (parent_puzzle_hash IS NULL OR parent_puzzle_hash NOT IN ({others}));",
        (puzzle_hash, puzzle_hash))
    conn.execute(
        "DELETE FROM cached_coin_record INDEXED BY idx_cache_outbound WHERE parent_puzzle_hash = ? "
        f"AND (puzzle_hash IS NULL OR puzzle_hash NOT IN ({others}));",
        (puzzle_hash, puzzle_hash))
    for table in ("cached_address_info", "cached_memo_progress", "cached_followed", "cached_hint_addresses"):
        conn.execute(f"DELETE FROM {table} WHERE puzzle_hash = ?;", (puzzle_hash,))
    # no address followed anymore: the next followed one starts the sync from its own build
    if conn.execute("SELECT COUNT(*) FROM cached_followed;").fetchone()[0] == 0:
        conn.execute("DELETE FROM cached_sync_state;")
    conn.commit()
    if vacuum:
        shrink_cache_db(conn)


def insert_table_timestamp(conn, table_name):
    cursor = conn.cursor()
    cursor.execute(
        "INSERT OR REPLACE INTO table_timestamps ("
        "table_name, timestamp) VALUES (?, ?);",
        (table_name, datetime.now().timestamp()))

    conn.commit()


def retrive_table_timestamp(conn, table_name):
    cursor = conn.cursor()
    cursor.execute(
        "SELECT timestamp FROM table_timestamps WHERE table_name = ?;",
        (table_name,)
    )
    item = cursor.fetchone()
    timestamp = 0
    if item:
        timestamp = item[0]

    return timestamp


def get_row_count(conn, table_name, filters={}):
    """ Really slow if filters (not indexed) are used """

    where_clauses = []
    values = []

    for filter, val in filters.items():
        where_clauses.append(f"{filter} = ?")
        values.append(val)

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if filters else ""
    query = f"SELECT COUNT(*) FROM {table_name} {where_sql}"

    cursor = conn.cursor()
    cursor.execute(query, values)
    count = cursor.fetchone()[0]
    return count


def retrive_all_pks(conn):
    conn.row_factory = sqlite3.Row  # enable dictionary access
    cursor = conn.cursor()
    pk_states = []

    try:
        cursor.execute("SELECT * FROM pk_state")
        pk_states = [dict(row) for row in cursor.fetchall()]
    except Exception as e:
        logging(debug_logger, "DEBUG", f"WDB error while retriving the PK in the database: {e}")
        CONF.logging(CONF.debug_logger, "DEBUG", f'WDB retrive_all_pks: {e}')

    conn.row_factory = None  # restore the default value 
    return pk_states


def retrive_pk(conn, finger):
    cursor = conn.cursor()
    pk_state = None
    try:
        cursor.execute(
            "SELECT id, fingerprint, label, public_key "
            "FROM  pk_state "
            "WHERE fingerprint = ?;", (finger,))
        pk_state = cursor.fetchone()
    except Exception as e:
        logging(debug_logger, "DEBUG", f"WDB error while retriving the PK in the database: {e}")
        CONF.logging(CONF.debug_logger, "DEBUG", f'WDB retrive_pk: {e}')

    if not pk_state:
        return None
    return pk_state


def delete_pk(name, label, private_property, subelements):
    pass


def insert_pk(conn, fingerprint, label, public_key):
    cursor = conn.cursor()
    # insert into the main table
    store_id = None
    try:
        cursor.execute(
            "INSERT OR IGNORE INTO pk_state ("
            "fingerprint, label, public_key) VALUES (?, ?, ?);",
            (fingerprint, label, public_key))

        # Get the ID of the inserted object if inserted
        if cursor.rowcount == 0:
            cursor.execute(
                "SELECT id FROM pk_state WHERE public_key = ?",
                (public_key,))
            store_id = cursor.fetchone()[0]
        else:
            store_id = cursor.lastrowid

        conn.commit()
    except Exception as e:
        logging(debug_logger, "DEBUG", f"WDB error while inserting the PK in the database: {e}")
    return store_id


# update is still missing
def insert_wallet(conn, pk_state_id, tail, wallet_state):
    """Save the wallet data with the balance in mojo"""
    cursor = conn.cursor()
    # Insert into the main table
    mojo = CAT_MOJO
    if tail == XCH_FAKETAIL:
        mojo = XCH_MOJO
    store_id = None
    cursor.execute(
        "INSERT OR IGNORE INTO wallet_state ("
        "pk_state_id, tail, block_height, confirmed_wallet_balance, "
        "spendable_balance, unspent_coin_count) VALUES (?, ?, ?, ?, ?, ?);",
        (pk_state_id,
         tail,
         wallet_state.block_height,
         int(wallet_state.confirmed_wallet_balance * mojo),
         int(wallet_state.spendable_balance * mojo),
         wallet_state.unspent_coin_count))

    # find the store_id if the execute was IGNORE
    if cursor.rowcount == 0:
        cursor.execute(
            "SELECT id FROM wallet_state WHERE pk_state_id = ? AND tail = ?",
            (pk_state_id, tail)
        )
        store_id = cursor.fetchone()[0]
    else:
        store_id = cursor.lastrowid

    conn.commit()
    return store_id


def retrive_wallets_by_pk_state_id(conn, pk_state_id):
    conn.row_factory = sqlite3.Row  # enable dictionary access
    cursor = conn.cursor()
    wallet = []

    try:
        cursor.execute("SELECT * FROM wallet_state WHERE pk_state_id = ?", (pk_state_id,))
        wallet = [dict(row) for row in cursor.fetchall()]
    except Exception as e:
        logging(debug_logger, "DEBUG", f"WDB error while retriving the PK in the database: {e}")
        CONF.logging(CONF.debug_logger, "DEBUG", f'WDB retrive_wallets_by_pk_state_id: {e}')

    conn.row_factory = None  # restore the default value
    return wallet


def insert_asset(conn, tail, name=None, ticker=None, description=None,
                 preview_url=None, twitter=None, discord=None, website=None):
    """The tail is text or bytes? I htink it is better to use the same as the chia
    codebase"""
    cursor = conn.cursor()
    # Insert into the main table
    cursor.execute(
        "INSERT OR IGNORE INTO asset_name ("
        "tail, name, ticker, description, preview_url, twitter, discord, website) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?);",
        (tail, name, ticker, description, preview_url, twitter, discord, website))

    conn.commit()
    return tail


def retrive_asset(conn, tail):
    conn.row_factory = sqlite3.Row  # enable dictionary access
    cursor = conn.cursor()
    asset = None

    try:
        cursor.execute("SELECT * FROM asset_name WHERE tail = ?", (tail,))
        asset = dict(cursor.fetchone())
    except Exception as e:
        logging(debug_logger, "DEBUG", f"WDB error while retriving the PK in the database: {e}")
        CONF.logging(CONF.debug_logger, "DEBUG", f'WDB retrive_asset: {e}')

    conn.row_factory = None  # restore the default value
    return asset


def retrive_asset_names(db_path) -> dict:
    """All the CAT names: asset id hex (no 0x) -> 'name (TICKER)'. Empty if the table
    is not there yet (it is filled by SERVICES.fetch_cat_assets)"""
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=CONF.SQL_TIMEOUT)
        try:
            rows = conn.execute("SELECT tail, name, ticker FROM asset_name").fetchall()
        finally:
            conn.close()
    except sqlite3.Error as e:
        logging(debug_logger, "DEBUG", f"WDB no asset names: {e}")
        return {}
    names = {}
    for tail, name, ticker in rows:
        if isinstance(tail, bytes):
            tail = tail.hex()
        tail = str(tail).lower().removeprefix('0x')
        names[tail] = f"{name} ({ticker})" if ticker else (name or '')
    return names


def get_asset_id(conn, tail):
    """Needed?"""
    # cursor = conn.cursor()
    # # Insert into the main table
    # store_id = None
    # cursor.execute(
    #     "SELECT id FROM asset_name WHERE tail = ?",
    #     (str(tail),)
    # )
    # logging(debug_logger, "DEBUG", f"WDB tail: {tail}")
    # try:
    #     store_id = cursor.fetchone()[0]
    # except Exception as e:
    #     logging(debug_logger, "ERROR", f"WDB exception ception {e}")
    #     cursor.execute("SELECT * FROM asset_name")
    #     store = cursor.fetchall()
    #     logging(debug_logger, "ERROR", f"WDB following store {store}")
    #     for i in store:
    #         logging(debug_logger, "ERROR", f"WDB {i[1]} and tail: {tail}")
    # logging(debug_logger, "DEBUG", f"WDB store_id: {store_id}")
    # conn.commit()
    return tail


def insert_price(conn, tail, timestamp, price, currency):
    cursor = conn.cursor()
    # Insert into the main table
    store_id = None
    try:
        cursor.execute(
            "INSERT OR IGNORE INTO asset_price ("
            "timestamp, tail, price, currency) "
            "VALUES (?, ?, ?, ?);",
            (timestamp, tail, price, currency))
        store_id = cursor.lastrowid
    except Exception as e:
        logging(debug_logger, "ERROR", f"WDB error inserting pricrs: {e}")
        CONF.logging(CONF.debug_logger, "DEBUG", f'WDB insert_price: {e}')
    conn.commit()
    return store_id


def retrive_price_tail_currency(conn, tail, currency):
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM asset_price WHERE tail = ? AND currency = ?;",
        (tail, currency)
    )
    prices = cursor.fetchall()
    if not prices:
        prices = None

    return prices


# retrive address should be only one function, with defaul parameter...
def retrive_address(conn, fingerprint, derivation_index):
    pk_state_id = retrive_pk(conn, fingerprint)[0]
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM addresses WHERE pk_state_id = ? AND hd_path_index = ?;",
        (pk_state_id, derivation_index)
    )
    addresses = cursor.fetchall()
    if not addresses:
        addresses = None

    return addresses


def retrive_address_range(conn, pk_state_id, derivation_index, n_elements):
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM addresses WHERE pk_state_id = ? "
        "ORDER BY hd_path_index LIMIT ? OFFSET ? ;",
        (pk_state_id, n_elements, derivation_index)
    )
    addresses = cursor.fetchall()
    if not addresses:
        addresses = None

    return addresses


def insert_address(conn, pk_state_id, hd_path, address, hardened):
    """Insert or update the address datas"""

    cursor = conn.cursor()
    store_id = None

    # split the hd_path at the last /
    i = 0
    last_slash = 4
    hd_path_root = ""
    hd_path_index = hd_path
    while i < last_slash:
        idx = hd_path_index.find("/")
        hd_path_root += hd_path_index[:idx + 1]
        hd_path_index = hd_path_index[idx + 1:]
        i += 1

    hd_path_index = int(hd_path_index)
    active_coins = 0
    active_coins_native = 0
    times_used = 0
    times_used_native = 0
    block_height = 0

    try:
        cursor.execute(
            "INSERT OR IGNORE INTO addresses ("
            "pk_state_id, address, hd_path_root, hd_path_index, hardened, active_coins, active_coins_native,"
            "times_used, times_used_native, block_height) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);",
            (pk_state_id, address, hd_path_root, hd_path_index, hardened, active_coins,
             active_coins_native, times_used, times_used_native, block_height))
        store_id = cursor.lastrowid
    except Exception as e:
        logging(debug_logger, "ERROR", f"WDB error inserting new address: {e}")
        CONF.logging(CONF.debug_logger, "DEBUG", f'WDB insert_address: {e}')
    conn.commit()
    return store_id


######################## spend bundles db ##########################
# EXPLORING: spend bundles (internal/spend-bundles.md)
# Every bundle the mempool scanner sees. A block keeps the
# spends but not their bundles: only the mempool says which spends went together.
# Two kinds of rows:
# - full: pending, never confirmed (replaced, expired, conflict) or confirmed but not deeper than
#   SB_TRIM_DEPTH. The spends keep the puzzle (as a tree of puzzle mods and args) and the solution,
#   and the created coins are in created_coins;
# - trimmed: confirmed and deep, checked against the block. The coin ids in order, the
#   signature, the fingerprints and the solutions (sb_keeps_solution: all but a plain XCH
#   spend with quoted conditions): the solution says what a spend does (its solution action), and
#   reading it back from the node is slow. The node has the puzzles and the created coins.
#   trimmed = SB_TRIMMED; SB_TRIMMED_ALL: trimmed before 2026-12-04, without solutions, until
#   SCAN.backfill_trimmed_solutions reads them back from the node.
# keep = 1 (a watched bundle) is never trimmed.

SB_DB_VERSION = 3  # 3: what each bundle is (bundle_patterns, bundle_solution_actions); the columns are added if missing
SB_TRIM_DEPTH = 32  # blocks: a reorg deeper than this is not expected
SB_STATUSES = ('pending', 'confirmed', 'conflict', 'replaced', 'expired')
SB_TRIMMED_ALL = 1  # trimmed without the solutions (before 2026-12-04)
SB_TRIMMED = 2  # trimmed, the solutions kept by sb_keeps_solution
# the layered puzzle fingerprint of plain XCH held by a key: the standard puzzle alone
SB_PLAIN_XCH_FINGERPRINT = bytes(PUZ.STANDARD_MOD.get_tree_hash()).hex()
# a solution of the standard puzzle that signs quoted conditions: (() (q . conditions) solution),
# serialized: a pair, nil, a pair, a pair whose first is the atom 1 (q)
SB_QUOTED_CONDITIONS_PREFIX = b'\xff\x80\xff\xff\x01'


def sb_keeps_solution(fingerprint, solution) -> bool:
    """A trimmed spend keeps its solution, except a plain XCH spend whose delegated puzzle is
    quoted conditions: nearly all the spends and the bytes, and nothing in it but conditions.
    A plain XCH spend that runs a program (or reveals its hidden puzzle) keeps it."""
    if solution is None:
        return False
    return not (fingerprint == SB_PLAIN_XCH_FINGERPRINT and bytes(solution).startswith(SB_QUOTED_CONDITIONS_PREFIX))


def create_spend_bundle_db(conn):
    """Create (or migrate) the spend bundle DB. Version 1 kept the whole bundle in
    raw_spend_bundle and the puzzles whole: its bundles are read and saved again."""
    old = []
    try:
        # the scanner writes the whole mempool in one transaction: readers (the screens) must not wait for it
        conn.execute("PRAGMA journal_mode=WAL;")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        columns = [c[1] for c in conn.execute("PRAGMA table_info(spend_bundles);")]
        if version < SB_DB_VERSION and 'raw_spend_bundle' in columns:
            old = _read_v1_bundles(conn)
            for table in ('spend_bundle_groups', 'coin_spends', 'puzzles', 'spend_bundles'):
                conn.execute(f"DROP TABLE IF EXISTS {table};")
            conn.execute("DROP INDEX IF EXISTS idx_coin_spend_bundle_id;")
            conn.execute("DROP INDEX IF EXISTS idx_coin_id;")

        conn.execute(
            "CREATE TABLE IF NOT EXISTS spend_bundles("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "spend_bundle_hash BLOB NOT NULL UNIQUE, "
            "first_seen REAL NOT NULL, "  # entered the mempool (or saved, for a bundle from elsewhere)
            "last_seen REAL, "  # left the mempool; NULL while it is there
            "status TEXT NOT NULL, "  # SB_STATUSES
            "block_height INT, "  # confirmed: where; conflict: where the other solution won
            "fee INT, "
            "cost INT, "
            "aggregated_signature BLOB NOT NULL, "  # lost on chain: a block has one for all its bundles
            "replaced_by INT REFERENCES spend_bundles(id), "  # the fee bump that took its place
            "trimmed INT NOT NULL DEFAULT 0, "
            "keep INT NOT NULL DEFAULT 0);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sb_status ON spend_bundles(status, trimmed, block_height);")

        # the reusable part of the puzzles: what is left after uncurrying (puzzle = puzzle mod + args)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS puzzle_mods("
            "id INTEGER PRIMARY KEY, "
            "mod_hash BLOB NOT NULL UNIQUE, "
            "mod BLOB NOT NULL);")

        conn.execute(
            "CREATE TABLE IF NOT EXISTS coin_spends("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "spend_bundle_id INT NOT NULL REFERENCES spend_bundles(id), "
            "spend_index INT NOT NULL, "  # the place of the spend in the bundle, from 0: the order changes the bundle hash
            "coin_id BLOB NOT NULL, "
            "parent_id BLOB NOT NULL, "
            "puzzle_hash BLOB NOT NULL, "
            "amount BLOB NOT NULL, "  # 8 bytes big endian, as in the node DB (a uint64)
            "puzzle_tree BLOB, "  # PuzzleModCodec; NULL when trimmed or puzzle_full is set
            "puzzle_full BLOB, "  # the whole puzzle, when the tree does not rebuild it
            "solution BLOB, "  # NULL when trimmed and not kept (sb_keeps_solution)
            "fingerprint TEXT, "  # layered puzzle fingerprint
            # a coin can be spent by more bundles (a fee bump, a double spend)
            "UNIQUE (spend_bundle_id, spend_index));")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_cs_bundle ON coin_spends(spend_bundle_id);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_cs_coin_id ON coin_spends(coin_id);")
        # the search by address: also a coin not on chain yet (spent by a pending bundle)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_cs_puzzle_hash ON coin_spends(puzzle_hash);")

        # the coins a full row creates (a trimmed row finds them in the node DB, by parent)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS created_coins("
            "spend_bundle_id INT NOT NULL REFERENCES spend_bundles(id), "
            "coin_id BLOB NOT NULL, "
            "puzzle_hash BLOB NOT NULL, "
            "amount BLOB NOT NULL, "
            "UNIQUE (spend_bundle_id, coin_id));")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_cc_coin_id ON created_coins(coin_id);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_cc_puzzle_hash ON created_coins(puzzle_hash);")

        conn.execute(
            "CREATE TABLE IF NOT EXISTS spend_bundle_group_names ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "name TEXT NOT NULL UNIQUE);")
        # spend bundle groups (eg: watch later); a bundle can be in more groups
        conn.execute(
            "CREATE TABLE IF NOT EXISTS spend_bundle_groups ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "group_id INT NOT NULL REFERENCES spend_bundle_group_names(id), "
            "spend_bundle_id INT NOT NULL REFERENCES spend_bundles(id), "
            "UNIQUE (group_id, spend_bundle_id));")

        # what each bundle is, computed once (SCAN.classify_saved_bundles), so the spend bundles view
        # reads groups and pages instead of every spend: its pattern (the set of its fingerprints, the
        # labels come when it is read: they can be renamed), its spends and its solution actions (ids)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS bundle_patterns("
            "id INTEGER PRIMARY KEY, "
            "fingerprints TEXT NOT NULL UNIQUE);")  # SCAN.pattern_key: json [[fingerprint, repeated]]
        conn.execute(
            "CREATE TABLE IF NOT EXISTS bundle_solution_actions("
            "spend_bundle_id INT NOT NULL REFERENCES spend_bundles(id), "
            "solution_action TEXT NOT NULL, "  # a solution action id of catalog/overrides/spend_path_overrides.json
            "times INT NOT NULL DEFAULT 1, "  # how many times the bundle runs it, over all its spends
            "UNIQUE (solution_action, spend_bundle_id));")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_bsa_bundle ON bundle_solution_actions(spend_bundle_id);")
        conn.execute("CREATE TABLE IF NOT EXISTS sb_meta(key TEXT PRIMARY KEY, value TEXT);")
        columns = [c[1] for c in conn.execute("PRAGMA table_info(spend_bundles);")]
        for column, definition in (('pattern_id', 'INT REFERENCES bundle_patterns(id)'),
                                   ('spends', 'INT'),  # how many spends
                                   ('solution_actions', 'TEXT'),  # the solution action ids, space separated
                                   ('classified', 'INT NOT NULL DEFAULT 0')):  # 1: the 3 above are up to date
            if column not in columns:
                conn.execute(f"ALTER TABLE spend_bundles ADD COLUMN {column} {definition};")
        # what each spend does (SCAN.spend_action_times), as text (sb_actions_text); NULL: no solution action
        if 'solution_actions' not in [c[1] for c in conn.execute("PRAGMA table_info(coin_spends);")]:
            conn.execute("ALTER TABLE coin_spends ADD COLUMN solution_actions TEXT;")
        if 'times' not in [c[1] for c in conn.execute("PRAGMA table_info(bundle_solution_actions);")]:
            conn.execute("ALTER TABLE bundle_solution_actions ADD COLUMN times INT NOT NULL DEFAULT 1;")
        # the name the user gives a bundle when it goes in a group (watch later)
        if 'name' not in [c[1] for c in conn.execute("PRAGMA table_info(spend_bundle_groups);")]:
            conn.execute("ALTER TABLE spend_bundle_groups ADD COLUMN name TEXT;")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sb_first_seen ON spend_bundles(first_seen);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sb_pattern ON spend_bundles(pattern_id, first_seen);")
        # the status filter of the bundle list: the newest of a status in order, without sorting them all
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sb_status_seen ON spend_bundles(status, first_seen);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sb_pattern_fee ON spend_bundles(pattern_id, fee);")  # the medians
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sb_classified ON spend_bundles(classified);")
        # only the watched bundles (a few): watch later and its count read them, not every bundle
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sb_watched ON spend_bundles(first_seen) WHERE keep = 1;")
        conn.execute(f"PRAGMA user_version = {SB_DB_VERSION}")
        conn.commit()
        create_pattern_stats(conn)

        codec = PuzzleModCodec(conn)
        for b in old:
            bundle_id = save_spend_bundle(conn, codec, b['bundle'], first_seen=b['timestamp'],
                                          status=b['status'], block_height=b['block_height'])
            for group in b['groups']:
                add_spend_bundle_to_group(conn, bundle_id, group)
        if old:
            conn.commit()
            logging(debug_logger, "DEBUG", f"WDB spend bundle DB: {len(old)} bundles moved to version {SB_DB_VERSION}")
    except sqlite3.Error as e:
        conn.rollback()
        logging(debug_logger, "DEBUG", f"WDB error while creating the spend bundle database: {e}")
        UTILS.logging_traceback("WDB spend bundle DB")


# The statistics of the spend bundles view, kept in the DB so opening the view reads one row per
# pattern and per solution action, whatever the number of bundles (EXPLORING: spend bundles).
# - pattern_stats: the counts of each pattern, kept by triggers on every write to spend_bundles
#   (whoever writes: the recorder, the scan, the trim). A bundle adds to the row of its pattern_id:
#   1 bundle, 1 never confirmed when its status is one (SB_NEVER_CONFIRMED), 1 with a fee when it
#   has one, and its first_seen to the first/last seen. A delete (or a change) takes it off again;
#   the first/last seen can not be taken off: when the bundle was the oldest or the newest, the
#   row is marked dirty and the next read looks them up again (one pattern, on its index). Also
#   the label of the pattern (SCAN.pattern_label) and the stamp of the catalog it was made with
#   (SCAN.pattern_labels_stamp): made again when the catalog files change.
# - solution_action_stats: the same per solution action, and how many times it ran, kept by triggers on bundle_solution_actions
#   (a bundle gets or loses a solution action) and on spend_bundles (its status, fee, first seen
#   change; it is deleted).
# - the medians, of a pattern group (pattern_group_medians: the patterns with one label are one
#   row of the view) and of a solution action, are not sums: they are computed again, on the index,
#   only when the bundles with a fee changed by more than MEDIAN_STALE since (1%: the median of
#   a big group hardly moves; a group under 100 bundles: at every change).
PATTERN_STATS_VERSION = '4'  # a change of the tables or the triggers: they are built again
MEDIAN_STALE = 0.01
_STATS_TRIGGERS = ('pattern_stats_insert', 'pattern_stats_delete', 'pattern_stats_update', 'pattern_stats_pattern_delete',
                   'sa_stats_insert', 'sa_stats_delete', 'sa_stats_bundle_delete', 'sa_stats_bundle_update')


def _never_sql() -> str:
    return ', '.join(f"'{s}'" for s in SB_NEVER_CONFIRMED)


def _stats_sql() -> list:
    never = _never_sql()

    def add(row):
        # the SELECT of an upsert needs a WHERE (SQLite): it also skips a bundle without a pattern
        return (f"INSERT INTO pattern_stats (pattern_id, bundles, never_confirmed, with_fee, first_seen, last_seen) "
                f"SELECT {row}.pattern_id, 1, {row}.status IN ({never}), {row}.fee IS NOT NULL, {row}.first_seen, "
                f"{row}.first_seen WHERE {row}.pattern_id IS NOT NULL "
                f"ON CONFLICT (pattern_id) DO UPDATE SET bundles = bundles + 1, "
                f"never_confirmed = never_confirmed + excluded.never_confirmed, with_fee = with_fee + excluded.with_fee, "
                f"first_seen = min(coalesce(first_seen, excluded.first_seen), excluded.first_seen), "
                f"last_seen = max(coalesce(last_seen, excluded.last_seen), excluded.last_seen);")

    def remove(moved):
        # moved: whether the bundle leaves its place in time (deleted, another pattern or first_seen)
        return (f"UPDATE pattern_stats SET bundles = bundles - 1, "
                f"never_confirmed = never_confirmed - (OLD.status IN ({never})), "
                f"with_fee = with_fee - (OLD.fee IS NOT NULL), "
                f"dirty = dirty OR (({moved}) AND (OLD.first_seen <= first_seen OR OLD.first_seen >= last_seen)) "
                f"WHERE pattern_id = OLD.pattern_id;")

    # a solution action of a bundle: its bundle is b (a row of spend_bundles), the action a.solution_action
    sa_add = (f"INSERT INTO solution_action_stats (solution_action, bundles, times, never_confirmed, with_fee, first_seen, "
              f"last_seen) SELECT NEW.solution_action, 1, NEW.times, b.status IN ({never}), b.fee IS NOT NULL, b.first_seen, "
              f"b.first_seen FROM spend_bundles b WHERE b.id = NEW.spend_bundle_id "
              f"ON CONFLICT (solution_action) DO UPDATE SET bundles = bundles + 1, "
              f"times = times + excluded.times, never_confirmed = never_confirmed + excluded.never_confirmed, with_fee = with_fee + excluded.with_fee, "
              f"first_seen = min(coalesce(first_seen, excluded.first_seen), excluded.first_seen), "
              f"last_seen = max(coalesce(last_seen, excluded.last_seen), excluded.last_seen);")

    def sa_remove(b, where):
        # b: the values of the bundle (OLD); where: the rows to change
        return (f"UPDATE solution_action_stats SET bundles = bundles - 1, "
                f"times = times - (SELECT a.times FROM bundle_solution_actions a WHERE a.spend_bundle_id = {b}.id "
                f"AND a.solution_action = solution_action_stats.solution_action), "
                f"never_confirmed = never_confirmed - ({b}.status IN ({never})), "
                f"with_fee = with_fee - ({b}.fee IS NOT NULL), "
                f"dirty = dirty OR {b}.first_seen <= first_seen OR {b}.first_seen >= last_seen "
                f"WHERE {where};")

    return [
        "CREATE TABLE pattern_stats("
        "pattern_id INTEGER PRIMARY KEY, "
        "bundles INT NOT NULL, "
        "never_confirmed INT NOT NULL, "
        "with_fee INT NOT NULL, "  # how many have a fee: the median is the one at with_fee // 2
        "first_seen REAL, "
        "last_seen REAL, "  # the newest first_seen
        "dirty INT NOT NULL DEFAULT 0, "  # 1: first_seen and last_seen to look up again
        "label TEXT, "  # SCAN.pattern_label; NULL: to make
        "label_stamp TEXT);",  # SCAN.pattern_labels_stamp of the catalog it was made with
        "CREATE TABLE pattern_group_medians("
        "label TEXT PRIMARY KEY, "
        "median_fee INT, "
        "with_fee INT NOT NULL);",  # the bundles with a fee when it was computed
        "CREATE TABLE solution_action_stats("
        "solution_action TEXT PRIMARY KEY, "
        "bundles INT NOT NULL, "
        "times INT NOT NULL, "  # how many times they run it (a spend can run it more than once)
        "never_confirmed INT NOT NULL, "
        "with_fee INT NOT NULL, "
        "first_seen REAL, "
        "last_seen REAL, "
        "dirty INT NOT NULL DEFAULT 0, "
        "median_fee INT, "
        "median_with_fee INT);",  # the bundles with a fee when the median was computed; NULL: never
        f"CREATE TRIGGER pattern_stats_insert AFTER INSERT ON spend_bundles BEGIN {add('NEW')} END;",
        f"CREATE TRIGGER pattern_stats_delete AFTER DELETE ON spend_bundles BEGIN {remove('1')} END;",
        f"CREATE TRIGGER pattern_stats_update AFTER UPDATE OF pattern_id, status, fee, first_seen ON spend_bundles "
        f"BEGIN {remove('OLD.pattern_id IS NOT NEW.pattern_id OR OLD.first_seen IS NOT NEW.first_seen')} "
        f"{add('NEW')} END;",
        "CREATE TRIGGER pattern_stats_pattern_delete AFTER DELETE ON bundle_patterns BEGIN "
        "DELETE FROM pattern_stats WHERE pattern_id = OLD.id; END;",
        # INSERT OR IGNORE of a row already there fires nothing: each (action, bundle) counts once
        f"CREATE TRIGGER sa_stats_insert AFTER INSERT ON bundle_solution_actions BEGIN {sa_add} END;",
        # its bundle still there (the delete of the bundles takes the actions first); else the
        # delete of the bundle already took it off (sa_stats_bundle_delete)
        f"CREATE TRIGGER sa_stats_delete AFTER DELETE ON bundle_solution_actions "
        f"WHEN EXISTS (SELECT 1 FROM spend_bundles WHERE id = OLD.spend_bundle_id) BEGIN "
        f"UPDATE solution_action_stats SET bundles = bundles - 1, times = times - OLD.times, "
        f"never_confirmed = never_confirmed - (SELECT b.status IN ({never}) FROM spend_bundles b WHERE b.id = OLD.spend_bundle_id), "
        f"with_fee = with_fee - (SELECT b.fee IS NOT NULL FROM spend_bundles b WHERE b.id = OLD.spend_bundle_id), "
        f"dirty = dirty OR (SELECT b.first_seen <= first_seen OR b.first_seen >= last_seen FROM spend_bundles b "
        f"WHERE b.id = OLD.spend_bundle_id) WHERE solution_action = OLD.solution_action; END;",
        f"CREATE TRIGGER sa_stats_bundle_delete AFTER DELETE ON spend_bundles BEGIN "
        + sa_remove("OLD", "solution_action IN (SELECT solution_action FROM bundle_solution_actions "
                           "WHERE spend_bundle_id = OLD.id)") + " END;",
        f"CREATE TRIGGER sa_stats_bundle_update AFTER UPDATE OF status, fee, first_seen ON spend_bundles BEGIN "
        f"UPDATE solution_action_stats SET "
        f"never_confirmed = never_confirmed - (OLD.status IN ({never})) + (NEW.status IN ({never})), "
        f"with_fee = with_fee - (OLD.fee IS NOT NULL) + (NEW.fee IS NOT NULL), "
        f"dirty = dirty OR (OLD.first_seen IS NOT NEW.first_seen "
        f"AND (OLD.first_seen <= first_seen OR OLD.first_seen >= last_seen)), "
        f"first_seen = min(first_seen, NEW.first_seen), last_seen = max(last_seen, NEW.first_seen) "
        f"WHERE solution_action IN (SELECT solution_action FROM bundle_solution_actions WHERE spend_bundle_id = NEW.id); "
        f"END;",
    ]


def create_pattern_stats(conn):
    """Build the kept statistics (pattern_stats, pattern_group_medians, solution_action_stats) and
    their triggers when they are missing or of another version: in one write transaction, so no
    bundle is written between the count and the triggers. Once: a full count (0.4 s for 190,000
    bundles)"""
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE;")
    try:
        if sb_meta(conn, 'pattern_stats') == PATTERN_STATS_VERSION:
            conn.rollback()
            return
        for trigger in _STATS_TRIGGERS:
            conn.execute(f"DROP TRIGGER IF EXISTS {trigger};")
        for table in ('pattern_stats', 'pattern_group_medians', 'solution_action_stats'):
            conn.execute(f"DROP TABLE IF EXISTS {table};")
        for statement in _stats_sql():
            conn.execute(statement)
        never = _never_sql()
        conn.execute(f"INSERT INTO pattern_stats (pattern_id, bundles, never_confirmed, with_fee, first_seen, last_seen) "
                     f"SELECT pattern_id, COUNT(*), SUM(status IN ({never})), COUNT(fee), MIN(first_seen), "
                     f"MAX(first_seen) FROM spend_bundles WHERE pattern_id IS NOT NULL GROUP BY pattern_id;")
        conn.execute(f"INSERT INTO solution_action_stats (solution_action, bundles, times, never_confirmed, with_fee, "
                     f"first_seen, last_seen) SELECT a.solution_action, COUNT(*), SUM(a.times), SUM(b.status IN ({never})), "
                     f"COUNT(b.fee), MIN(b.first_seen), MAX(b.first_seen) FROM bundle_solution_actions a "
                     f"JOIN spend_bundles b ON b.id = a.spend_bundle_id GROUP BY a.solution_action;")
        conn.execute("INSERT OR REPLACE INTO sb_meta (key, value) VALUES ('pattern_stats', ?);", (PATTERN_STATS_VERSION,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _fix_dirty(conn, table: str, key: str, bundles_of: str):
    """The first and last seen of the dirty rows looked up again; bundles_of: the SQL of the
    first_seen of the bundles of a row, with ?1 for its key"""
    dirty = [r[0] for r in conn.execute(f"SELECT {key} FROM {table} WHERE dirty AND bundles > 0;")]
    for value in dirty:
        conn.execute(f"UPDATE {table} SET dirty = 0, first_seen = (SELECT MIN(first_seen) FROM ({bundles_of})), "
                     f"last_seen = (SELECT MAX(first_seen) FROM ({bundles_of})) WHERE {key} = ?1;", (value,))
    if dirty:
        conn.commit()


def _median_stale(with_fee: int, at: int) -> bool:
    """Whether a median computed with at bundles with a fee is to compute again (MEDIAN_STALE)"""
    return at is None or abs(with_fee - at) > with_fee * MEDIAN_STALE


def pattern_stats_rows(conn) -> list:
    """The rows of pattern_stats with bundles: (pattern_id, bundles, never_confirmed, first_seen,
    last_seen, with_fee, label, label_stamp); a dirty row gets its first and last seen again first"""
    _fix_dirty(conn, 'pattern_stats', 'pattern_id', "SELECT first_seen FROM spend_bundles WHERE pattern_id = ?1")
    return conn.execute("SELECT pattern_id, bundles, never_confirmed, first_seen, last_seen, with_fee, label, "
                        "label_stamp FROM pattern_stats WHERE bundles > 0;").fetchall()


def set_pattern_labels(conn, labels: list):
    """labels: (pattern_id, label, stamp)"""
    conn.executemany("UPDATE pattern_stats SET label = ?2, label_stamp = ?3 WHERE pattern_id = ?1;", labels)
    conn.commit()


def pattern_group_medians(conn, groups: dict) -> dict:
    """The median fee of each pattern group, label -> (its pattern ids, its bundles with a fee):
    the stored one, computed again when stale (_median_stale) from the index on (pattern_id, fee)"""
    stored = {label: (median, at) for label, median, at in
              conn.execute("SELECT label, median_fee, with_fee FROM pattern_group_medians;")}
    out, changed = {}, []
    for label, (ids, with_fee) in groups.items():
        median, at = stored.get(label, (None, None))
        if _median_stale(with_fee, at):
            median = None if not with_fee else conn.execute(
                f"SELECT fee FROM spend_bundles WHERE pattern_id IN ({','.join('?' * len(ids))}) "
                f"AND fee IS NOT NULL ORDER BY fee LIMIT 1 OFFSET ?;", list(ids) + [with_fee // 2]).fetchone()[0]
            changed.append((label, median, with_fee))
        out[label] = median
    if changed:
        conn.executemany("INSERT OR REPLACE INTO pattern_group_medians (label, median_fee, with_fee) VALUES (?, ?, ?);",
                         changed)
        conn.commit()
    return out


def solution_action_stats(conn) -> dict:
    """solution action id -> bundles, times, never_confirmed, median_fee, first_seen, last_seen, from
    solution_action_stats (the stale medians computed again)"""
    _fix_dirty(conn, 'solution_action_stats', 'solution_action',
               "SELECT b.first_seen FROM bundle_solution_actions a JOIN spend_bundles b ON b.id = a.spend_bundle_id "
               "WHERE a.solution_action = ?1")
    out, changed = {}, []
    for action, n, times, never_confirmed, first, last, with_fee, median, at in conn.execute(
            "SELECT solution_action, bundles, times, never_confirmed, first_seen, last_seen, with_fee, median_fee, "
            "median_with_fee FROM solution_action_stats WHERE bundles > 0;").fetchall():
        if _median_stale(with_fee, at):
            median = None if not with_fee else conn.execute(
                "SELECT b.fee FROM bundle_solution_actions a JOIN spend_bundles b ON b.id = a.spend_bundle_id "
                "WHERE a.solution_action = ? AND b.fee IS NOT NULL ORDER BY b.fee LIMIT 1 OFFSET ?;",
                (action, with_fee // 2)).fetchone()[0]
            changed.append((median, with_fee, action))
        out[action] = {'bundles': n, 'times': times, 'never_confirmed': never_confirmed, 'median_fee': median,
                       'first_seen': first, 'last_seen': last}
    if changed:
        conn.executemany("UPDATE solution_action_stats SET median_fee = ?, median_with_fee = ? WHERE solution_action = ?;",
                         changed)
        conn.commit()
    return out


def _read_v1_bundles(conn) -> list:
    rows = conn.execute("SELECT id, timestamp, block_height, status, raw_spend_bundle FROM spend_bundles;").fetchall()
    names = dict(conn.execute("SELECT id, name FROM spend_bundle_group_names;").fetchall()) \
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'spend_bundle_group_names'").fetchone() else {}
    groups = {}
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'spend_bundle_groups'").fetchone():
        for group_id, bundle_id in conn.execute("SELECT group_id, spend_bundle_id FROM spend_bundle_groups;"):
            groups.setdefault(bundle_id, []).append(names.get(group_id))
    out = []
    for bundle_id, timestamp, block_height, status, raw in rows:
        out.append({'bundle': SpendBundle.from_bytes(raw), 'timestamp': timestamp, 'status': status,
                    'block_height': block_height, 'groups': [g for g in groups.get(bundle_id, []) if g]})
    return out


class PuzzleModCodec:
    """A puzzle as a tree of puzzle mods and args, the puzzle mods stored once in puzzle_mods.
    A node is (puzzle mod id . args), an arg is (0 . the arg) or (1 . node) when it is itself a
    curried puzzle; the tree is saved as CLVM. Uncurrying needs no catalog: any puzzle splits.
    One codec per connection (the ids are cached)."""

    CACHE_SIZE = 20_000

    def __init__(self, conn):
        self.conn = conn
        self.ids = {}  # puzzle mod hash -> id
        self.mods = {}  # id -> puzzle mod (Program)
        self.trees = {}  # puzzle hash -> tree bytes or None (not rebuilt: store the whole puzzle)

    def mod_id(self, mod: PyProgram) -> int:
        mod_hash = bytes(mod.get_tree_hash())
        mod_id = self.ids.get(mod_hash)
        if mod_id is None:
            self.conn.execute("INSERT OR IGNORE INTO puzzle_mods (mod_hash, mod) VALUES (?, ?);",
                              (mod_hash, bytes(mod)))
            mod_id = self.conn.execute("SELECT id FROM puzzle_mods WHERE mod_hash = ?;", (mod_hash,)).fetchone()[0]
            self.ids[mod_hash] = mod_id
            self.mods[mod_id] = mod
        return mod_id

    def mod(self, mod_id: int) -> PyProgram:
        mod = self.mods.get(mod_id)
        if mod is None:
            row = self.conn.execute("SELECT mod FROM puzzle_mods WHERE id = ?;", (mod_id,)).fetchone()
            mod = self.mods[mod_id] = PyProgram.from_bytes(row[0])
        return mod

    def _node(self, puzzle: PyProgram):
        mod, args = puzzle.uncurry()
        if mod == puzzle:  # not curried: a puzzle mod with no args
            return PyProgram.to((self.mod_id(puzzle), []))
        items = []
        for arg in args.as_iter():
            sub_mod, _ = arg.uncurry()
            items.append((1, self._node(arg)) if sub_mod != arg else (0, arg))
        return PyProgram.to((self.mod_id(mod), items))

    def encode(self, puzzle: PyProgram, puzzle_hash: bytes):
        """Tree bytes of a puzzle, None when the tree does not rebuild it (lossless check)"""
        puzzle_hash = bytes(puzzle_hash)
        if puzzle_hash in self.trees:
            return self.trees[puzzle_hash]
        tree = bytes(self._node(puzzle))
        if bytes(self.decode(tree).get_tree_hash()) != puzzle_hash:
            tree = None
        if len(self.trees) > self.CACHE_SIZE:
            self.trees.clear()
        self.trees[puzzle_hash] = tree
        return tree

    def _rebuild(self, node: PyProgram) -> PyProgram:
        mod = self.mod(node.first().as_int())
        args = []
        for item in node.rest().as_iter():
            args.append(self._rebuild(item.rest()) if item.first().as_int() == 1 else item.rest())
        return mod.curry(*args) if args else mod

    def decode(self, tree: bytes) -> PyProgram:
        return self._rebuild(PyProgram.from_bytes(tree))


def _amount_bytes(amount: int) -> bytes:
    return int(amount).to_bytes(8, 'big')


def _bundle_hash_bytes(spend_bundle_hash) -> bytes:
    """Bundle hashes come as bytes or as hex, with or without 0x."""
    if isinstance(spend_bundle_hash, str):
        return bytes.fromhex(spend_bundle_hash.removeprefix('0x'))
    return bytes(spend_bundle_hash)


def save_spend_bundle(conn, codec: PuzzleModCodec, spend_bundle: SpendBundle, first_seen: float = None,
                      fee: int = None, cost: int = None, status: str = 'pending', block_height: int = None,
                      fingerprints: list = None, created_coins: list = None):
    """Save a bundle as a full row; the id of the row (also when it was already saved).
    created_coins: the Coins it creates (the mempool item's additions); None: run the bundle to
    get them. fingerprints: the layered puzzle fingerprint of each spend, in order.
    Does not commit: the caller commits, once for many bundles."""
    bundle_hash = bytes(spend_bundle.name())
    row = conn.execute("SELECT id FROM spend_bundles WHERE spend_bundle_hash = ?;", (bundle_hash,)).fetchone()
    if row is not None:
        return row[0]
    if created_coins is None:
        created_coins = bundle_additions(spend_bundle)
    cursor = conn.execute(
        "INSERT INTO spend_bundles (spend_bundle_hash, first_seen, status, block_height, fee, cost, "
        "aggregated_signature) VALUES (?, ?, ?, ?, ?, ?, ?);",
        (bundle_hash, first_seen or time.time(), status, block_height, fee, cost,
         bytes(spend_bundle.aggregated_signature)))
    bundle_id = cursor.lastrowid
    rows = []
    for i, spend in enumerate(spend_bundle.coin_spends):
        coin = spend.coin
        puzzle = PyProgram.from_bytes(bytes(spend.puzzle_reveal))
        tree = codec.encode(puzzle, coin.puzzle_hash)
        rows.append((bundle_id, i, bytes(coin.name()), bytes(coin.parent_coin_info), bytes(coin.puzzle_hash),
                     _amount_bytes(coin.amount), tree, None if tree is not None else bytes(spend.puzzle_reveal),
                     bytes(spend.solution), fingerprints[i] if fingerprints and i < len(fingerprints) else None))
    conn.executemany(
        "INSERT INTO coin_spends (spend_bundle_id, spend_index, coin_id, parent_id, puzzle_hash, amount, "
        "puzzle_tree, puzzle_full, solution, fingerprint) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);", rows)
    conn.executemany(
        "INSERT OR IGNORE INTO created_coins (spend_bundle_id, coin_id, puzzle_hash, amount) VALUES (?, ?, ?, ?);",
        [(bundle_id, bytes(c.name()), bytes(c.puzzle_hash), _amount_bytes(c.amount)) for c in created_coins])
    return bundle_id


def bundle_additions(spend_bundle: SpendBundle) -> list:
    """The coins a bundle creates, by running it (validate_clvm_and_signature: signature too)"""
    conds = validate_clvm_and_signature(spend_bundle, DEFAULT_CONSTANTS.MAX_BLOCK_COST_CLVM,
                                        DEFAULT_CONSTANTS, 1000000000)[0]
    coins = []
    for spend in conds.spends:
        for puzzle_hash, amount, _ in spend.create_coin:
            coins.append(Coin(bytes32(spend.coin_id), puzzle_hash, uint64(amount)))
    return coins


def spend_bundle_from_db(conn, bundle_id: int, codec: PuzzleModCodec = None):
    """The SpendBundle of a full row, None for a trimmed row (rebuild it from the node:
    SCAN.saved_spend_bundle)"""
    codec = codec or PuzzleModCodec(conn)
    row = conn.execute("SELECT aggregated_signature, trimmed FROM spend_bundles WHERE id = ?;", (bundle_id,)).fetchone()
    if row is None or row[1]:
        return None
    spends = []
    for parent, puzzle_hash, amount, tree, full, solution in conn.execute(
            "SELECT parent_id, puzzle_hash, amount, puzzle_tree, puzzle_full, solution FROM coin_spends "
            "WHERE spend_bundle_id = ? ORDER BY spend_index;", (bundle_id,)):
        puzzle = PyProgram.from_bytes(full) if full is not None else codec.decode(tree)
        coin = Coin(bytes32(parent), bytes32(puzzle_hash), uint64(int.from_bytes(amount, 'big')))
        spends.append(CoinSpend(coin, RsProgram.from_bytes(bytes(puzzle)), RsProgram.from_bytes(solution)))
    return SpendBundle(spends, G2Element.from_bytes(row[0]))


def add_spend_bundle_to_group(conn, spend_bundle_id: int, group_name: str, name: str = None):
    """A bundle in a group (e.g. watch later) is kept: never trimmed. name: the user's name of the
    bundle in the group (None keeps the one it has). Does not commit."""
    conn.execute("INSERT OR IGNORE INTO spend_bundle_group_names (name) VALUES (?);", (group_name,))
    group_id = conn.execute("SELECT id FROM spend_bundle_group_names WHERE name = ?;", (group_name,)).fetchone()[0]
    conn.execute("INSERT OR IGNORE INTO spend_bundle_groups (group_id, spend_bundle_id) VALUES (?, ?);",
                 (group_id, spend_bundle_id))
    if name is not None:
        conn.execute("UPDATE spend_bundle_groups SET name = ? WHERE group_id = ? AND spend_bundle_id = ?;",
                     (name, group_id, spend_bundle_id))
    conn.execute("UPDATE spend_bundles SET keep = 1 WHERE id = ?;", (spend_bundle_id,))


def add_spend_bundles_to_watch_later(conn, spend_bundle_hash, name: str = None) -> bool:
    """Add a saved bundle to the watch later group, with the user's name for it. False if the
    bundle is not in the DB."""
    row = conn.execute("SELECT id FROM spend_bundles WHERE spend_bundle_hash = ?;",
                       (_bundle_hash_bytes(spend_bundle_hash),)).fetchone()
    if row is None:
        return False
    add_spend_bundle_to_group(conn, row[0], "watch later", name)
    conn.commit()
    return True


def watch_later_name(conn, spend_bundle_hash):
    """The name of a bundle in watch later ('' without one), None when it is not there"""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'spend_bundle_groups'").fetchone() is None:
        return None
    columns = [c[1] for c in conn.execute("PRAGMA table_info(spend_bundle_groups);")]
    row = conn.execute(
        f"SELECT {'g.name' if 'name' in columns else 'NULL'} FROM spend_bundle_groups g "
        "JOIN spend_bundles b ON b.id = g.spend_bundle_id JOIN spend_bundle_group_names n ON n.id = g.group_id "
        "WHERE b.spend_bundle_hash = ? AND n.name = 'watch later';", (_bundle_hash_bytes(spend_bundle_hash),)).fetchone()
    return None if row is None else (row[0] or '')


def remove_spend_bundle_from_group(conn, spend_bundle_hash, group_name: str = "watch later") -> bool:
    """Take a bundle out of a group; in no group any more, it is not kept (it can be trimmed and
    deleted by age again). False if the bundle is not in that group. Commits"""
    row = conn.execute(
        "SELECT g.id, b.id FROM spend_bundle_groups g JOIN spend_bundles b ON b.id = g.spend_bundle_id "
        "JOIN spend_bundle_group_names n ON n.id = g.group_id WHERE b.spend_bundle_hash = ? AND n.name = ?;",
        (_bundle_hash_bytes(spend_bundle_hash), group_name)).fetchone()
    if row is None:
        return False
    conn.execute("DELETE FROM spend_bundle_groups WHERE id = ?;", (row[0],))
    if conn.execute("SELECT 1 FROM spend_bundle_groups WHERE spend_bundle_id = ?;", (row[1],)).fetchone() is None:
        conn.execute("UPDATE spend_bundles SET keep = 0 WHERE id = ?;", (row[1],))
    conn.commit()
    return True


# --- what each bundle is (EXPLORING: spend bundles): written by SCAN.classify_saved_bundles, read by the
# spend bundles view as groups (bundle_group_stats) and pages (bundle_page)

def sb_meta(conn, key: str):
    row = conn.execute("SELECT value FROM sb_meta WHERE key = ?;", (key,)).fetchone()
    return row[0] if row else None


def set_sb_meta(conn, key: str, value: str):
    """Does not commit"""
    conn.execute("INSERT OR REPLACE INTO sb_meta (key, value) VALUES (?, ?);", (key, value))


def reset_bundle_classification(conn):
    """Every bundle to classify again (the rules changed). Does not commit"""
    conn.execute("DELETE FROM bundle_solution_actions;")
    conn.execute("UPDATE spend_bundles SET classified = 0 WHERE classified != 0;")


def unclassified_bundles(conn, limit: int) -> list:
    return [r[0] for r in conn.execute("SELECT id FROM spend_bundles WHERE classified = 0 ORDER BY id LIMIT ?;",
                                       (limit,))]


def count_unclassified_bundles(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM spend_bundles WHERE classified = 0;").fetchone()[0]


def _in_chunks(conn, sql: str, ids: list, chunk: int = 500):
    """The rows of sql (with {marks} for the ids) over ids, chunk by chunk (the limit of the
    variables of a query)"""
    for i in range(0, len(ids), chunk):
        part = ids[i:i + chunk]
        yield from conn.execute(sql.format(marks=','.join('?' * len(part))), part)


def bundle_spends(conn, bundle_ids: list) -> dict:
    """bundle id -> [(spend id, layered puzzle fingerprint)] in the bundle's order"""
    out = {}
    for bundle_id, spend_id, fingerprint in _in_chunks(
            conn, "SELECT spend_bundle_id, id, fingerprint FROM coin_spends WHERE spend_bundle_id IN ({marks}) "
                  "ORDER BY spend_bundle_id, spend_index;", bundle_ids):
        out.setdefault(bundle_id, []).append((spend_id, fingerprint))
    return out


def bundle_fees(conn, bundle_ids: list) -> dict:
    """bundle id -> its fee (None when not known)"""
    return dict(_in_chunks(conn, "SELECT id, fee FROM spend_bundles WHERE id IN ({marks});", bundle_ids))


def spend_solutions(conn, spend_ids: list) -> dict:
    """spend id -> its solution (None when trimmed and not kept)"""
    return dict(_in_chunks(conn, "SELECT id, solution FROM coin_spends WHERE id IN ({marks});", spend_ids))


def bundle_pattern_id(conn, key: str, cache: dict) -> int:
    """The id of a pattern (SCAN.pattern_key), added when new. cache: key -> id. Does not commit"""
    pattern_id = cache.get(key)
    if pattern_id is None:
        conn.execute("INSERT OR IGNORE INTO bundle_patterns (fingerprints) VALUES (?);", (key,))
        pattern_id = cache[key] = conn.execute("SELECT id FROM bundle_patterns WHERE fingerprints = ?;",
                                               (key,)).fetchone()[0]
    return pattern_id


def delete_unused_bundle_patterns(conn) -> int:
    """Delete the patterns no bundle has (from the kept counts: no read of every bundle); their row
    of pattern_stats goes with them (trigger pattern_stats_pattern_delete): an id used again by a new
    pattern does not get the old name. Does not commit"""
    return conn.execute("DELETE FROM bundle_patterns WHERE id NOT IN "
                        "(SELECT pattern_id FROM pattern_stats WHERE bundles > 0);").rowcount


def bundle_pattern_keys(conn) -> dict:
    """pattern id -> its key (SCAN.pattern_key)"""
    return dict(conn.execute("SELECT id, fingerprints FROM bundle_patterns;"))


def sb_actions_text(times: dict) -> str:
    """The solution actions of a spend as coin_spends keeps them: the ids, space separated, with
    :n when the spend runs one n times ('forge_add_liquidity forge_swap:3'); None for no action"""
    return ' '.join(action if n == 1 else f"{action}:{n}" for action, n in sorted(times.items())) or None


def sb_actions_of_text(text: str) -> dict:
    """solution action id -> how many times the spend runs it, from sb_actions_text"""
    parts = [part.partition(':') for part in (text or '').split()]
    return {action: int(n or 1) for action, _, n in parts}


def save_bundle_classification(conn, rows: list, spend_actions: dict):
    """rows: (bundle id, pattern id, spends, {solution action id: times}); spend_actions: spend id ->
    {solution action id: times}, only the spends with one. A spend is written only when its actions
    change: most have none. Does not commit"""
    stored = dict(_in_chunks(conn, "SELECT id, solution_actions FROM coin_spends WHERE spend_bundle_id IN ({marks}) "
                                   "AND solution_actions IS NOT NULL;", [r[0] for r in rows]))
    texts = {spend_id: sb_actions_text(times) for spend_id, times in spend_actions.items()}
    conn.executemany("UPDATE coin_spends SET solution_actions = ? WHERE id = ?;",
                     [(texts.get(spend_id), spend_id) for spend_id in stored.keys() | texts.keys()
                      if texts.get(spend_id) != stored.get(spend_id)])
    for bundle_id, pattern_id, spends, solution_actions in rows:
        conn.execute("UPDATE spend_bundles SET pattern_id = ?, spends = ?, solution_actions = ?, classified = 1 WHERE id = ?;",
                     (pattern_id, spends, ' '.join(sorted(solution_actions)) or None, bundle_id))
        conn.execute("DELETE FROM bundle_solution_actions WHERE spend_bundle_id = ?;", (bundle_id,))
        conn.executemany("INSERT INTO bundle_solution_actions (spend_bundle_id, solution_action, times) VALUES (?, ?, ?);",
                         [(bundle_id, solution_action, times) for solution_action, times in solution_actions.items()])


def related_bundles(conn, spend_bundle_hash) -> list:
    """The saved bundles that spend some of the same coins as this one (a fee bump, a conflict, the
    version that reached the chain), and this bundle, to compare them, the oldest first: a dict per
    bundle, 'hash' (hex), 'status', 'block_height', 'fee', 'first_seen', 'shared' (how many coins
    it shares with this one; this one: all its coins), 'relation' ('this bundle', 'replaced this
    one', 'replaced by this one', 'spends the same coins'). None when the bundle is not saved"""
    me = conn.execute("SELECT id, replaced_by, spend_bundle_hash, status, block_height, fee, first_seen "
                      "FROM spend_bundles WHERE spend_bundle_hash = ?;",
                      (_bundle_hash_bytes(spend_bundle_hash),)).fetchone()
    if me is None:
        return None
    coins = conn.execute("SELECT COUNT(DISTINCT coin_id) FROM coin_spends WHERE spend_bundle_id = ?;",
                         (me[0],)).fetchone()[0]
    rows = conn.execute(
        "SELECT b.id, b.spend_bundle_hash, b.status, b.block_height, b.fee, b.first_seen, b.replaced_by, "
        "COUNT(DISTINCT c.coin_id) FROM coin_spends c "
        "JOIN coin_spends o ON o.coin_id = c.coin_id AND o.spend_bundle_id != c.spend_bundle_id "
        "JOIN spend_bundles b ON b.id = o.spend_bundle_id WHERE c.spend_bundle_id = ? "
        "GROUP BY b.id ORDER BY b.first_seen;", (me[0],)).fetchall()
    out = []
    for bid, h, status, height, fee, first_seen, replaced_by, shared in rows:
        relation = ('replaced this one' if bid == me[1] else 'replaced by this one' if replaced_by == me[0]
                    else 'spends the same coins')
        out.append({'hash': bytes(h).hex(), 'status': status, 'block_height': height, 'fee': fee,
                    'first_seen': first_seen, 'shared': shared, 'relation': relation})
    out.append({'hash': bytes(me[2]).hex(), 'status': me[3], 'block_height': me[4], 'fee': me[5],
                'first_seen': me[6], 'shared': coins, 'relation': 'this bundle'})
    return sorted(out, key=lambda r: r['first_seen'] or 0)


def count_spend_bundles(conn) -> tuple:
    """(bundles, watched): the classified ones from pattern_stats, the others (not yet classified)
    on the index on pattern_id; the watched ones on theirs (idx_sb_watched): no count of every bundle"""
    classified = conn.execute("SELECT COALESCE(SUM(bundles), 0) FROM pattern_stats;").fetchone()[0]
    return (classified + conn.execute("SELECT COUNT(*) FROM spend_bundles WHERE pattern_id IS NULL;").fetchone()[0],
            conn.execute("SELECT COUNT(*) FROM spend_bundles WHERE keep = 1;").fetchone()[0])


def _sql_in(values) -> str:
    return ','.join('?' * len(values))


def bundle_page(conn, pattern_ids: list = None, solution_actions: list = None, watched: bool = False,
                match=None, limit: int = 5_000, found: int = None, statuses: list = None,
                heights: list = None, hashes: list = None, ids=None, progress=None) -> tuple:
    """The saved bundles newest first that pass the column filters, and that match takes (a
    function of the row; None: all): (the first limit rows, how many there are). The column
    filters, done by the database, each None for all: pattern_ids, solution_actions (any of them),
    watched only, statuses, heights (a part of the height, any), hashes (a part of the hash in hex,
    any), ids (only these bundle ids: what bundles_of_search found). progress(done, total, found):
    called while match reads the rows, it may raise to stop. A row: id, hash (hex), first_seen, status, block_height, fee, cost, keep, pattern_id,
    spends, solution_actions (ids), and with watched its name in watch later ('name'). Without
    match the rows are a LIMIT and a COUNT; with it every row of the selection is read"""
    where, params = [], []
    if pattern_ids is not None:
        where.append(f"pattern_id IN ({_sql_in(pattern_ids)})")
        params += list(pattern_ids)
    if solution_actions is not None:
        where.append(f"id IN (SELECT spend_bundle_id FROM bundle_solution_actions "
                     f"WHERE solution_action IN ({_sql_in(solution_actions)}))")
        params += list(solution_actions)
    if statuses is not None:
        where.append(f"status IN ({_sql_in(statuses)})")
        params += list(statuses)
    if heights is not None:  # a part of the height: instr, not LIKE (no wildcards to escape)
        where.append("block_height IS NOT NULL AND (" +
                     (' OR '.join(["instr(CAST(block_height AS TEXT), ?) > 0"] * len(heights)) or "0") + ")")
        params += list(heights)
    if hashes is not None:  # a part of the hash in hex, 0x or not, any case (hex() is upper case)
        where.append("(" + (' OR '.join(["instr(hex(spend_bundle_hash), ?) > 0"] * len(hashes)) or "0") + ")")
        params += [h.removeprefix('0x').removeprefix('0X').upper() for h in hashes]
    if ids is not None:  # in a temporary table: more ids than the ? a query can have
        conn.execute("DROP TABLE IF EXISTS temp.sb_selection;")
        conn.execute("CREATE TEMP TABLE sb_selection (id INTEGER PRIMARY KEY);")
        conn.executemany("INSERT INTO temp.sb_selection VALUES (?);", [(i,) for i in ids])
        where.append("id IN (SELECT id FROM temp.sb_selection)")
    if watched:
        where.append("keep = 1")
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    # the name only for the watched ones: a subquery on every row of all the bundles would be slow
    name_sql = (", (SELECT g.name FROM spend_bundle_groups g JOIN spend_bundle_group_names n ON n.id = g.group_id "
                "WHERE g.spend_bundle_id = spend_bundles.id AND n.name = 'watch later')") if watched else ""
    select = (f"SELECT id, spend_bundle_hash, first_seen, status, block_height, fee, cost, keep, pattern_id, spends, "
              f"solution_actions{name_sql} FROM spend_bundles")
    sql = f"{select} {where_sql} ORDER BY first_seen DESC"

    def row_of(r):
        row = {'id': r[0], 'hash': bytes(r[1]).hex(), 'first_seen': r[2], 'status': r[3], 'block_height': r[4],
               'fee': r[5], 'cost': r[6], 'keep': r[7], 'pattern_id': r[8], 'spends': r[9],
               'solution_actions': r[10].split() if r[10] else []}
        if watched:
            row['name'] = r[11]
        return row

    if match is None and (heights is not None or hashes is not None or ids is not None):
        # a part of a value: no index finds it, and the page would walk the table (wide rows) to find
        # a few (the bundles a search found, the same way). The ids that match are read from an index first (a covering one: a few times faster);
        # when they fit in a page, their rows are read by id
        ids = [r[0] for r in conn.execute(f"SELECT id FROM spend_bundles {where_sql};", params)]
        if len(ids) <= limit:
            if not ids:
                return [], 0
            rows = [row_of(r) for r in conn.execute(
                f"{select} WHERE id IN ({_sql_in(ids)}) ORDER BY first_seen DESC;", ids)]
            return rows, len(ids)
        found = len(ids)  # more than a page: the page stops at the first limit of them
    if match is None:
        # found: how many there are, when the caller knows it (from the kept statistics): no count
        rows = [row_of(r) for r in conn.execute(f"{sql} LIMIT ?;", params + [limit])]
        if found is None:
            found = conn.execute(f"SELECT COUNT(*) FROM spend_bundles {where_sql};", params).fetchone()[0]
        return rows, found
    rows, found = [], 0
    total = conn.execute(f"SELECT COUNT(*) FROM spend_bundles {where_sql};", params).fetchone()[0] if progress else 0
    for done, r in enumerate(conn.execute(f"{sql};", params)):
        if progress and done % 2_000 == 0:
            progress(done, total, found)
        row = row_of(r)
        if match(row):
            found += 1
            if len(rows) < limit:
                rows.append(row)
    return rows, found


SEARCH_BATCH = 900  # coins per query of a search: under the ? a query can have, and a step of its bar


def bundles_of_search(conn, node_conn, bundle_hash: bytes = None, coin_id: bytes = None,
                      puzzle_hash: bytes = None, progress=None) -> set:
    """The ids of the saved bundles that have the bundle hash, or spend or create the coin, or spend
    or create a coin of the puzzle hash (an address), also the coins hinted to it (CATs, NFTs).
    Each by an index: the coins of a puzzle hash and the parents of the coins come from the node DB
    (node_conn, None: without it), since a trimmed bundle no longer keeps the coins it created: it
    is found by their parent, among the coins it spent. progress(done, total, found): before each
    batch of coins, it may raise to stop"""
    ids = set()
    if bundle_hash is not None:
        ids |= {r[0] for r in conn.execute("SELECT id FROM spend_bundles WHERE spend_bundle_hash = ?;", (bundle_hash,))}
    coins = {}  # coin id -> parent (None: not in the node DB)
    if coin_id is not None:
        coins[coin_id] = None
    if puzzle_hash is not None:
        ids |= {r[0] for r in conn.execute("SELECT spend_bundle_id FROM coin_spends WHERE puzzle_hash = ?;", (puzzle_hash,))}
        ids |= {r[0] for r in conn.execute("SELECT spend_bundle_id FROM created_coins WHERE puzzle_hash = ?;",
                                           (puzzle_hash,))}
    if node_conn is not None:
        if coin_id is not None:
            coins.update((bytes(c), bytes(p)) for c, p in node_conn.execute(
                "SELECT coin_name, coin_parent FROM coin_record WHERE coin_name = ?;", (coin_id,)))
        if puzzle_hash is not None:
            coins.update((bytes(c), bytes(p)) for c, p in node_conn.execute(
                "SELECT coin_name, coin_parent FROM coin_record WHERE puzzle_hash = ?;", (puzzle_hash,)))
            coins.update((bytes(c), bytes(p)) for c, p in node_conn.execute(
                "SELECT c.coin_name, c.coin_parent FROM hints h JOIN coin_record c ON c.coin_name = h.coin_id "
                "WHERE h.hint = ?;", (puzzle_hash,)))
    items = list(coins.items())
    for start in range(0, len(items), SEARCH_BATCH):
        if progress:
            progress(start, len(items), len(ids))
        part = items[start:start + SEARCH_BATCH]
        coin_ids = [c for c, _ in part]
        ids |= {r[0] for r in conn.execute(
            f"SELECT spend_bundle_id FROM coin_spends WHERE coin_id IN ({_sql_in(coin_ids)}) "
            f"UNION SELECT spend_bundle_id FROM created_coins WHERE coin_id IN ({_sql_in(coin_ids)});", coin_ids * 2)}
        parents = list({p for _, p in part if p is not None})
        if parents:
            ids |= {r[0] for r in conn.execute(
                f"SELECT cs.spend_bundle_id FROM coin_spends cs JOIN spend_bundles s ON s.id = cs.spend_bundle_id "
                f"WHERE cs.coin_id IN ({_sql_in(parents)}) AND s.trimmed != 0;", parents)}
    return ids


BUNDLE_COLUMNS = ("id, spend_bundle_hash, first_seen, last_seen, status, block_height, fee, cost, "
                  "aggregated_signature, replaced_by, trimmed, keep")


def load_spend_bundles(conn, group_name=None):
    """The bundles of a group (all with None), as BundleState; None when the group does not exist"""
    if group_name is None:
        rows = conn.execute(f"SELECT {BUNDLE_COLUMNS} FROM spend_bundles;").fetchall()
    else:
        if conn.execute("SELECT id FROM spend_bundle_group_names WHERE name = ?;", (group_name,)).fetchone() is None:
            return None
        rows = conn.execute(
            f"SELECT {', '.join('s.' + c.strip() for c in BUNDLE_COLUMNS.split(','))} FROM spend_bundles s "
            "JOIN spend_bundle_groups g ON s.id = g.spend_bundle_id "
            "JOIN spend_bundle_group_names n ON n.id = g.group_id WHERE n.name = ?;", (group_name,)).fetchall()
    return [BundleState(row) for row in rows]


def load_spend_bundle(conn, bundle_hash, group_name=None):
    """[BundleState] of one bundle (in the group, if given), None when it is not there"""
    bundles = load_spend_bundles(conn, group_name) if group_name else [
        BundleState(row) for row in conn.execute(f"SELECT {BUNDLE_COLUMNS} FROM spend_bundles "
                                                 "WHERE spend_bundle_hash = ?;", (_bundle_hash_bytes(bundle_hash),))]
    if group_name and bundles:
        wanted = _bundle_hash_bytes(bundle_hash).hex()
        bundles = [b for b in bundles if b.spend_bundle_hash == wanted]
    return bundles or None


def mark_bundles(conn, updates: list):
    """Status changes from the mempool scanner: (bundle hash hex, status, block height, last seen,
    replaced by: a bundle hash hex or None). Commits."""
    for bundle_hash, status, block_height, last_seen, replaced_by in updates:
        replaced_id = None
        if replaced_by:
            row = conn.execute("SELECT id FROM spend_bundles WHERE spend_bundle_hash = ?;",
                               (bytes.fromhex(replaced_by),)).fetchone()
            replaced_id = row[0] if row else None
        conn.execute("UPDATE spend_bundles SET status = ?, block_height = ?, last_seen = coalesce(last_seen, ?), "
                     "replaced_by = coalesce(?, replaced_by) WHERE spend_bundle_hash = ? AND trimmed = 0;",
                     (status, block_height, last_seen, replaced_id, bytes.fromhex(bundle_hash)))
    conn.commit()


def trim_spend_bundle(conn, bundle_id: int):
    """Drop what the node has (puzzles, created coins) and the solutions sb_keeps_solution does
    not keep: checked before by the caller. Does not commit."""
    conn.execute("UPDATE coin_spends SET puzzle_tree = NULL, puzzle_full = NULL WHERE spend_bundle_id = ?;",
                 (bundle_id,))
    dropped = [(spend_id,) for spend_id, fingerprint, solution in conn.execute(
        "SELECT id, fingerprint, solution FROM coin_spends WHERE spend_bundle_id = ?;", (bundle_id,)).fetchall()
        if not sb_keeps_solution(fingerprint, solution)]
    conn.executemany("UPDATE coin_spends SET solution = NULL WHERE id = ?;", dropped)
    conn.execute("DELETE FROM created_coins WHERE spend_bundle_id = ?;", (bundle_id,))
    conn.execute("UPDATE spend_bundles SET trimmed = ? WHERE id = ?;", (SB_TRIMMED, bundle_id))


def fill_trimmed_solutions(conn, bundle_id: int, solutions: list):
    """A bundle trimmed without its solutions (SB_TRIMMED_ALL) gets back the ones
    sb_keeps_solution keeps; solutions: the solution of each spend, in the bundle's order, read
    from its block. Does not commit."""
    spends = conn.execute("SELECT id, fingerprint FROM coin_spends WHERE spend_bundle_id = ? ORDER BY spend_index;",
                          (bundle_id,)).fetchall()
    conn.executemany("UPDATE coin_spends SET solution = ? WHERE id = ?;",
                     [(bytes(solution), spend_id) for (spend_id, fingerprint), solution in zip(spends, solutions)
                      if sb_keeps_solution(fingerprint, solution)])
    # its solution actions can change with the solutions back: classified again
    conn.execute("UPDATE spend_bundles SET trimmed = ?, classified = 0 WHERE id = ?;", (SB_TRIMMED, bundle_id))


def spend_bundle_db_stats(conn) -> dict:
    """Counts by status and kind, for a status line"""
    out = {'full': 0, 'trimmed': 0}
    for status, trimmed, count in conn.execute(
            "SELECT status, trimmed, COUNT(*) FROM spend_bundles GROUP BY status, trimmed;"):
        out[status] = out.get(status, 0) + count
        out['trimmed' if trimmed else 'full'] += count
    return out


# a block's timestamp is set when the farmer makes it, at a signage point; it reaches the
# chain at least NUM_SP_INTERVALS_EXTRA signage points later (~28 s on mainnet)
BLOCK_INFUSION_DELAY = (DEFAULT_CONSTANTS.NUM_SP_INTERVALS_EXTRA * DEFAULT_CONSTANTS.SUB_SLOT_TIME_TARGET
                        / DEFAULT_CONSTANTS.NUM_SPS_SUB_SLOT)


def recent_transaction_block_timestamps(db_path, n_blocks=300, window: float = None) -> list:
    """Timestamps of the transaction blocks among the last n_blocks of the main chain, oldest
    first (only transaction blocks have one: about 1 block in 3). window: only those of the
    window seconds before the last one (an hour is ~192 blocks at 18.75 s: 300 cover it)."""
    conn = get_connection(db_path)
    try:
        rows = conn.execute("SELECT block_record FROM full_blocks WHERE in_main_chain = 1 "
                            "ORDER BY height DESC LIMIT ?;", (n_blocks,)).fetchall()
    finally:
        conn.close()
    timestamps = sorted(t for t in (BlockRecord.from_bytes(row[0]).timestamp for row in rows) if t is not None)
    if window is not None and timestamps:
        timestamps = [t for t in timestamps if t >= timestamps[-1] - window]
    return timestamps


def block_coins(db_path, height) -> tuple:
    """Coins created and coins spent at a height, from the coin_record table of the node DB:
    (added, removed), each coin is (coin id, amount, puzzle hash, coinbase, confirmed height,
    spent height), ids in hex. The spent height is 0 or less for an unspent coin."""
    columns = "coin_name, amount, puzzle_hash, coinbase, confirmed_index, spent_index"
    conn = get_connection(db_path)
    try:
        added = conn.execute(f"SELECT {columns} FROM coin_record WHERE confirmed_index = ?;", (height,)).fetchall()
        # nothing is spent in the first block: a spent height of 0 is every unspent coin of the chain (40 GB)
        removed = conn.execute(f"SELECT {columns} FROM coin_record WHERE spent_index = ?;",
                               (height,)).fetchall() if height > 0 else []
    finally:
        conn.close()

    def parse(row):
        return (row[0].hex(), int.from_bytes(row[1], 'big'), row[2].hex(), bool(row[3]), row[4], row[5])

    return [parse(row) for row in added], [parse(row) for row in removed]


def saved_bundles_spending_coins(db_path, coin_ids: list) -> list:
    """Bundles saved in the spend bundle DB that spend at least one of these coins (hex ids):
    a list of (bundle hash, {coin id: solution}, fee, cost, fingerprints), hashes and solutions in hex, with all
    the coins of the bundle; fee and cost as saved (None when not known).
    A trimmed bundle can miss solutions (None, see sb_keeps_solution): it was checked against
    its block when trimmed"""
    conn = sqlite3.connect(db_path, timeout=SQL_TIMEOUT)
    try:
        bundle_ids = set()
        for i in range(0, len(coin_ids), 500):  # the limit of the variables of a query
            chunk = [bytes.fromhex(coin_id) for coin_id in coin_ids[i:i + 500]]
            marks = ','.join('?' * len(chunk))
            rows = conn.execute(f"SELECT spend_bundle_id FROM coin_spends WHERE coin_id IN ({marks});", chunk)
            bundle_ids.update(row[0] for row in rows)

        bundles = []
        for bundle_id in bundle_ids:
            bundle_hash = conn.execute("SELECT spend_bundle_hash, fee, cost FROM spend_bundles WHERE id = ?;",
                                       (bundle_id,)).fetchone()
            coins = conn.execute(
                "SELECT coin_id, solution, fingerprint FROM coin_spends WHERE spend_bundle_id = ?;",
                (bundle_id,)).fetchall()
            if bundle_hash is not None:
                bundles.append((bytes(bundle_hash[0]).hex(),
                                {bytes(coin_id).hex(): bytes(solution).hex() if solution is not None else None
                                 for coin_id, solution, _ in coins},
                                bundle_hash[1], bundle_hash[2],
                                [fp for _, _, fp in coins if fp]))
        return bundles
    finally:
        conn.close()


def refresh_bundle_status(conn, spend_bundle_id):
    """Check a pending bundle's coins on chain and update its status:
    - confirmed: all its coins are spent with its solutions, block_height is where;
    - conflict: a coin was spent with another solution (another bundle won);
    - pending: some coins are not spent yet (or the node does not know them).
    Slow (2 RPC calls per coin): run it in a thread. Returns (status, block_height),
    or None when the node does not answer."""
    cursor = conn.cursor()
    cursor.execute("SELECT coin_id, solution FROM coin_spends WHERE spend_bundle_id = ?;",
                   (spend_bundle_id,))
    spends = cursor.fetchall()
    if len(spends) == 0:
        return None

    status, block_height = 'confirmed', None
    for coin_id, solution in spends:
        try:
            record = RPC.call_rpc_node('get_coin_record_by_name', name='0x' + coin_id.hex())
        except Exception:
            record = None  # not on chain yet (e.g. a coin created in the bundle itself)
        if not record or not record.get('spent'):
            status, block_height = 'pending', None
            break
        height = record['spent_block_index']
        try:
            out = RPC.call_rpc_node('get_puzzle_and_solution', coin_id=coin_id.hex(), height=height)
        except Exception:
            return None
        chain_solution = PyProgram.fromhex(out['solution'].removeprefix('0x'))
        if chain_solution.get_tree_hash() != PyProgram.from_bytes(solution).get_tree_hash():
            status, block_height = 'conflict', height
            break
        block_height = height if block_height is None else max(block_height, height)

    cursor.execute("UPDATE spend_bundles SET status = ?, block_height = ? WHERE id = ?;",
                   (status, block_height, spend_bundle_id))
    conn.commit()
    return status, block_height


############### mempool structure ######################

# mempool items
## why not to use the class Spendbundle()?
class MempoolItem:

    def __init__(self, spend_bundle_hash=None, rpc_json_item=None, raw_json_spendbundle=None, timestamp=None):
        if rpc_json_item is not None:
            self.spend_bundle_hash = spend_bundle_hash
            self.cost = rpc_json_item['cost']
            self.fee = rpc_json_item['fee']

            self.addition_amount = rpc_json_item['npc_result']['conds']['addition_amount']
            self.removal_amount = rpc_json_item['npc_result']['conds']['removal_amount']
            self.additions = rpc_json_item['additions']
            self.removals = rpc_json_item['removals']
            self.spend_bundle = rpc_json_item['spend_bundle']
            self.added_coins_count = len(self.additions)
            self.removed_coins_count = len(self.removals)
            self.fee_per_cost = self.fee / self.cost

            self.added_at = time.time()
            self.removed_at = None
            self.coin_types = None
            self.single_coins_with_all_type = None  # list of internal puzzle
            # form to store coin type (dic with tuple)
        elif raw_json_spendbundle is not None and timestamp is not None:

            sp: SpendBundle = SpendBundle.from_json_dict(raw_json_spendbundle)


            #def validate_clvm_and_signature(
            #    new_spend: SpendBundle,
            #    max_cost: int,
            #    constants: ConsensusConstants,
            #    peak_height: int)
            #    -> tuple[SpendBundleConditions, list[tuple[bytes32, GTElement]], float]: ...

            sp_conds: SpendBundleConditions = validate_clvm_and_signature(
                sp,
                DEFAULT_CONSTANTS.MAX_BLOCK_COST_CLVM,  # max cost
                DEFAULT_CONSTANTS,  # ConsensusConstants
                1000000000)  # peak_height
            sp_conds = sp_conds[0]  # keep only the conditions

            # sp_conds.condition_cost
            # sp_conds.execution_cost
            # sp_conds.reserve_fee)

            self.spend_bundle_hash = sp.name()

            self.cost = sp_conds.cost
            self.fee = sp_conds.removal_amount - sp_conds.addition_amount

            self.addition_amount = sp_conds.addition_amount
            self.removal_amount = sp_conds.removal_amount

            # spends
            spends = sp_conds.spends

            removals_dict: dict[bytes32, Coin] = {}
            additions_dict: dict[bytes32, Coin] = {}
            hints: dict[bytes32, bytes] = {}  # the hint of a created coin (its first memo, 32 bytes)
            addition_amount: int = 0
            removal_amount: int = 0

            for spend in spends:
                coin_id = bytes32(spend.coin_id)
                removals_dict[coin_id] = Coin(spend.parent_id, spend.puzzle_hash, spend.coin_amount)
                removal_amount += spend.coin_amount
                spend_additions = []
                for puzzle_hash, amount, hint in spend.create_coin:
                    child_coin = Coin(coin_id, puzzle_hash, uint64(amount))
                    spend_additions.append(child_coin)
                    additions_dict[child_coin.name()] = child_coin
                    if hint:
                        hints[child_coin.name()] = bytes(hint)
                    addition_amount += child_coin.amount

            # convert to dict for compatibility
            def coin_to_dict(coin):
                return {'parent_coin_info': f'0x{coin.parent_coin_info}', 'puzzle_hash': f'0x{coin.puzzle_hash}', 'amount': coin.amount}

            self.additions = [dict(coin_to_dict(c), hint=hints.get(c.name())) for c in additions_dict.values()]
            self.removals = [coin_to_dict(c) for c in removals_dict.values()]
            self.spend_bundle = raw_json_spendbundle
            self.added_coins_count = len(additions_dict)
            self.removed_coins_count = len(removals_dict)
            self.fee_per_cost = self.fee / self.cost

            self.added_at = None
            self.removed_at = None
            self.coin_types = None
            self.single_coins_with_all_type = None  # list of internal puzzle
            # form to store coin type (dic with tuple)
        else:
            raise "an spend_bundle_hash + rpc output or a json spendbule + timestamp is needed"


    def __str__(self):
        str = (f"spend_bundle_hash: {self.spend_bundle_hash} | cost: {self.cost} | fee: {self.fee:_} mojo or {self.fee / 1_000_000_000_000} | "
            f"amount added/removed: {self.addition_amount} / {self.removal_amount} | "
            f"added/removed coins: {self.added_coins_count} / {self.removed_coins_count}"
               )
        return str


class MempoolBlock:
    """Transactions that go together in one of the next blocks (SCAN.mempool_blocks)"""

    def __init__(self):
        self.transactions = []
        self.total_cost = 0
        self.spends = 0

    def add_item(self, item):  # SCAN.MempoolTx
        self.transactions.append(item)
        self.total_cost += item.cost
        self.spends += len(item.layered_puzzle_fingerprints)

    def __str__(self):
        return f"n. of transaction {len(self.transactions)}, total cost: {self.total_cost}"

class BundleState:
    """A row of spend_bundles (BUNDLE_COLUMNS)"""

    def __init__(self, row):
        (self.id, bundle_hash, self.first_seen, self.last_seen, self.status, self.block_height, self.fee,
         self.cost, self.aggregated_signature, self.replaced_by, trimmed, keep) = row
        self.spend_bundle_hash = bytes(bundle_hash).hex()
        self.timestamp = self.first_seen  # the screens' name for it
        self.trimmed = bool(trimmed)
        self.keep = bool(keep)


# block state type
class BlockState:

    # height: int
    # infused: bool
    # mempool: bool
    # transaction_block: bool
    # cost: int
    # fullness: float  # redundant
    # signage_point_index: int
    # timestamp: int
    # fee: int
    # transactions: int  # obj: from where amount
    # additions: int  # coin
    # removals: int  # coin
    # rewards: int  # coin
    # pool_receiver: int  # address
    # farmer_receiver: int  # address
    # k-size of the winning plot

    def __init__(self, raw_data, full_init: bool = True):

        # raw data shape:
        ## 0 - header_hash
        ## 1 - prev_hash
        ## 2 - height
        ## 3 - sub_epoch_summary
        ## 4 - is_fully_compactified
        ## 5 - in_main_chain
        ## 6 - block
        ## 7 - block_record

        self.header_hash = "0x" + bytes32(raw_data[0]).hex()
        self.height = raw_data[2]
        self.sub_epoch_summary = raw_data[3]

        if not full_init:
            return None

        block = reconstruct_block_from_bytes(raw_data[6])
        block_record = reconstruct_block_record_from_bytes(raw_data[7])

        # blockrecords:
        self.fees = block_record['fees']
        # self.header_hash = block_record['header_hash']
        self.farmer_puzzle_hash = block_record['farmer_puzzle_hash']
        self.pool_puzzle_hash = block_record['pool_puzzle_hash']
        self.deficit = block_record['deficit']   # what is it? number of block needed to be infused in this slot
        self.overflow = block_record['overflow']   # if the block end in the next slot or sub-slot, i don t remember
        self.prev_transaction_block_height = block_record['prev_transaction_block_height']
        self.reward_claims_incorporated = block_record['reward_claims_incorporated']   # amount, parent_coin_info, puzzle_hash
        self.signage_point_index = block_record['signage_point_index']
        self.required_iters = block_record['required_iters']
        self.sub_slot_iters = block_record['sub_slot_iters']
        self.total_iters = block_record['total_iters']
        self.weight = block_record['weight']
        self.timestamp = block_record['timestamp']

        # block:
        self.farmer_puzzle_hash_b = block['foliage']['foliage_block_data']['farmer_reward_puzzle_hash']
        self.pool_puzzle_hash_b = block['foliage']['foliage_block_data']['pool_target']['puzzle_hash']

        if block['foliage_transaction_block'] is not None:  # only transaction blocks have it
            self.additions_merkle_root = block['foliage_transaction_block']['additions_root']  # merkle root of the coin additions
            self.timestamp_b = block['foliage_transaction_block']['timestamp']
        else:
            self.additions_merkle_root = None
            self.timestamp_b = None

        ## --- reward chain block ---
        rcb = block["reward_chain_block"]

        self.rcb_pos_ss_cc_challenge_hash = rcb["pos_ss_cc_challenge_hash"]
        self.rcb_challenge_chain_sp_signature = rcb["challenge_chain_sp_signature"]
        self.rcb_reward_chain_sp_signature = rcb["reward_chain_sp_signature"]
        self.rcb_height = rcb['height']

        self.n_iteration_challenge_chain = block['reward_chain_block']['challenge_chain_ip_vdf']['number_of_iterations']
        self.is_transaction_block = block['reward_chain_block']['is_transaction_block']
        self.plot_public_key = block['reward_chain_block']['proof_of_space']['plot_public_key']
        self.pool_public_key = block['reward_chain_block']['proof_of_space']['pool_public_key']
        self.proof_of_space_proof = block['reward_chain_block']['proof_of_space']['proof']
        self.proof_of_space_size = block['reward_chain_block']['proof_of_space']['size']
        self.signage_point_index_b = block['reward_chain_block']['signage_point_index']  # redundant
        self.total_iters_b = block['reward_chain_block']['total_iters']  # redundant
        self.weight_b = block['reward_chain_block']['weight']  # redundant
        self.transactions_generator = block['transactions_generator']  # chialisp
        self.transactions_generator_ref_list = block['transactions_generator_ref_list']  # ref to other block if needed
        if block['transactions_info'] is not None:
            self.aggregate_signature = block['transactions_info']['aggregated_signature']
            self.cost = block['transactions_info']['cost']  # total cost
            self.fees_b = block['transactions_info']['fees']
        else:
            self.aggregate_signature = None
            self.cost = None
            self.fees_b = None



        ## --- foliage ---
        #foliage = block["foliage"]

        #self.prev_block_hash = foliage["prev_block_hash"]
        #self.reward_block_hash = foliage["reward_block_hash"]
        #self.foliage_block_data_signature = foliage["foliage_block_data_signature"]
        #self.foliage_tx_block_hash = foliage["foliage_transaction_block_hash"]
        #self.foliage_tx_block_signature = foliage["foliage_transaction_block_signature"]

        ## --- foliage block data ---
        #fbd = foliage["foliage_block_data"]

        #self.extension_data = fbd["extension_data"]
        #self.unfinished_reward_block_hash = fbd["unfinished_reward_block_hash"]

        ## --- transaction block (ONLY if present) ---
        #ftb = block["foliage_transaction_block"]
        #if ftb is not None:
        #    self.additions_merkle_root = ftb["additions_root"]
        #    self.removals_merkle_root = ftb["removals_root"]
        #    self.transactions_merkle_root = ftb["transactions_root"]
        #    self.timestamp_b = ftb["timestamp"]
        #else:
        #    self.additions_merkle_root = None
        #    self.removals_merkle_root = None
        #    self.transactions_merkle_root = None
        #    self.timestamp_b = None

        ## --- reward chain block ---
        #rcb = block["reward_chain_block"]

        #self.pos_ss_cc_challenge_hash = rcb["pos_ss_cc_challenge_hash"]
        #self.challenge_chain_sp_signature = rcb["challenge_chain_sp_signature"]
        #self.reward_chain_sp_signature = rcb["reward_chain_sp_signature"]

        ## challenge chain IP VDF
        #cc_ip_vdf = rcb["challenge_chain_ip_vdf"]
        #self.cc_ip_iters = cc_ip_vdf["number_of_iterations"]
        #self.cc_ip_vdf_output = cc_ip_vdf["output"]["data"]

        ## reward chain IP VDF
        #rc_ip_vdf = rcb["reward_chain_ip_vdf"]
        #self.rc_ip_iters = rc_ip_vdf["number_of_iterations"]
        #self.rc_ip_vdf_output = rc_ip_vdf["output"]["data"]

        ## --- proof of space ---
        #pos = rcb["proof_of_space"]

        #self.pos_challenge = pos["challenge"]
        #self.pool_contract_puzzle_hash = pos["pool_contract_puzzle_hash"]

        ## --- proofs ---
        #self.challenge_chain_ip_proof = block["challenge_chain_ip_proof"]
        #self.challenge_chain_sp_proof = block["challenge_chain_sp_proof"]
        #self.infused_challenge_chain_ip_proof = block["infused_challenge_chain_ip_proof"]
        #self.reward_chain_ip_proof = block["reward_chain_ip_proof"]
        #self.reward_chain_sp_proof = block["reward_chain_sp_proof"]
        #
        ## --- misc ---
        #self.finished_sub_slots = block["finished_sub_slots"]





    def __str__(self):
        return f"Block height: {self.height:,}; sp: {self.signage_point_index}; ts: {self.timestamp} and {self.timestamp_b} ; header: {self.header_hash}"

    def operational_error(self):
        op_error = copy.deepcopy(self)
        op_error.header_hash = '0x0000000000000000000942b19f16b83a316acfa31e067c0b766c4dda034dc37f'
        op_error.height = 675317
        op_error.timestamp = 1616132171
        op_error.preimage = 'bitcoin_hash:0000000000000000000942b19f16b83a316acfa31e067c0b766c4dda034dc37f,bram_message:"Operational error causes Fed payment system to crash" We stand on the shoulders of giants, now let\'s get farming!'
        op_error.genesis_challange = '0xccd5bb71183532bff220ba46c268991a3ff07eb358e8255a65c30a2dce0e5fbb'
        return op_error

    def b_block_to_2d_list(self):
        keys = []
        values = []

        keys.append('bitcoin_hash')
        values.append(self.header_hash)
        keys.append('height')
        values.append(self.height)
        keys.append('timestamp')
        values.append(self.timestamp)
        keys.append('date')
        values.append(timestamp_to_date(self.timestamp))
        keys.append('preimage')
        values.append(self.preimage)
        keys.append('genesis challange')
        values.append(self.genesis_challange)

        return [keys, values]

    def block_state_to_2d_list(self):
        keys = []
        values = []

        keys.append('header_hash')
        values.append(self.header_hash)
        keys.append('height')
        values.append(self.height)
        keys.append('sub_epoch_summary')
        values.append(self.sub_epoch_summary)

        # blockrecords:
        keys.append('fees')
        values.append(self.fees)
        keys.append('farmer_puzzle_hash')
        values.append(self.farmer_puzzle_hash)
        keys.append('pool_puzzle_hash')
        values.append(self.pool_puzzle_hash)
        keys.append('deficit')
        values.append(self.deficit)
        keys.append('overflow')
        values.append(self.overflow)
        keys.append('prev_transaction_block_height')
        values.append(self.prev_transaction_block_height)
        keys.append('reward_claims_incorporated')
        values.append(self.reward_claims_incorporated)
        keys.append('signage_point_index')
        values.append(self.signage_point_index)
        keys.append('required_iters')
        values.append(self.required_iters)
        keys.append('sub_slot_iters')
        values.append(self.sub_slot_iters)
        keys.append('total_iters')
        values.append(self.total_iters)
        keys.append('weight')
        values.append(self.weight)
        keys.append('timestamp')
        values.append(self.timestamp)

        keys.append('date')
        if self.timestamp:
            values.append(timestamp_to_date(self.timestamp))
        else:
            values.append(None)

        # block (the fields that repeat the block record, the _b ones, are not shown):
        keys.append('additions_merkle_root')
        values.append(self.additions_merkle_root)
        keys.append('transactions_generator')
        values.append(self.transactions_generator)
        keys.append('transactions_generator_ref_list')
        values.append(self.transactions_generator_ref_list)
        keys.append('aggregate_signature')
        values.append(self.aggregate_signature)
        keys.append('cost')
        values.append(self.cost)

        # the reward chain block: a section (ELEMENTS.TableSection: its title, its fields as a tree),
        # after a gap
        keys.append(TYPES.TableSection())  # here, not at import: TYPEStiller imports this module
        values.append('')
        keys.append(TYPES.TableSection('reward chain block', tree=True))
        values.append('')
        rcb = [('n_iteration_challenge_chain', self.n_iteration_challenge_chain),
               ('is_transaction_block', self.is_transaction_block),
               ('pos_ss_cc_challenge_hash', self.rcb_pos_ss_cc_challenge_hash),
               ('challenge_chain_sp_signature', self.rcb_challenge_chain_sp_signature),
               ('reward_chain_sp_signature', self.rcb_reward_chain_sp_signature),
               ('plot_public_key', self.plot_public_key),
               ('pool_public_key', self.pool_public_key),
               ('proof_of_space_proof', self.proof_of_space_proof),
               ('proof_of_space_size', self.proof_of_space_size)]
        for key, value in rcb:
            keys.append(key)
            values.append(value)

        return [keys, values]


# VDF chains: blocks on the three VDF chains, from the block records of the node DB
class VdfBlockPoint:
    """A block on the VDF chains. Only the block record is decoded (no full block),
    so many blocks can be loaded fast. Iterations are total iterations (absolute)."""

    def __init__(self, height: int, raw_block_record: bytes):
        br = BlockRecord.from_bytes(raw_block_record)
        self.height = height
        self.is_transaction_block = br.is_transaction_block
        self.signage_point_index = br.signage_point_index
        self.deficit = br.deficit
        self.overflow = br.overflow
        self.is_challenge_block = br.is_challenge_block(DEFAULT_CONSTANTS)  # the infused challenge chain starts here
        self.first_in_sub_slot = br.first_in_sub_slot
        self.sub_slot_iters = br.sub_slot_iters
        self.required_iters = br.required_iters
        self.ip_iters = br.ip_iters(DEFAULT_CONSTANTS)  # infusion point, in its sub-slot
        self.sp_iters = br.sp_iters(DEFAULT_CONSTANTS)  # signage point, in its sub-slot
        self.ip_total_iters = br.total_iters
        self.sp_total_iters = br.sp_total_iters(DEFAULT_CONSTANTS)
        self.ip_sub_slot_start = br.ip_sub_slot_total_iters(DEFAULT_CONSTANTS)
        self.sp_sub_slot_start = br.sp_sub_slot_total_iters(DEFAULT_CONSTANTS)
        self.timestamp = br.timestamp  # only transaction blocks have it, None for the others


class VdfSubSlot:
    """A sub-slot on the VDF chains, with the blocks infused in it."""

    def __init__(self, start: int, sub_slot_iters: int):
        self.start = start
        self.sub_slot_iters = sub_slot_iters
        self.end = start + sub_slot_iters
        self.blocks: list[VdfBlockPoint] = []
        self.deficit_start = None
        self.deficit_end = None
        self.icc_start = None  # where the infused challenge chain starts, None if there is none
        self.icc_into_cc = False  # the infused challenge chain goes into the challenge chain at the end


class VdfClock:
    """Time of the VDF iterations, from the timestamps of the transaction blocks. A timestamp
    is set by the farmer when it makes the block, after the signage point, and it is off by a
    few seconds, so the times come from a line fitted on many blocks."""

    def __init__(self, speed: float, iters0: float, time0: float):
        self.speed = speed  # iterations per second
        self.iters0 = iters0
        self.time0 = time0

    def time_at(self, iters) -> float:
        return self.time0 + (iters - self.iters0) / self.speed

    @staticmethod
    def fit(points, start: int, end: int, min_blocks: int = 6):
        """Fit the transaction blocks of points with the signage point between start and end
        (total iterations). Return a VdfClock, or None if there are too few blocks."""
        xs, ys = [], []
        for p in points:
            if p.timestamp is not None and start <= p.sp_total_iters <= end:
                xs.append(p.sp_total_iters)
                ys.append(p.timestamp)
        if len(xs) < min_blocks:
            return None
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        sxx = sum((x - mx) ** 2 for x in xs)
        sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
        if sxy <= 0:
            return None
        return VdfClock(sxx / sxy, mx, my)


def load_vdf_block_points(conn, start_height: int, end_height: int) -> dict:
    """Load the blocks of the main chain from start_height to end_height (included)"""
    cur = conn.cursor()
    cur.execute("SELECT height, block_record FROM full_blocks "
                "WHERE in_main_chain = 1 AND height >= ? AND height <= ?",
                (start_height, end_height))
    return {height: VdfBlockPoint(height, raw) for height, raw in cur.fetchall()}


def find_previous_vdf_block(conn, before_height: int, kind: str, max_blocks: int = 50_000, chunk: int = 1000):
    """The newest block under before_height that is:
    - kind 'overflow': an overflow block (infused in the sub-slot after the one of its signage point);
    - kind 'long_slot': the first block of a sub-slot when the slot goes on from the previous
      sub-slot (the infused challenge chain started and the deficit did not reach 0, as in
      build_vdf_sub_slots): it carries the end of that sub-slot.
    Look at max_blocks blocks at most. Return its height or None."""
    cur = conn.cursor()
    newer = None  # the block after the one checked, for long_slot
    hi = before_height - 1
    lowest = max(0, before_height - max_blocks)
    while hi >= lowest:
        lo = max(lowest, hi - chunk + 1)
        cur.execute("SELECT height, block_record FROM full_blocks "
                    "WHERE in_main_chain = 1 AND height >= ? AND height <= ? ORDER BY height DESC", (lo, hi))
        for height, raw in cur.fetchall():
            point = VdfBlockPoint(height, raw)
            if kind == 'overflow' and point.overflow:
                return height
            if (kind == 'long_slot' and newer is not None and newer.ip_sub_slot_start > point.ip_sub_slot_start
                    and 0 < point.deficit < DEFAULT_CONSTANTS.MIN_BLOCKS_PER_CHALLENGE_BLOCK):
                return newer.height
            newer = point
        hi = lo - 1
    return None


def build_vdf_sub_slots(points: list[VdfBlockPoint]) -> list[VdfSubSlot]:
    """Group the blocks by the sub-slot of their infusion point, add the empty sub-slots
    between them, and follow the deficit and the infused challenge chain.
    The points must be consecutive blocks, sorted by height. The first sub-slot can
    miss its first blocks, so its deficit and infused challenge chain can be wrong."""
    sub_slots: list[VdfSubSlot] = []
    for point in points:
        if not sub_slots or point.ip_sub_slot_start >= sub_slots[-1].end:
            # empty sub-slots before the new one
            while sub_slots and point.ip_sub_slot_start >= sub_slots[-1].end + sub_slots[-1].sub_slot_iters:
                sub_slots.append(VdfSubSlot(sub_slots[-1].end, sub_slots[-1].sub_slot_iters))
            sub_slots.append(VdfSubSlot(point.ip_sub_slot_start, point.sub_slot_iters))
        sub_slots[-1].blocks.append(point)

    prev = None
    for sub_slot in sub_slots:
        # the infused challenge chain goes on from the previous sub-slot if the deficit did not reach 0
        icc_carried = prev is not None and prev.icc_start is not None and prev.deficit_end != 0
        if icc_carried:
            sub_slot.icc_start = sub_slot.start
            sub_slot.deficit_start = prev.deficit_end
        else:
            sub_slot.deficit_start = DEFAULT_CONSTANTS.MIN_BLOCKS_PER_CHALLENGE_BLOCK
        for block in sub_slot.blocks:
            if block.is_challenge_block and sub_slot.icc_start is None:
                sub_slot.icc_start = block.ip_total_iters
        if sub_slot.blocks:
            sub_slot.deficit_end = sub_slot.blocks[-1].deficit
            if prev is None and sub_slot.icc_start is None and sub_slot.blocks[0].deficit < DEFAULT_CONSTANTS.MIN_BLOCKS_PER_CHALLENGE_BLOCK - 1:
                # first sub-slot loaded: the challenge block is before the first block loaded
                sub_slot.icc_start = sub_slot.start
        else:
            sub_slot.deficit_end = sub_slot.deficit_start
        sub_slot.icc_into_cc = sub_slot.icc_start is not None and sub_slot.deficit_end == 0
        prev = sub_slot

    return sub_slots


def load_block_vdfs(conn, height: int) -> dict:
    """The VDFs of a block, from its full block: for each VDF the total iterations where
    it ends and its number of iterations (it starts at end - iterations).
    'end_of_sub_slots' are the sub-slots finished before the block (their end VDFs)."""
    cur = conn.cursor()
    cur.execute("SELECT block, block_record FROM full_blocks WHERE in_main_chain = 1 AND height = ?", (height,))
    row = cur.fetchone()
    if row is None:
        return None
    block = FullBlock.from_bytes(zstd.decompress(row[0]))
    br = BlockRecord.from_bytes(row[1])
    rcb = block.reward_chain_block
    sp_total_iters = br.sp_total_iters(DEFAULT_CONSTANTS)
    ip_total_iters = br.total_iters

    def vdf(info, end):
        if info is None:
            return None
        return {'end': end, 'iterations': info.number_of_iterations}

    vdfs = {
        'height': height,
        'cc_sp': vdf(rcb.challenge_chain_sp_vdf, sp_total_iters),
        'rc_sp': vdf(rcb.reward_chain_sp_vdf, sp_total_iters),
        'cc_ip': vdf(rcb.challenge_chain_ip_vdf, ip_total_iters),
        'rc_ip': vdf(rcb.reward_chain_ip_vdf, ip_total_iters),
        'icc_ip': vdf(rcb.infused_challenge_chain_ip_vdf, ip_total_iters),
        'end_of_sub_slots': [],
    }

    # the finished sub-slots end where the infusion sub-slot of the block starts, one after the other
    sub_slot_end = br.ip_sub_slot_total_iters(DEFAULT_CONSTANTS) - br.sub_slot_iters * (len(block.finished_sub_slots) - 1)
    for sub_slot in block.finished_sub_slots:
        cc = sub_slot.challenge_chain
        icc = sub_slot.infused_challenge_chain
        vdfs['end_of_sub_slots'].append({
            'end': sub_slot_end,
            'cc': vdf(cc.challenge_chain_end_of_slot_vdf, sub_slot_end),
            'icc': vdf(icc.infused_challenge_chain_end_of_slot_vdf, sub_slot_end) if icc is not None else None,
            'rc': vdf(sub_slot.reward_chain.end_of_slot_vdf, sub_slot_end),
            'icc_into_cc': cc.infused_challenge_chain_sub_slot_hash is not None,
            'deficit': sub_slot.reward_chain.deficit,
        })
        sub_slot_end += br.sub_slot_iters
    return vdfs


NODE_READERS = 8  # threads that read the node DB together: 5 times faster when it is not in memory
NODE_READERS_FROM = 400  # coins: under this one read is enough


def read_node_parts(db_conn, parts: list, read) -> list:
    """read(conn, part) for each part, together, each one in a thread with its own connection to the
    DB of db_conn. The coins of an address are all over the node's file: from the disk each one is a
    wait, and a disk serves many at once. A DB in memory (a test), or one part: here, in turn"""
    path = db_conn.execute("PRAGMA database_list").fetchone()[2]
    if len(parts) < 2 or not path:
        return [read(db_conn, part) for part in parts]

    def one(part):
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=CONF.SQL_TIMEOUT)
        try:
            return read(conn, part)
        finally:
            conn.close()
    with ThreadPoolExecutor(NODE_READERS, thread_name_prefix='node reader') as pool:
        return list(pool.map(one, parts))


def node_parts(rows: list) -> list:
    """The rows (or rowids) in NODE_READERS parts side by side, for read_node_parts"""
    if len(rows) < NODE_READERS_FROM:
        return [rows] if rows else []
    size = -(-len(rows) // NODE_READERS)
    return [rows[i:i + size] for i in range(0, len(rows), size)]


class FetchMaker:
    # TODO: merge first_last_count with the main fetcher...
    # TODO: remove filters from fetch

    @staticmethod
    def get_coin_record_by_name(db_cursor, coin_name):
        """Fetch a coin_record (8 columns) from the blockchain DB by coin_name.
           Returns None if not found.
           Columns: (coin_name, confirmed_index, spent_index, coinbase, puzzle_hash,
                     coin_parent, amount, timestamp)"""
        db_cursor.execute(
            "SELECT coin_name, confirmed_index, spent_index, coinbase, puzzle_hash, "
            "coin_parent, amount, timestamp FROM coin_record WHERE coin_name = ?",
            (coin_name,),
        )
        return db_cursor.fetchone()

    @staticmethod
    def get_coin_hint(db_cursor, coin_name):
        """Fetch the hint for a coin from the hints table.
           Returns the hint bytes32 or None."""
        db_cursor.execute(
            "SELECT hint FROM hints WHERE coin_id = ?",
            (coin_name,),
        )
        row = db_cursor.fetchone()
        return bytes32(row[0]) if row else None

    @staticmethod
    def get_cached_coin_record(cache_cursor, coin_name):
        """Fetch a cached coin_record (15 columns) from the cached_coin_record table by coin_name.
           Returns None if not found.
           Columns: (coin_name, confirmed_index, spent_index, coinbase, puzzle_hash,
                     coin_parent, amount, timestamp, record_type, parent_puzzle_hash,
                     child_count, coin_type, coin_type_metadata, full_memo, hint)"""
        cache_cursor.execute(
            "SELECT coin_name, confirmed_index, spent_index, coinbase, puzzle_hash, coin_parent, "
            "amount, timestamp, record_type, parent_puzzle_hash, child_count, coin_type, "
            "coin_type_metadata, full_memo, hint "
            "FROM cached_coin_record WHERE coin_name = ?",
            (coin_name,),
        )
        return cache_cursor.fetchone()

    @staticmethod
    def cache_coin_record(db_cursor, cache_cursor, coin_record_row, puzzle_hash):
        """One coin of puzzle_hash (a coin_record row: coin_name, confirmed_index, spent_index,
        coinbase, puzzle_hash, coin_parent, amount, timestamp) cached with its details
        (cache_coins_details). The caller commits"""
        FetchMaker.cache_coins_details(db_cursor.connection, cache_cursor.connection, puzzle_hash, [coin_record_row])

    CACHE_COLUMNS = ("coin_name, confirmed_index, spent_index, coinbase, puzzle_hash, "
                     "coin_parent, amount, timestamp")

    @staticmethod
    def cache_coins_basic(cache_conn, rows: list):
        """Phase 1 of a build: the coins of an address as they are in the node (coin_record rows),
        NORMAL, child_count NULL: their details are not there yet (cache_coins_details). A coin
        already complete keeps its details while its spent state is the same. The caller commits"""
        cache_conn.executemany(
            f"INSERT INTO cached_coin_record ({FetchMaker.CACHE_COLUMNS}, record_type) VALUES (?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(coin_name) DO UPDATE SET "
            "child_count = CASE WHEN cached_coin_record.record_type = excluded.record_type "
            "    AND cached_coin_record.spent_index = excluded.spent_index THEN cached_coin_record.child_count END, "
            "spent_index = excluded.spent_index, record_type = excluded.record_type",
            [tuple(row) + (TYPES.CacheCoinRecordType.NORMAL,) for row in rows])

    @staticmethod
    def cache_coins_details(db_conn, cache_conn, puzzle_hash, rows: list):
        """Phase 2 of a build, and the coins of a new block: the coins (coin_record rows) of
        puzzle_hash with what needs other coins of the node, read with joins for all of them at
        once (one query per coin was an hour on a million coins): the parent's puzzle hash, the
        hint, the children (CHILD rows) and the child count. A coin spent with no child gets a
        PHANTOM_SPENT row (its value left through another coin of the bundle), at the time of the
        main chain block of its spend. The caller commits"""
        if not rows:
            return
        parent_puzzle_hash, hints, children = {}, {}, []
        for parents, some_hints, some_children in read_node_parts(db_conn, node_parts(rows), FetchMaker.read_details):
            parent_puzzle_hash.update(parents)
            hints.update(some_hints)
            children += some_children
        child_count = {}
        for child in children:
            child_count[child[5]] = child_count.get(child[5], 0) + 1

        phantoms = [r for r in rows if r[2] > 0 and not child_count.get(r[0])]
        spent_time = {height: block_timestamp(db_conn, height) for height in {r[2] for r in phantoms}}
        cache_conn.executemany(
            f"INSERT OR REPLACE INTO cached_coin_record ({FetchMaker.CACHE_COLUMNS}, record_type, parent_puzzle_hash) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            [(UTILS.calc_coin_id(r[0], puzzle_hash, r[6]), r[2], r[2], 0, bytes(32), r[0], r[6], spent_time[r[2]],
              TYPES.CacheCoinRecordType.PHANTOM_SPENT, puzzle_hash) for r in phantoms])
        cache_conn.executemany(
            f"INSERT INTO cached_coin_record ({FetchMaker.CACHE_COLUMNS}, record_type, parent_puzzle_hash) "
            "VALUES (?,?,?,?,?,?,?,?,?,?) "
            # the coin data never changes, only the spent state does. A child that is also a coin
            # of a followed address stays NORMAL (NORMAL < CHILD)
            "ON CONFLICT(coin_name) DO UPDATE SET spent_index = excluded.spent_index, "
            "record_type = MIN(cached_coin_record.record_type, excluded.record_type)",
            [tuple(child) + (TYPES.CacheCoinRecordType.CHILD, puzzle_hash) for child in children])
        cache_conn.executemany(
            f"INSERT INTO cached_coin_record ({FetchMaker.CACHE_COLUMNS}, record_type, parent_puzzle_hash, "
            "child_count, coin_type, coin_type_metadata, full_memo, hint) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            # the coin data never changes: update the spent state and what a CHILD row lacks,
            # keep coin_type, coin_type_metadata and full_memo already computed
            "ON CONFLICT(coin_name) DO UPDATE SET spent_index = excluded.spent_index, "
            "record_type = excluded.record_type, parent_puzzle_hash = excluded.parent_puzzle_hash, "
            "child_count = excluded.child_count, hint = COALESCE(excluded.hint, cached_coin_record.hint)",
            [tuple(r) + (TYPES.CacheCoinRecordType.NORMAL, None if r[3] else parent_puzzle_hash.get(r[5]),
                         child_count.get(r[0], 0), None, None, None,
                         bytes(hints[r[0]]) if r[0] in hints else None) for r in rows])

    @staticmethod
    def read_details(conn, rows: list) -> tuple:
        """What the node knows of these coins (coin_record rows) in its other rows: (parent, its
        puzzle hash), (coin, hint), the coin_record rows of their children"""
        conn.execute("CREATE TEMP TABLE IF NOT EXISTS t_cache_coins (coin_name BLOB PRIMARY KEY, coin_parent BLOB)")
        conn.execute("DELETE FROM t_cache_coins")
        conn.executemany("INSERT OR IGNORE INTO t_cache_coins VALUES (?, ?)", [(r[0], r[5]) for r in rows])
        parents = conn.execute(
            "SELECT t.coin_parent, p.puzzle_hash FROM t_cache_coins t "
            "JOIN coin_record p ON p.coin_name = t.coin_parent").fetchall()
        hints = conn.execute(
            "SELECT h.coin_id, h.hint FROM t_cache_coins t JOIN hints h ON h.coin_id = t.coin_name").fetchall()
        children = conn.execute(
            f"SELECT {', '.join('ch.' + c for c in FetchMaker.CACHE_COLUMNS.split(', '))} FROM t_cache_coins t "
            "JOIN coin_record ch ON ch.coin_parent = t.coin_name").fetchall()
        conn.execute("DELETE FROM t_cache_coins")
        return parents, hints, children

    FIRST_CHUNK = 500      # coins of the first coins chunk: they are on the screen at once
    COINS_CHUNK = 20_000   # coins of a coins chunk (phase 1)
    DETAILS_CHUNK = 5_000  # coins of a details chunk (phase 2)

    @staticmethod
    def coins_chunk(db_conn, cache_conn, puzzle_hash, below_rowid: int = None):
        """Phase 1 of a build, one chunk: the next COINS_CHUNK coins of the address, newest first
           (the node's rowid follows the height), as they are (cache_coins_basic). Returns (coins,
           rowid to go on below), None for the rowid when there is nothing left"""
        size = min(FetchMaker.FIRST_CHUNK, FetchMaker.COINS_CHUNK) if below_rowid is None else FetchMaker.COINS_CHUNK
        rowids = [row[0] for row in db_conn.execute(  # from the index alone: fast also from the disk
            "SELECT rowid FROM coin_record INDEXED BY coin_puzzle_hash WHERE puzzle_hash = ? AND rowid < ? "
            "ORDER BY rowid DESC LIMIT ?",
            (puzzle_hash, below_rowid if below_rowid is not None else 2**63 - 1, size))]

        def read(conn, part):
            return conn.execute(
                f"SELECT rowid, {FetchMaker.CACHE_COLUMNS} FROM coin_record INDEXED BY coin_puzzle_hash "
                "WHERE puzzle_hash = ? AND rowid BETWEEN ? AND ? ORDER BY rowid DESC",
                (puzzle_hash, part[-1], part[0])).fetchall()
        rows = [row for part in read_node_parts(db_conn, node_parts(rowids), read) for row in part]
        if not rows:
            return 0, None
        FetchMaker.cache_coins_basic(cache_conn, [row[1:] for row in rows])
        cache_conn.commit()
        return len(rows), rows[-1][0]

    @staticmethod
    def details_chunk(db_conn, cache_conn, puzzle_hash, from_height: int = None):
        """Phase 2 of a build, one chunk: the details of the next DETAILS_CHUNK coins without them,
           newest first (cache_coins_details), from from_height down: the ones above are done, they are
           not looked at again. Returns (coins done, height to go on from); 0 coins: there are none left"""
        rows = cache_conn.execute(
            f"SELECT {FetchMaker.CACHE_COLUMNS} FROM cached_coin_record WHERE puzzle_hash = ? "
            f"AND record_type = {TYPES.CacheCoinRecordType.NORMAL} AND child_count IS NULL "
            "AND confirmed_index <= ? ORDER BY confirmed_index DESC LIMIT ?",
            (puzzle_hash, 2**62 if from_height is None else from_height, FetchMaker.DETAILS_CHUNK)).fetchall()
        if not rows and from_height is not None:  # one above, missed: a block came meanwhile
            return FetchMaker.details_chunk(db_conn, cache_conn, puzzle_hash)
        FetchMaker.cache_coins_details(db_conn, cache_conn, puzzle_hash, rows)
        cache_conn.commit()
        return len(rows), rows[-1][1] if rows else None

    @staticmethod
    def cache_fetcher(db_conn, cache_conn, puzzle_hash):
        """A whole build in one go: the chunks the CacheUpdater queue runs one at a time, in a loop
           (the coins, their details, the children read again). The tests and a one-shot build"""
        below = None
        while True:
            _, below = FetchMaker.coins_chunk(db_conn, cache_conn, puzzle_hash, below)
            if below is None:
                break
        done, height = FetchMaker.details_chunk(db_conn, cache_conn, puzzle_hash)
        while done:
            done, height = FetchMaker.details_chunk(db_conn, cache_conn, puzzle_hash, height)
        rescan_children(db_conn, cache_conn, puzzle_hash)
        # find puzz hash of coin_id_parent
        # secondary
        # find hinted
        pass

    @staticmethod
    def cache_sync_range(db_conn, cache_conn, followed: set, from_height: int, to_height: int):
        """Update the cache of all the followed puzzle hashes for the blocks in (from_height, to_height].
           Reads only the coins created or spent in the range, whatever the size of the addresses.
           Returns {puzzle_hash: [balance, total_coin_count, unspent_coin_count]} with the changes
           of the followed puzzle hashes touched in the range."""
        cols = ("coin_name, confirmed_index, spent_index, coinbase, puzzle_hash, "
                "coin_parent, amount, timestamp")
        db_cursor = db_conn.cursor()
        cache_cursor = cache_conn.cursor()

        created = db_conn.execute(
            f"SELECT {cols} FROM coin_record INDEXED BY coin_confirmed_index "
            "WHERE confirmed_index > ? AND confirmed_index <= ?", (from_height, to_height)).fetchall()
        spent = db_conn.execute(
            f"SELECT {cols} FROM coin_record INDEXED BY coin_spent_index "
            "WHERE spent_index > ? AND spent_index <= ?", (from_height, to_height)).fetchall()

        # a coin created and spent in the range is in both lists, keep it once
        touched = {row[0]: row for row in created}
        touched.update((row[0], row) for row in spent)

        deltas = {}
        # inbound coins. When the coin is spent, cache_coins_details also caches its children
        # (the outbound CHILD rows) or the phantom row, so the outbound side needs nothing else:
        # a child is always created in the same block where its parent is spent
        by_address = {}
        for row in touched.values():
            if row[4] in followed:
                by_address.setdefault(row[4], []).append(row)
        for puzzle_hash, rows in by_address.items():
            FetchMaker.cache_coins_details(db_conn, cache_conn, puzzle_hash, rows)
        for row in touched.values():
            puzzle_hash = row[4]
            if puzzle_hash not in followed:
                continue

            # the row is the current state of the node, which can be ahead of to_height:
            # count only what happened inside the range
            is_created = from_height < row[1] <= to_height
            is_spent = from_height < row[2] <= to_height
            delta = deltas.setdefault(puzzle_hash, [0, 0, 0])
            delta[0] += int_from_bytes(row[6]) * (is_created - is_spent)
            delta[1] += is_created
            delta[2] += is_created - is_spent

        # spends of outbound children sent to puzzle hashes we don't follow (primary key lookups)
        cache_cursor.executemany(
            "UPDATE cached_coin_record SET spent_index = ? "
            f"WHERE coin_name = ? AND record_type = {TYPES.CacheCoinRecordType.CHILD}",
            [(row[2], row[0]) for row in spent if row[4] not in followed])

        return deltas

    MEMO_CHUNK_COINS = 2000  # coins of a memo chunk (whole heights: a few more)

    @staticmethod
    def memo_chunk(db_conn, cache_conn, puzzle_hash, above: int, below: int = None):
        """One chunk of the memos of an address, newest first: its coins without a memo created
           in (above, below), whole heights. Each coin's memos are in the CREATE_COIN of its
           parent's spend (memos_from_spend): the spends from the node DB (block_spends, a block
           read once), the node RPC when a block can not be read. Returns (coins, next below),
           next below None when there is nothing left; a coin whose memos are not found keeps
           full_memo NULL and the next chunk goes below it"""
        query = ("SELECT coin_name, confirmed_index, coin_parent, puzzle_hash, amount FROM cached_coin_record "
                 "WHERE puzzle_hash = ? AND coinbase = 0 AND full_memo IS NULL AND confirmed_index > ? "
                 f"{'AND confirmed_index < ?' if below is not None else ''} ")
        args = (puzzle_hash, above) + ((below,) if below is not None else ())
        coins = cache_conn.execute(query + "ORDER BY confirmed_index DESC LIMIT ?",
                                   args + (FetchMaker.MEMO_CHUNK_COINS,)).fetchall()
        if not coins:
            return 0, None
        lowest = coins[-1][1]  # its other coins too: the next chunk starts below this height
        seen = {c[0] for c in coins}
        coins += [c for c in cache_conn.execute(
            "SELECT coin_name, confirmed_index, coin_parent, puzzle_hash, amount FROM cached_coin_record "
            "WHERE puzzle_hash = ? AND coinbase = 0 AND full_memo IS NULL AND confirmed_index = ?",
            (puzzle_hash, lowest)).fetchall() if c[0] not in seen]

        coins_by_parent = {}
        for coin in coins:
            coins_by_parent.setdefault(bytes(coin[2]), []).append(coin)
        updates, spends_height, spends = [], None, None
        for parent, children in coins_by_parent.items():
            spent_height = children[0][1]  # a child is created where its parent is spent
            if spent_height != spends_height:
                spends_height = spent_height
                try:
                    spends = block_spends(db_conn, spent_height)
                except Exception as e:
                    logging(debug_logger, "DEBUG", f"MEMO FETCHER block {spent_height} not read: {e}")
                    spends = None
            found = None
            spend = spends.get(parent) if spends else None
            if spend is not None:
                try:
                    found = memos_from_spend(PyProgram.from_bytes(bytes(spend.puzzle_reveal)),
                                             PyProgram.from_bytes(bytes(spend.solution)), children)
                except Exception as e:
                    logging(debug_logger, "DEBUG", f"MEMO FETCHER spend of {parent.hex()} not run: {e}")
            if found is None:  # the node, as before
                found = FetchMaker.memos_of_children(parent, spent_height, children)
            updates += found or []
        cache_conn.executemany("UPDATE cached_coin_record SET full_memo = ? WHERE coin_name = ?", updates)
        cache_conn.commit()
        return len(coins), lowest

    @staticmethod
    def memo_fetcher(cache_conn, puzzle_hash):
        """The memos of the coins of an address created after cached_memo_progress (the height
           up to which every coin was tried), saved in full_memo (memos_to_json), newest first,
           chunk by chunk (memo_chunk). The progress moves when the pass ends: a pass stopped
           halfway starts again from the newest coins without a memo"""
        row = cache_conn.execute("SELECT last_confirmed_index FROM cached_memo_progress WHERE puzzle_hash = ?",
                                 (puzzle_hash,)).fetchone()
        above = row[0] if row else 0
        newest = cache_conn.execute("SELECT MAX(confirmed_index) FROM cached_coin_record WHERE puzzle_hash = ?",
                                    (puzzle_hash,)).fetchone()[0]
        if newest is None or newest <= above:
            return
        db_conn = get_connection(CONF.DB_BLOCKCHAIN_RO)
        try:
            below = None
            while True:
                _, below = FetchMaker.memo_chunk(db_conn, cache_conn, puzzle_hash, above, below)
                if below is None:
                    break
        finally:
            db_conn.close()
        set_memo_progress(cache_conn, puzzle_hash, newest)

    @staticmethod
    def memos_of_children(parent: bytes, spent_height: int, children: list):
        """Through the node (when the block can not be read from its DB): [(full_memo, coin name)] of the children (rows: coin_name, confirmed_index, coin_parent,
           puzzle_hash, amount) from the CREATE_COIN of their parent's spend; None when the spend
           can not be read or run"""
        out = None
        for _ in range(3):
            try:
                out = RPC.call_rpc_node('get_puzzle_and_solution', coin_id=parent.hex(), height=spent_height)
                break
            except Exception as e:
                logging(debug_logger, "DEBUG", f"MEMO FETCHER node call failed for {parent.hex()}: {e}")
                time.sleep(1)
        if not out:
            return None
        try:
            puzzle = PyProgram.fromhex(out['puzzle_reveal'].removeprefix('0x'))
            solution = PyProgram.fromhex(out['solution'].removeprefix('0x'))
            return memos_from_spend(puzzle, solution, children)
        except Exception as e:
            logging(debug_logger, "DEBUG", f"MEMO FETCHER spend of {parent.hex()} not run: {e}")
            return None

    @staticmethod
    def CACHE_puzzle_hash_fetcher(puzzle_hash: bytes, sorting_column: str,
                                  start_height: uint32 = uint32(0),
                                  end_height: uint32 = uint32((2**32) - 1),
                                  remove_spent_coins: bool = False,
                                  remove_self_transactions: bool = False,
                                  order='DESC',
                                  first_last_count: bool = False):
        """ inbound cached fetcher"""

        base_query = (

            f" WITH main_coins AS ( "
            f"     SELECT coin_name, confirmed_index, spent_index, coinbase, puzzle_hash, "
            f"            coin_parent, amount, timestamp, record_type, parent_puzzle_hash "
            f"     FROM cached_coin_record INDEXED BY idx_cache_inbound "
            f"     WHERE puzzle_hash = ? "
            f"       AND confirmed_index >= ? "
            f"       AND confirmed_index < ? "
            f"       {'AND spent_index <= 0' if remove_spent_coins else ''} "
            f"       {'AND is_self = 0' if remove_self_transactions else ''} "
            f" ) "  # use the comma only if there is another statement for the CTE, otherwise do not place it
        )

        selection_query = (
            f"SELECT coin_name, confirmed_index, spent_index, coinbase, puzzle_hash, "
            f"       coin_parent, amount, timestamp, record_type, parent_puzzle_hash "
            f"FROM main_coins "
            f"ORDER BY {sorting_column} {order} "
        )

        logging(debug_logger, "DEBUG", f"LOAD query {base_query} ")

        if first_last_count:
            def fetch(conn):
                flc_base_query = f"{base_query}, filtered AS ( {selection_query} ) "

                # count on main_coins, without the ORDER BY of filtered, so it can be read from the index only
                count_query = base_query + "SELECT COUNT(*) FROM main_coins "

                with conn:
                    cursor = conn.execute(count_query,
                                          (puzzle_hash, start_height, end_height))
                    item_count = cursor.fetchall()[0][0]

                # first last items
                flc_selection_query = (
                    f"SELECT * FROM (SELECT * FROM filtered ORDER BY {sorting_column} ASC LIMIT 1 ) "
                    f" UNION ALL "
                    f"SELECT * FROM (SELECT * FROM filtered ORDER BY {sorting_column} DESC LIMIT 1 ); "
                )

                first_last_query = flc_base_query + flc_selection_query

                with conn:
                    cursor = conn.execute(first_last_query,
                                          (puzzle_hash, start_height, end_height))
                    items = cursor.fetchall()

                coin_record_list = []

                #logging(debug_logger, "DEBUG", f"DB TIMO CACHE SLOW lenght {len(items[1])} ")
                for i in items:
                    coin_record_list.append(TYPES.CoinRecordRoto(i))

                if item_count > 0:
                    if len(coin_record_list) >= 2:
                        return item_count, coin_record_list[0], coin_record_list[1]
                    else:
                        return item_count, None, None
                else:
                    return 0, None, None
            return fetch
        else:
            def fetch(conn, start, count):

                limit_offset_query = "LIMIT ? OFFSET ? "
                query = base_query + selection_query + limit_offset_query

                # debug sql
                #query = f" EXPLAIN QUERY PLAN " + query
                #query_exp = "EXPLAIN QUERY PLAN " + query
                #with conn:
                #    cursor = conn.execute(query_exp,
                #                          (puzzle_hash, start_height, end_height, count, start))
                #    items = cursor.fetchall()


                with conn:
                    cursor = conn.execute(query,
                                          (puzzle_hash, start_height, end_height, count, start))
                    items = cursor.fetchall()

                coin_record_list = []
                for i in items:
                    coin_record_list.append(TYPES.CoinRecordRoto(i))

                return coin_record_list

            return fetch

    @staticmethod
    def CACHE_puzzle_hash_outbound_fetcher(puzzle_hash: bytes, sorting_column: str,
                                           start_height: uint32 = uint32(0),
                                           end_height: uint32 = uint32((2**32) - 1),
                                           remove_spent_coins: bool = False,
                                           remove_self_transactions: bool = False,
                                           show_phantom_coin_outputs: bool = False,
                                           order: str = 'DESC',
                                           first_last_count: bool = False):
        """ outbound cached fetcher"""
        ### add coin spent with no child?

        base_query = (
            f" WITH main_coins AS ( "
            f"     SELECT coin_name, confirmed_index, spent_index, coinbase, puzzle_hash, "
            f"            coin_parent, amount, timestamp, record_type, parent_puzzle_hash "
            f"     FROM cached_coin_record INDEXED BY idx_cache_outbound "
            f"     WHERE parent_puzzle_hash = ? "
            f"       AND confirmed_index >= ? "
            f"       AND confirmed_index < ? "
            f"       {'AND spent_index <= 0' if remove_spent_coins else ''} "
            f"       {'AND is_self = 0' if remove_self_transactions else ''} "
            f"       {'' if show_phantom_coin_outputs else 'AND record_type != 2'} "  # 2 are sibling input coins
            f" ) "  # use the comma only if there is another statement for the CTE, otherwise do not place it
        )

        selection_query = (
            f"SELECT coin_name, confirmed_index, spent_index, coinbase, puzzle_hash, "
            f"       coin_parent, amount, timestamp, record_type, parent_puzzle_hash "
            f"FROM main_coins "
            f"ORDER BY {sorting_column} {order} "
        )

        if first_last_count:

            def fetch(conn):

                flc_base_query = f"{base_query}, filtered AS ( {selection_query} ) "

                # count on main_coins, without the ORDER BY of filtered, so it can be read from the index only
                count_query = base_query + "SELECT COUNT(*) FROM main_coins "


                with conn:
                    cursor = conn.execute(count_query,
                                          (puzzle_hash, start_height, end_height))
                    item_count = cursor.fetchall()[0][0]

                # first last items
                flc_selection_query = (
                    f"SELECT * FROM (SELECT * FROM filtered ORDER BY {sorting_column} ASC LIMIT 1 ) "
                    f" UNION ALL "
                    f"SELECT * FROM (SELECT * FROM filtered ORDER BY {sorting_column} DESC LIMIT 1 ); "
                )

                first_last_query = flc_base_query + flc_selection_query

                with conn:
                    cursor = conn.execute(first_last_query,
                                          (puzzle_hash, start_height, end_height))
                    items = cursor.fetchall()

                coin_record_list = []
                for i in items:
                    coin_record_list.append(TYPES.CoinRecordRoto(i))

                if item_count > 0:
                    if len(coin_record_list) >= 2:
                        return item_count, coin_record_list[0], coin_record_list[1]
                    else:
                        return item_count, None, None
                else:
                    return 0, None, None

        else:
            def fetch(conn, start, count):

                limit_offset_query = "LIMIT ? OFFSET ? "
                query = base_query + selection_query + limit_offset_query

                # DEBUG SQL
                #query = f" EXPLAIN QUERY PLAN " + query
                #query_exp = "EXPLAIN QUERY PLAN " + query
                #with conn:
                #    cursor = conn.execute(query_exp,
                #                          (puzzle_hash, start_height, end_height, count, start))
                #    items = cursor.fetchall()

                with conn:
                    cursor = conn.execute(query,
                                          (puzzle_hash, start_height, end_height, count, start))
                    items = cursor.fetchall()

                coin_record_list = []
                for i in items:
                    coin_record_list.append(TYPES.CoinRecordRoto(i))

                return coin_record_list

        return fetch

    @staticmethod
    def CACHE_one_spent_coin(conn, puzzle_hash: bytes):
        """Any spent coin of the puzzle hash, or None. All the coins with the same puzzle hash
           have the same puzzle, so any spent coin is enough to get the puzzle reveal."""
        row = conn.execute(
            "SELECT coin_name, confirmed_index, spent_index, coinbase, puzzle_hash, "
            "       coin_parent, amount, timestamp, record_type, parent_puzzle_hash "
            "FROM cached_coin_record INDEXED BY idx_cache_inbound "
            "WHERE puzzle_hash = ? AND spent_index > 0 "
            "LIMIT 1",
            (puzzle_hash,)).fetchone()
        return TYPES.CoinRecordRoto(row) if row else None

    @staticmethod
    def puzzle_hash_base_cte(remove_spent_coins: bool,
                             remove_self_transactions: bool) -> str:

        main_coins = (
            f" WITH main_coins AS ( "
            f"     SELECT coin_name, confirmed_index, spent_index, coinbase, puzzle_hash, "
            f"            coin_parent, amount, timestamp "
            f"     FROM coin_record INDEXED BY coin_puzzle_hash "
            f"     WHERE puzzle_hash = ? "
            f"       AND confirmed_index >= ? "
            f"       AND confirmed_index < ? "
            f"       {'AND spent_index <= 0' if remove_spent_coins else ''} "
            f" ), "
        )
        where = "WHERE COALESCE(cr.puzzle_hash, '') != ?1" if remove_self_transactions else ""
        filtered = (
            f"filtered AS ( "
            f"    SELECT mc.*, 0 AS record_type, cr.puzzle_hash AS parent_puzzle_hash "
            f"    FROM main_coins mc "
            f"    LEFT JOIN coin_record cr "
            f"      ON mc.coin_parent = cr.coin_name "
            f"    {where} "
            f") "
        )

        return f"{main_coins} {filtered}"

    @staticmethod
    def puzzle_hash_fetcher(puzzle_hash: bytes, sorting_column: str,
                            start_height: uint32 = uint32(0),
                            end_height: uint32 = uint32((2**32) - 1),
                            remove_spent_coins: bool = False,
                            remove_self_transactions: bool = False,
                            order='DESC'):
        """ inbound fetcher the does not use cache """

        def fetch(conn, start, count):

            timo = UTILS.Timer()
            timo.start()
            timo.clocking('init')
            base_query = FetchMaker.puzzle_hash_base_cte(remove_spent_coins, remove_self_transactions)

            selection_query = (
                f"SELECT coin_name, confirmed_index, spent_index, coinbase, puzzle_hash, "
                f"       coin_parent, amount, timestamp, record_type, parent_puzzle_hash "
                f"FROM filtered "
                f"ORDER BY {sorting_column} {order} "
                f"LIMIT ? OFFSET ? "
            )

            query = base_query + selection_query

            # debug sql
            # query = f" EXPLAIN QUERY PLAN " + query
            with conn:
                cursor = conn.execute(query,
                                      (puzzle_hash, start_height, end_height, count, start))
                items = cursor.fetchall()

            coin_record_list = []
            for i in items:
                coin_record_list.append(TYPES.CoinRecordRoto(i))

            timo.clocking('end')
            timo.end()
            timo_s = f"{timo}"
            timo_ss = timo_s.split('\n')
            logging(debug_logger, "DEBUG", "DB TIMO SLOW fetch: ")
            for n, i in enumerate(timo_ss):
                logging(debug_logger, "DEBUG", f"DB TIMO SLOWWW i{n}-{i}")


            return coin_record_list

        return fetch

    # TODO: the preview should be light, it is only a quick look at the last coins before opening
    # the address viewer. Rowid windows, filters and progress make it heavier than needed, simplify it.
    @staticmethod
    def puzzle_hash_preview(conn, puzzle_hash: bytes, count: int = 100,
                            start_height: uint32 = uint32(0),
                            end_height: uint32 = uint32((2**32) - 1),
                            remove_spent_coins: bool = False,
                            remove_self_transactions: bool = False,
                            window_size: int = 5000,
                            progress: Callable = None,
                            stop: Callable = None):
        """Last `count` coins of a puzzle hash, newest first, from the chia db.
           The chia db inserts the coins block by block, so the rowid follows the confirmed height,
           and the coin_puzzle_hash index (puzzle_hash, rowid) can be walked backward without sorting
           all the coins of the puzzle hash. The scan goes in windows of `window_size` index entries,
           after each window `progress(height)` is called with the height reached.
           `stop()` returning True ends the scan (e.g. a new search started), and None is returned."""

        # rowid bounds of the height range, so the scan jump directly to it
        low_rowid = 0
        if start_height > 0:
            row = conn.execute(
                "SELECT rowid FROM coin_record INDEXED BY coin_confirmed_index "
                "WHERE confirmed_index >= ? ORDER BY confirmed_index ASC, rowid ASC LIMIT 1",
                (start_height,)).fetchone()
            if row is None:
                return []
            low_rowid = row[0]
        high_rowid = 2**63 - 1
        if end_height < 2**32 - 1:
            row = conn.execute(
                "SELECT rowid FROM coin_record INDEXED BY coin_confirmed_index "
                "WHERE confirmed_index < ? ORDER BY confirmed_index DESC, rowid DESC LIMIT 1",
                (end_height,)).fetchone()
            if row is None:
                return []
            high_rowid = row[0]

        # the confirmed_index condition stay as the real filter, the rowid only bounds the scan
        main_coins = (
            "SELECT rowid AS rid, coin_name, confirmed_index, spent_index, coinbase, puzzle_hash, "
            "       coin_parent, amount, timestamp "
            "FROM coin_record INDEXED BY coin_puzzle_hash "
            "WHERE puzzle_hash = ?1 AND rowid BETWEEN ?2 AND ?3 "
            "  AND confirmed_index >= ?4 AND confirmed_index < ?5 "
            f" {'AND spent_index <= 0' if remove_spent_coins else ''} "
            "ORDER BY rowid DESC "
        )
        if remove_self_transactions:
            # the parent is needed to filter, join the whole window
            query = (
                f"SELECT mc.coin_name, mc.confirmed_index, mc.spent_index, mc.coinbase, mc.puzzle_hash, "
                f"       mc.coin_parent, mc.amount, mc.timestamp, 0 AS record_type, cr.puzzle_hash AS parent_puzzle_hash "
                f"FROM ({main_coins}) mc "
                f"LEFT JOIN coin_record cr ON mc.coin_parent = cr.coin_name "
                f"WHERE COALESCE(cr.puzzle_hash, '') != ?1 "
                f"ORDER BY mc.rid DESC LIMIT ?6"
            )
        else:
            # join only the coins kept
            query = (
                f"SELECT mc.coin_name, mc.confirmed_index, mc.spent_index, mc.coinbase, mc.puzzle_hash, "
                f"       mc.coin_parent, mc.amount, mc.timestamp, 0 AS record_type, cr.puzzle_hash AS parent_puzzle_hash "
                f"FROM ({main_coins} LIMIT ?6) mc "
                f"LEFT JOIN coin_record cr ON mc.coin_parent = cr.coin_name "
                f"ORDER BY mc.rid DESC"
            )

        items = []
        cursor_rowid = high_rowid
        while len(items) < count and cursor_rowid >= low_rowid:
            if stop and stop():
                return None

            # lower rowid of the next window, reading only the index
            row = conn.execute(
                "SELECT rowid, confirmed_index FROM coin_record INDEXED BY coin_puzzle_hash "
                "WHERE puzzle_hash = ? AND rowid BETWEEN ? AND ? "
                "ORDER BY rowid DESC LIMIT 1 OFFSET ?",
                (puzzle_hash, low_rowid, cursor_rowid, window_size - 1)).fetchone()
            if row is None:
                window_low_rowid = low_rowid
                window_height = start_height
            else:
                window_low_rowid, window_height = row

            items += conn.execute(query, (puzzle_hash, window_low_rowid, cursor_rowid, start_height,
                                          end_height, count - len(items))).fetchall()
            cursor_rowid = window_low_rowid - 1

            if progress:
                progress(window_height)

        coin_record_list = [TYPES.CoinRecordRoto(i) for i in items]
        coin_record_list.sort(key=lambda cr: cr.confirmed_block_index, reverse=True)
        return coin_record_list


    @staticmethod
    def puzzle_hash_first_last_count_fetcher(
            puzzle_hash: bytes, sorting_column: str, start_height: uint32 = uint32(0),
            end_height: uint32 = uint32((2**32) - 1), remove_spent_coins: bool = True,
            remove_self_transactions: bool = False, order: str = "DESC"):
        """ inbound first last count fetcher the does not use cache """
        # TODO: use the order to invert first last

        def fetch(conn):

            base_query = FetchMaker.puzzle_hash_base_cte(remove_spent_coins, remove_self_transactions)

            # count
            selection_query = (
                f"SELECT COUNT(*) "
                f"FROM filtered "
            )
            count_query = base_query + selection_query

            with conn:
                cursor = conn.execute(count_query,
                                      (puzzle_hash, start_height, end_height))
                item_count = cursor.fetchall()[0][0]

            # first last items
            selection_query = (
                f"SELECT * FROM (SELECT * FROM filtered ORDER BY {sorting_column} ASC LIMIT 1 ) "
                f" UNION ALL "
                f"SELECT * FROM (SELECT * FROM filtered ORDER BY {sorting_column} DESC LIMIT 1 ); "
            )

            first_last_query = base_query + selection_query

            with conn:
                cursor = conn.execute(first_last_query,
                                      (puzzle_hash, start_height, end_height))
                items = cursor.fetchall()

            coin_record_list = []
            for i in items:
                coin_record_list.append(TYPES.CoinRecordRoto(i))

            if item_count > 0:
                if len(coin_record_list) >= 2:
                    return item_count, coin_record_list[0], coin_record_list[1]
                else:
                    return item_count, None, None
            else:
                return 0, None, None

        return fetch

    @staticmethod
    def get_total_amount_and_count_from_puzzle_hash(path: str, puzzle_hash: bytes):
        """Not a fetcher"""
        query_total_coin = "SELECT COUNT(*) FROM coin_record WHERE puzzle_hash = ? ;"
        query_max_block_height = "SELECT max(height) FROM full_blocks WHERE in_main_chain = 1;"

        conn = sqlite3.connect(path, uri=True, timeout=SQL_TIMEOUT)

        timo = UTILS.Timer()
        timo.start()
        timo.clocking('init')

        with conn:
            first, last = conn.execute("SELECT MIN(rowid), MAX(rowid) FROM coin_record WHERE puzzle_hash = ?",
                                       (puzzle_hash,)).fetchone()
            balance = unspent_coin_count = 0
            if first is not None:
                step = max(1, -(-(last + 1 - first) // (NODE_READERS * 4)))  # more parts than threads: some have most coins

                def read(part_conn, start):
                    amounts = part_conn.execute(
                        "SELECT amount FROM coin_record INDEXED BY coin_puzzle_hash WHERE puzzle_hash = ? "
                        "AND rowid >= ? AND rowid < ? AND spent_index <= 0", (puzzle_hash, start, start + step)).fetchall()
                    return len(amounts), sum(int_from_bytes(a[0]) for a in amounts)
                for count, amount in read_node_parts(conn, list(range(first, last + 1, step)), read):
                    unspent_coin_count += count
                    balance += amount
            timo.clocking('amount')

            cursor = conn.execute(query_total_coin, (puzzle_hash,))
            items = cursor.fetchall()
            total_coin_count = items[0][0]
            timo.clocking('total items count')

            cursor = conn.execute(query_max_block_height)
            peak_height = cursor.fetchone()[0]

        return balance, unspent_coin_count, total_coin_count, peak_height

    @staticmethod
    def get_hinted_groups(path: str, hint: bytes) -> list:
        """The puzzle hashes of the coins hinted to an address (a CAT, an NFT...): one dict per
           puzzle hash, the most recent first, with its counts and the coins to classify it.
           Not its own coins: a wallet hints also the XCH it sends to itself.
           Not a fetcher: read from the node DB with its hint index, fast also with thousands
           of hinted coins"""
        query = ("SELECT cr.puzzle_hash, cr.coin_name, cr.coin_parent, cr.confirmed_index, "
                 "cr.spent_index, cr.amount FROM coin_record cr "
                 "JOIN hints h ON cr.coin_name = h.coin_id WHERE h.hint = ? AND cr.puzzle_hash != h.hint")
        conn = sqlite3.connect(path, uri=True, timeout=SQL_TIMEOUT)
        try:
            rows = conn.execute(query, (bytes(hint),)).fetchall()
            groups = FetchMaker._group_hinted_rows(rows)
            # none of its hinted coins is spent: another coin of the same puzzle hash shows its
            # puzzle too (the mirrors of every DataLayer store share one)
            for g in groups:
                if g['spent_coin'] is None:
                    spent = conn.execute("SELECT coin_name, spent_index FROM coin_record WHERE puzzle_hash = ? "
                                         "AND spent_index > 0 LIMIT 1", (g['puzzle_hash'],)).fetchone()
                    if spent is not None:
                        g['spent_coin'] = (bytes(spent[0]), spent[1])
        finally:
            conn.close()
        return groups

    @staticmethod
    def _group_hinted_rows(rows: list) -> list:
        """The rows of get_hinted_groups, a dict per puzzle hash"""
        groups = {}
        for puzzle_hash, coin_name, coin_parent, confirmed_index, spent_index, amount in rows:
            puzzle_hash = bytes(puzzle_hash)
            g = groups.setdefault(puzzle_hash, {
                'puzzle_hash': puzzle_hash, 'coins': 0, 'unspent': 0, 'unspent_amount': 0,
                'last_height': 0, 'coin': None, 'spent_coin': None})
            g['coins'] += 1
            g['last_height'] = max(g['last_height'], confirmed_index, spent_index)
            if spent_index <= 0:
                g['unspent'] += 1
                g['unspent_amount'] += int_from_bytes(amount)
            # to classify it: a spent coin shows the puzzle of the puzzle hash itself, else the
            # parent of a coin (the same kind of coin, a CAT or the NFT before)
            if spent_index > 0 and g['spent_coin'] is None:
                g['spent_coin'] = (bytes(coin_name), spent_index)
            if g['coin'] is None or confirmed_index > g['coin'][1]:
                g['coin'] = (bytes(coin_parent), confirmed_index)
        return sorted(groups.values(), key=lambda g: -g['last_height'])

    @staticmethod
    def get_singleton_lineage(path: str, launcher_id: bytes, known: list = None, hints: bool = True,
                              max_steps: int = 1_000_000):
        """The lineage of a singleton (an NFT, a DID...): its coins from the launcher coin to its
           current coin, the child with an odd amount at each spend (one lookup by parent, indexed,
           per spend). A list of dicts, the launcher first, each with coin_name, puzzle_hash,
           coin_parent, confirmed_index, spent_index, amount, timestamp and, with hints, hint (its
           first hint: who holds an NFT or a DID). None when launcher_id is not a coin of the
           launcher puzzle. known: the list of a previous call, only what came after it is read
           (its last coin again: it can have been spent since). Not a fetcher"""
        columns = "coin_name, confirmed_index, spent_index, puzzle_hash, coin_parent, amount, timestamp"
        conn = sqlite3.connect(path, uri=True, timeout=SQL_TIMEOUT)
        try:
            start = bytes(known[-1]['coin_name']) if known else bytes(launcher_id)
            row = conn.execute(f"SELECT {columns} FROM coin_record WHERE coin_name = ?", (start,)).fetchone()
            if row is None or not known and bytes(row[3]) != bytes(SINGLETON_LAUNCHER_PUZZLE_HASH):
                return None
            rows = [row]
            for _ in range(max_steps):
                if rows[-1][2] <= 0:  # unspent: no child yet
                    break
                children = conn.execute(f"SELECT {columns} FROM coin_record WHERE coin_parent = ?",
                                        (bytes(rows[-1][0]),)).fetchall()
                child = next((c for c in children if int_from_bytes(c[5]) % 2 == 1), None)
                if child is None:  # melted
                    break
                rows.append(child)

            coins = list(known[:-1]) if known else []
            for c in rows:
                coin = {'coin_name': bytes(c[0]), 'confirmed_index': c[1], 'spent_index': c[2],
                        'puzzle_hash': bytes(c[3]), 'coin_parent': bytes(c[4]),
                        'amount': int_from_bytes(c[5]), 'timestamp': c[6]}
                if hints:
                    h = conn.execute("SELECT hint FROM hints WHERE coin_id = ? LIMIT 1", (bytes(c[0]),)).fetchone()
                    coin['hint'] = bytes(h[0]) if h else None
                coins.append(coin)
        finally:
            conn.close()
        return coins

    @staticmethod
    def get_hinted_amount_and_type_count_from_puzzle_hash(path: str, puzzle_hash: bytes):
        """Not a fetcher"""

        # not the coins of the address itself: a wallet hints also the XCH it sends to itself
        query_unspent_hinted_coin_count = """ SELECT COUNT(*) FROM coin_record cr JOIN hints h ON cr.coin_name = h.coin_id WHERE spent_index <= 0 AND h.hint = ? AND cr.puzzle_hash != h.hint """
        query_total_hinted_coin_count = """ SELECT COUNT(*) FROM coin_record cr JOIN hints h ON cr.coin_name = h.coin_id WHERE h.hint = ? AND cr.puzzle_hash != h.hint """

        conn = sqlite3.connect(path, uri=True, timeout=SQL_TIMEOUT)

        timo = UTILS.Timer()
        timo.start()
        timo.clocking('init')

        with conn:

            cursor = conn.execute(query_unspent_hinted_coin_count, (puzzle_hash,))
            unspent_hinted_coin_count = cursor.fetchall()[0][0]
            timo.clocking('unspent hinted items count')

            cursor = conn.execute(query_total_hinted_coin_count, (puzzle_hash,))
            total_hinted_coin_count = cursor.fetchall()[0][0]
            timo.clocking('total hinted items count')

            timo.end()
            timo_s = f"{timo}"
            timo_ss = timo_s.split('\n')
            logging(debug_logger, "DEBUG", "DB TIMO INFO DATA : ")
            for n, i in enumerate(timo_ss):
                logging(debug_logger, "DEBUG", f"DB TIMO INFO DATA i{n}-{i}")

        return unspent_hinted_coin_count, total_hinted_coin_count

    @staticmethod
    def get_coins_by_hint(path: str, puzzle_hash: bytes):
        """Not a fetcher"""

        query = """ SELECT cr.coin_name, cr.confirmed_index, cr.coin_parent, cr.puzzle_hash, cr.amount FROM coin_record cr JOIN hints h ON cr.coin_name = h.coin_id WHERE h.hint = ? """

        conn = sqlite3.connect(path, uri=True, timeout=SQL_TIMEOUT)

        with conn:
            cursor = conn.execute(query, (puzzle_hash,))
            coins = cursor.fetchall()

        # DB for hinted coins: normal coin + (parent_puzzle_hash, ) + (type, complete memo, )
        for i in coins:
            coin_name = bytes32.from_bytes(i[0])
            spent_height = i[1]
            parent = bytes32.from_bytes(i[2])
            puzzle = bytes32.from_bytes(i[3])
            amount = int_from_bytes(i[4])

            out = RPC.call_rpc_node('get_puzzle_and_solution', coin_id=parent.hex(), height=spent_height)

            puzzle_program = PyProgram.fromhex(out['puzzle_reveal'])
            solution_program = PyProgram.fromhex(out['solution'])

            # find the puzzle type
            names, hashes = PUZ.puzzle_layers(puzzle_program)

            for n, h in zip(names, hashes):
                pass

            puzzle_type, name = PUZ.compare_unrolled_puzzle_to_known_layered_puzzles(hashes)

            # Run the puzzle with the solution (returns cost and conditions)
            max_cost = 11_000_000_000
            try:
                cost, result = puzzle_program.run_with_cost(max_cost, solution)
            except Exception as e:
                CONF.logging(CONF.debug_logger, "DEBUG", f'WDB get_coins_by_hint: Failed to run puzzle: {e}')
                return

            # result is a Program object representing the list of conditions
            for condition in result.as_iter():
                cond_list = condition.as_python()
                opcode = cond_list[0]

                # Check for opcode 51 (CREATE_COIN)
                if opcode == ConditionOpcode.CREATE_COIN:
                    # Format: (51 puzzle_hash amount [memos])
                    if len(cond_list) > 3:
                        memos = cond_list[3]
                        for memo in memos:
                            pass
                    else:
                        pass

    # what a coin is and its data: PUZ.coin_puzzle_data

    @staticmethod
    def _fetch_puzzle_and_solution(coin):
        """Return (puzzle_program, solution_program) for the coin's own spend."""
        out = RPC.call_rpc_node('get_puzzle_and_solution',
                                coin_id=coin.coin_name.hex(),
                                height=coin.spent_block_index)
        if out is None:
            return None, None
        puzzle = PyProgram.fromhex(out['puzzle_reveal'])
        solution = PyProgram.fromhex(out['solution'])
        return puzzle, solution

    @staticmethod
    def puzzle_hash_outbound_fetcher(puzzle_hash: bytes, sorting_column: str, start_height: uint32 = uint32(0),
                                     end_height: uint32 = uint32((2**32) - 1),
                                     include_self_spent_coin: bool = True, order='DESC'):
        """ outbound fetcher - NO CACHE """

        def fetch(conn, start, count, filters=None):

            values = [puzzle_hash, start_height, end_height]
            height_filter = "AND parent.confirmed_index>=? AND parent.confirmed_index<? "
            filtering_self_spent = ''
            if include_self_spent_coin:
                filtering_self_spent = " AND child.puzzle_hash != ? "
                values.append(puzzle_hash)
            values.append(count)
            values.append(start)
            out_bound_query = (
                f"SELECT child.coin_name, child.confirmed_index, child.spent_index, child.coinbase, child.puzzle_hash, "
                f"       child.coin_parent, child.amount, child.timestamp, 0 AS record_type, NULL AS parent_puzzle_hash "
                f"FROM coin_record AS child "
                f"JOIN coin_record AS parent ON child.coin_parent = parent.coin_name "
                f"WHERE parent.puzzle_hash = ? {height_filter} {filtering_self_spent} "
                f"ORDER BY child.{sorting_column} {order} LIMIT ? OFFSET ? "
            )

            with conn:
                cursor = conn.execute(out_bound_query, values)
                items = cursor.fetchall()

            coin_record_list = []
            for i in items:
                coin_record_list.append(TYPES.CoinRecordRoto(i))

            return coin_record_list

        return fetch


    @staticmethod
    def puzzle_hash_outbound_first_last_count_fetcher(puzzle_hash: bytes, sorting_column: str,
                                                      start_height: uint32 = uint32(0),
                                                      end_height: uint32 = uint32((2**32) - 1),
                                                      include_self_spent_coin: bool = True, order: str = 'DESC'):
        """ outbound first last count fetcher the does not use cache """
        # TODO: use the order to invert first last
        def fetch(conn, filters=None):

            values = [puzzle_hash, start_height, end_height]
            height_filter = "AND parent.confirmed_index>=? AND parent.confirmed_index<? "
            filtering_self_spent = ''
            if include_self_spent_coin:
                filtering_self_spent = " AND child.puzzle_hash != ? "
                values.append(puzzle_hash)

            # total items count
            count_query = (
                f"SELECT COUNT(*) "
                f"FROM coin_record AS child "
                f"JOIN coin_record AS parent ON child.coin_parent = parent.coin_name "
                f"WHERE parent.puzzle_hash = ? {height_filter} {filtering_self_spent} "
            )

            with conn:
                cursor = conn.execute(count_query, values)
                item_count = cursor.fetchall()[0][0]

            # first_last_query
            first_last_query = (
                f"SELECT * FROM ( "
                f"  SELECT child.coin_name, child.confirmed_index, child.spent_index, child.coinbase, child.puzzle_hash, "
                f"         child.coin_parent, child.amount, child.timestamp, 0 AS record_type, NULL AS parent_puzzle_hash "
                f"    FROM coin_record AS child "
                f"    JOIN coin_record AS parent ON child.coin_parent = parent.coin_name "
                f"    WHERE parent.puzzle_hash = ? {height_filter} {filtering_self_spent} "
                f"    ORDER BY child.{sorting_column} ASC LIMIT 1 ) "
                f"UNION ALL "
                f"SELECT * FROM ( "
                f"  SELECT child.coin_name, child.confirmed_index, child.spent_index, child.coinbase, child.puzzle_hash, "
                f"         child.coin_parent, child.amount, child.timestamp, 0 AS record_type, NULL AS parent_puzzle_hash "
                f"    FROM coin_record AS child "
                f"    JOIN coin_record AS parent ON child.coin_parent = parent.coin_name "
                f"    WHERE parent.puzzle_hash = ? {height_filter} {filtering_self_spent} "
                f"    ORDER BY child.{sorting_column} DESC LIMIT 1 )  "
            )
            valuesX2 = values + values

            with conn:
                cursor = conn.execute(first_last_query, valuesX2)
                items = cursor.fetchall()

            coin_record_list = []
            for i in items:
                coin_record_list.append(TYPES.CoinRecordRoto(i))

            if item_count > 0:
                if len(coin_record_list) >= 2:
                    return item_count, coin_record_list[0], coin_record_list[1]
                else:
                    return item_count, None, None
            else:
                return 0, None, None

        return fetch


    @staticmethod
    def block_fetcher(table, sorting_column=None, base_filters=None):
        # NB:
        # it is not clear, if you use sorting_column the start, count are min and max height
        # NB:
        # filters work only for "=", not sure if it worth keep it as parameter. Maybe it is better
        # to create a new fun
        # base_filters: used when the call has none, e.g. {'in_main_chain': 1}: the node DB keeps
        # the blocks of forks too, with the height of a main chain block
        def fetch(conn, start, count, filters=None):
            """ order is not implemented... """
            if not filters:
                filters = base_filters or {}

            where_clauses = []
            values = []

            for filter, val in filters.items():
                where_clauses.append(f"{filter} = ?")
                values.append(val)

            if sorting_column is not None:
                range_sql = f"{sorting_column} >= ? AND {sorting_column} < ?"
                where_sql = f"WHERE {' AND '.join(where_clauses)} AND {range_sql}" if filters else f"WHERE {range_sql}"
                values.extend([start, start + count])
            else:
                range_sql = 'LIMIT ? OFFSET ?'
                where_sql = f"WHERE {' AND '.join(where_clauses)} {range_sql}" if filters else f"{range_sql}"
                values.extend([count, start])


            cur = conn.cursor()
            order_sql = f"ORDER BY {sorting_column}" if sorting_column is not None else ""
            query = f"SELECT * FROM {table} {where_sql} {order_sql}"

            cur.execute(query, values)
            items = cur.fetchall()
            return items

        return fetch

    @staticmethod
    def block_first_last_count_fetcher(table, sorting_column=None, base_filters=None):
        def fetch(conn, filters=None):
            if not filters:
                filters = base_filters or {}

            where_clauses = []
            values = []

            for filter, val in filters.items():
                where_clauses.append(f"{filter} = ?")
                values.append(val)

            where_sql = f" WHERE {' AND '.join(where_clauses)} " if filters else ""

            # first and last
            first_last_query = (
                f"SELECT * FROM ( "
                f"    SELECT * FROM {table} {where_sql} ORDER BY {sorting_column} ASC LIMIT 1) "
                f"UNION ALL "
                f"SELECT * FROM ( "
                f"    SELECT * FROM {table} {where_sql} ORDER BY {sorting_column} DESC LIMIT 1) "
            )

            values_first_last = values + values
            with conn:
                cursor = conn.execute(first_last_query, values_first_last)
                items = cursor.fetchall()

            # total items count. The main chain has one block per height: no need to count
            # them (COUNT(*) takes ~200 ms on mainnet)
            if filters.get('in_main_chain') == 1 and sorting_column == 'height':
                item_count = items[1][2] - items[0][2] + 1 if items else 0
            else:
                with conn:
                    cursor = conn.execute(f"SELECT COUNT(*) FROM {table} {where_sql} ", values)
                    item_count = cursor.fetchall()[0][0]
            return item_count, items[0], items[1]

        return fetch

    @staticmethod
    def fetch_rpc_coin_memo(coin_name_hex: str, coin_record: tuple):
        """Fetch coin record from full node via RPC and extract memo from parent's puzzle_and_solution.
        Returns (rpc_spent, coin_memo)."""
        rpc_result = None
        try:
            rpc_result = RPC.call_rpc_node('get_coin_record_by_name', name=coin_name_hex)
        except Exception as e:
            logging(debug_logger, "DEBUG", f"fetch_coin_record_by_name failed: {e}")

        coin_memo = ''
        if rpc_result and rpc_result.get('coinbase'):
            # a farmer or pool reward: its parent is not a coin, there is no spend to read
            return b'[]'
        if rpc_result and rpc_result is not False:
            try:
                parent_id = rpc_result['coin']['parent_coin_info']
                spent_idx = rpc_result['confirmed_block_index']
                if parent_id:
                    sol = RPC.call_rpc_node('get_puzzle_and_solution', coin_id=parent_id, height=spent_idx)
                    if sol and sol is not False:
                        puzzle = PyProgram.fromhex(sol['puzzle_reveal'])
                        solution = PyProgram.fromhex(sol['solution'])
                        cost, result = puzzle.run_with_cost(CONF.BLOCK_MAX_COST, solution)
                        target_puz = coin_record[4]
                        target_amt = int.from_bytes(coin_record[6], 'big')
                        for cond in result.as_iter():
                            cl = cond.as_python()
                            if cl[0] == ConditionOpcode.CREATE_COIN:
                                cp = bytes(cl[1])
                                car = cl[2]
                                ca = int.from_bytes(car, 'big')
                                if cp == target_puz and ca == target_amt and len(cl) > 3:
                                    memos = cl[3]
                                    if memos:
                                        coin_memo = memos_to_json(memos)
                                    break
                                else:
                                    coin_memo = b'[]'

            except Exception as e:
                logging(debug_logger, "DEBUG", f"RPC memo fetch failed for {coin_name_hex}: {e}")
                UTILS.logging_traceback("RPC MEMO FETCH")

        return coin_memo

    @staticmethod
    def fetch_and_cache_coin_memo(cache_conn, coin_name_hex: str, coin_record: tuple):
        """Fetch memo via RPC using fetch_rpc_coin_memo and save it into the cache DB.
        coin_name_hex should include the 0x prefix."""
        coin_memo = FetchMaker.fetch_rpc_coin_memo(coin_name_hex, coin_record)
        if coin_memo:
            #memo_json = json.dumps(coin_memo).encode()
            memo_json = coin_memo
            coin_name_bytes = bytes32.fromhex(coin_name_hex[2:] if coin_name_hex.startswith('0x') else coin_name_hex)
            cache_conn.execute(
                "UPDATE cached_coin_record SET full_memo = ? WHERE coin_name = ?",
                (memo_json, bytes(coin_name_bytes))
            )
            cache_conn.commit()

        return coin_memo


def memo_to_text(memo):
    """A memo of a CREATE_COIN as saved in full_memo: an atom in hex (0x...), a list as a list of
    them (a memo can be a list)"""
    if isinstance(memo, (bytes, bytearray)):
        return f"0x{bytes(memo).hex()}"
    if isinstance(memo, (list, tuple)):
        return [memo_to_text(m) for m in memo]
    return str(memo)


def memos_to_json(memos) -> bytes:
    """The memos of a CREATE_COIN (as_python of its 4th argument) for full_memo: a JSON list. The
    memos are meant to be a list; when they are an atom, it is saved as itself (a JSON string):
    chia reads no hint from it"""
    if isinstance(memos, (bytes, bytearray)):
        if not memos:  # nil: no memos
            return b'[]'
        return json.dumps(memo_to_text(memos)).encode()
    return json.dumps([memo_to_text(m) for m in memos]).encode()


def full_memo_items(full_memo) -> tuple:
    """(memos, is_list) from full_memo: the memos as bytes, a memo that is a list as a list.
    is_list False: the memos were an atom, not a list. The old rows have the Python text of the
    bytes (b'...'); an item that is neither stays text"""
    if full_memo is None:
        return [], True
    try:
        items = json.loads(bytes(full_memo).decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return [bytes(full_memo)], True

    def parse(item):
        if isinstance(item, list):
            return [parse(i) for i in item]
        if isinstance(item, str) and item.startswith('0x'):
            try:
                return bytes.fromhex(item[2:])
            except ValueError:
                return item
        if isinstance(item, str) and item[:2] in ("b'", 'b"'):
            try:
                return ast.literal_eval(item)
            except (ValueError, SyntaxError):
                return item
        return item

    if not isinstance(items, list):
        return [parse(items)], False
    return [parse(i) for i in items], True


def block_timestamp(db_conn, height: int):
    """The time of the main chain block at height: the one of the coins it created (every
    transaction block creates the reward coins). A height can also have orphaned blocks, with
    another time: full_blocks WHERE height = ? alone could return one of them"""
    row = db_conn.execute("SELECT timestamp FROM coin_record INDEXED BY coin_confirmed_index "
                          "WHERE confirmed_index = ? LIMIT 1", (height,)).fetchone()
    if row is not None:
        return row[0]
    row = db_conn.execute("SELECT block_record FROM full_blocks WHERE height = ? AND in_main_chain = 1",
                          (height,)).fetchone()
    return reconstruct_block_record_from_bytes(row[0])['timestamp'] if row else None


def fix_orphan_phantom_timestamps(db_conn, cache_conn) -> int:
    """The phantom rows of a cache built before block_timestamp could have the time of an orphaned
    block at their height (full_blocks WHERE height = ? took the first block found): set the main
    chain one. Run once (CacheUpdater.fix_once). Returns the rows changed"""
    if not cache_conn.execute("SELECT 1 FROM cached_coin_record WHERE record_type = ? LIMIT 1",
                              (TYPES.CacheCoinRecordType.PHANTOM_SPENT,)).fetchone():
        return 0  # a new cache: the orphan blocks take half a minute to find, and the first address waits
    changed = 0
    for (height,) in db_conn.execute("SELECT DISTINCT height FROM full_blocks WHERE in_main_chain = 0").fetchall():
        timestamp = block_timestamp(db_conn, height)
        if timestamp is None:
            continue
        changed += cache_conn.execute(
            "UPDATE cached_coin_record SET timestamp = ? WHERE spent_index = ? AND record_type = ? AND timestamp != ?",
            (timestamp, height, TYPES.CacheCoinRecordType.PHANTOM_SPENT, timestamp)).rowcount
    cache_conn.commit()
    return changed


def block_spends(db_conn, height: int) -> dict:
    """The spends of the main chain block at height, read from the node DB (its generator, run
    once with the generators it refers to): coin id -> CoinSpend. {} for a block without
    transactions. One node call per coin was the slow part of the memos"""
    from chia_rs import FullBlock as RsFullBlock, get_spends_for_trusted_block, get_flags_for_height_and_constants

    def full_block(h):
        row = db_conn.execute("SELECT block FROM full_blocks WHERE height = ? AND in_main_chain = 1", (h,)).fetchone()
        if row is None:
            raise ValueError(f"no main chain block at {h}")
        return RsFullBlock.from_bytes(zstd.decompress(row[0]))

    block = full_block(height)
    if block.transactions_generator is None:
        return {}
    refs = [bytes(full_block(h).transactions_generator) for h in block.transactions_generator_ref_list]
    spends = get_spends_for_trusted_block(DEFAULT_CONSTANTS, block.transactions_generator, refs,
                                          get_flags_for_height_and_constants(height, DEFAULT_CONSTANTS))
    return {bytes(spend.coin.name()): spend for spend in spends['block_spends']}


def set_memo_progress(cache_conn, puzzle_hash, height: int):
    """Every coin of the address up to height was tried for its memos (FetchMaker.memo_fetcher)"""
    cache_conn.execute("INSERT OR REPLACE INTO cached_memo_progress (puzzle_hash, last_confirmed_index) "
                       "VALUES (?, MAX(?, COALESCE((SELECT last_confirmed_index FROM cached_memo_progress "
                       "WHERE puzzle_hash = ?), 0)))", (puzzle_hash, height, puzzle_hash))
    cache_conn.commit()


def rescan_children(db_conn, cache_conn, puzzle_hash):
    """The last step of a build: the coins the address sent to others (CHILD rows) cached as
    unspent, read again from the node, they can be spent by now"""
    names = [row[0] for row in cache_conn.execute(
        "SELECT coin_name FROM cached_coin_record WHERE parent_puzzle_hash = ? AND spent_index = 0 "
        f"AND record_type = {TYPES.CacheCoinRecordType.CHILD}", (puzzle_hash,)).fetchall()]
    for start in range(0, len(names), 900):
        part = names[start:start + 900]
        spent = db_conn.execute(
            f"SELECT coin_name, spent_index FROM coin_record WHERE coin_name IN ({','.join('?' * len(part))}) "
            "AND spent_index > 0", part).fetchall()
        cache_conn.executemany("UPDATE cached_coin_record SET spent_index = ? WHERE coin_name = ?",
                               [(row[1], row[0]) for row in spent])
    cache_conn.commit()


def memos_from_spend(puzzle, solution, children: list) -> list:
    """[(full_memo, coin name)] of the children (rows: coin_name, confirmed_index, coin_parent,
    puzzle_hash, amount) the spend creates: its CREATE_COIN with their puzzle hash and amount"""
    want = {}
    for child in children:
        amount = child[4]
        amount = int.from_bytes(amount, 'big') if isinstance(amount, (bytes, bytearray)) else int(amount)
        want.setdefault((bytes(child[3]), amount), []).append(bytes(child[0]))
    found = []
    for condition in puzzle.run(solution).as_iter():
        cond = condition.as_python()
        if cond[0] != ConditionOpcode.CREATE_COIN:
            continue
        key = (bytes(cond[1]), int.from_bytes(cond[2], 'big') if isinstance(cond[2], bytes) else int(cond[2]))
        names = want.pop(key, None)
        if names:
            memo = memos_to_json(cond[3]) if len(cond) > 3 else b'[]'
            found += [(memo, name) for name in names]
    return found


def make_sql_fetcher(table, sorting_column=None):
    # NB:
    # it is not clear, if you use sorting_column the start, count are min and max height
    # sorting in sql is not use, sorting means only on which column apply start and count
    def fetch(conn, start, count, filters=None, order='ASC'):
        """ order is not implemented... """
        if not filters:
            filters = {}

        where_clauses = []
        values = []

        for filter, val in filters.items():
            where_clauses.append(f"{filter} = ?")
            values.append(val)

        if sorting_column is not None:
            range_sql = f"{sorting_column} >= ? AND {sorting_column} < ?"
            where_sql = f"WHERE {' AND '.join(where_clauses)} AND {range_sql}" if filters else f"WHERE {range_sql}"
            values.extend([start, start + count])
        else:
            range_sql = 'LIMIT ? OFFSET ?'
            where_sql = f"WHERE {' AND '.join(where_clauses)} {range_sql}" if filters else f"{range_sql}"
            values.extend([count, start])


        cur = conn.cursor()
        query = f"SELECT * FROM {table} {where_sql}"
        #print(query)
        #print(values)
        #query = f"SELECT * FROM {table} {where_sql} ORDER BY {sorting_column} LIMIT ? OFFSET ?"

        cur.execute(query, values)
        items = cur.fetchall()
        return items

    return fetch


def make_sql_fetcher_range(table, sorting_column="id"):
    def fetch(conn, start, count, filters=None, order='ASC'):
        if not filters:
            filters = {}

        where_clauses = []
        values = []

        for filter, val in filters.items():
            where_clauses.append(f"{filter} = ?")
            values.append(val)

        values = list(range(start, start + count))
        range_sql = f"{sorting_column} in ({', '.join(['?'] * count)})"

        where_sql = f"WHERE {' AND '.join(where_clauses)} AND {range_sql}" if filters else f"WHERE {range_sql}"

        cur = conn.cursor()
        query = f"SELECT * FROM {table} {where_sql}"
        #print(f"questy: {query}")
        #print(f"valuesty: {values}")
        cur.execute(query, values)
        items = cur.fetchall()
        return items

    return fetch


def make_sql_fetcher_range_M(table, sorting_column="id"):
    def fetch(conn, start, count, filters={}, order='ASC'):

        where_clauses = []
        values = [start, start + count]

        for filter, val in filters.items():
            where_clauses.append(f"{filter} = ?")
            values.append(val)

        range_sql = f"{sorting_column} >= ? AND {sorting_column} < ?"

        where_sql = f"WHERE {' AND '.join(where_clauses)} AND {range_sql}" if filters else f"WHERE {range_sql}"

        cur = conn.cursor()
        query = f"SELECT * FROM {table} {where_sql}"
        #print(f"questy: {query}")
        #print(f"valuesty: {values}")
        cur.execute(query, values)
        items = cur.fetchall()
        return items

    return fetch


def make_sql_fetcher_first_last_element(table, sorting_column=None):
    def fetch(conn, filters={}, order='ASC'):

        where_clauses = []
        values = []

        for filter, val in filters.items():
            where_clauses.append(f"{filter} = ?")
            values.append(val)

        where_sql = f" WHERE {' AND '.join(where_clauses)} " if filters else ""

        if sorting_column is not None:
            query = f"SELECT * FROM {table} {where_sql} ORDER BY {sorting_column} {order} LIMIT 1"
        else:
            query = f"SELECT * FROM {table} {where_sql} ORDER BY 1 {order} LIMIT 1"  # use the first column

        cur = conn.cursor()
        cur.execute(query, values)
        return cur.fetchall()

    return fetch



@dataclass
class Chunk:
    chunk_idx: int  # idx of the chunk
    first_idx: int  # idx of the first element of the chunk
    chunk_size: int
    data: list

    def __post_init__(self):
        """ It make the data len equal to the chunk size """
        if len(self.data) < self.chunk_size:
            self.data.extend([None] * (self.chunk_size - len(self.data)))

    def is_full(self):
        valid_items = 0
        for i in self.data:
            if i is not None:
                valid_items += 1

        return True if valid_items == self.chunk_size else False


def refresh_cache_address_info(cache_conn, puzzle_hash):
    """Recompute balance and counts of an address from the node DB (slow on big addresses)"""
    balance, unspent_coin_count, total_coin_count, peak_height = \
        FetchMaker.get_total_amount_and_count_from_puzzle_hash(CONF.DB_BLOCKCHAIN_RO, puzzle_hash)
    unspent_hinted_coin_count, total_hinted_coin_count = \
        FetchMaker.get_hinted_amount_and_type_count_from_puzzle_hash(CONF.DB_BLOCKCHAIN_RO, puzzle_hash)
    insert_cache_address_info(cache_conn, puzzle_hash, peak_height, balance, total_coin_count,
                              unspent_coin_count, total_hinted_coin_count, unspent_hinted_coin_count)


class CacheStage(IntEnum):
    """The stages of an address in the cache queue (CacheUpdater), in their order"""
    COINS = 0    # its coins as they are (FetchMaker.coins_chunk)
    DETAILS = 1  # their parents, hints, children, phantoms (FetchMaker.details_chunk); then followed
    MEMOS = 2    # their memos (FetchMaker.memo_chunk)
    DONE = 3


@dataclass
class AddressJob:
    """An address in the cache queue: where it is and how far (a plain record, CacheUpdater.chunk)"""
    puzzle_hash: bytes
    stage: int = CacheStage.COINS
    follow: bool = True  # followed when its details are done (False: a link, built only)
    done: int = 0        # coins done in this stage
    total: int = None    # coins of this stage, None until its first chunk
    cursor: int = None   # where the next chunk goes on: a node rowid (COINS), a height (MEMOS)
    built_height: int = None  # the node peak when its coins were read: followed from there
    memo_above: int = None    # MEMOS: the coins above this height (cached_memo_progress)
    memo_newest: int = None   # MEMOS: its newest coin when they started
    last_turn: float = 0.0    # when its last chunk ran: turns between the addresses of a priority
    error: str = None


class CacheUpdater:
    """Keeps all the followed addresses of the cache up to date, with one pass per new block
       over the coins created and spent in the new blocks.
       An address is followed after its first build (FetchMaker.cache_fetcher), see follow()."""
    WINDOW = 100        # blocks per pass, so a long gap is read in pieces
    HISTORY = 200       # processed blocks kept (cached_sync_history): a reorg rolls back to the last one still in the main chain
    REORG_DEPTH = 32    # blocks rolled back after a reorg when none of the history is in the main chain

    def __init__(self):
        self.followed: set = set()
        self.lock = threading.Lock()  # one writer at a time: a chunk of the queue, a pass, clear()
        self.after_sync = {}  # name -> callback, called once after the next pass
        self.jobs = {}  # puzzle hash -> AddressJob: the queue (CacheUpdater.step)
        self.jobs_lock = threading.Lock()
        self.focus = (None, 0.0)  # the address on screen and when it was last drawn: its chunks first
        self._opened_touched = {}  # puzzle_hash -> last time touch_cache_address_opened ran
        self.sync_pending = True  # a new block (or the start): the next step is a pass
        self.wake = threading.Event()
        self.owner = False  # this process runs the queue (owner_lock); the others only request
        self.owner_lock = UTILS.OwnerLock('cache_queue')

    def start(self, puzzle_hashes_to_build=()):
        """The queue, forever (run it in a thread): one process at a time runs it (owner_lock), the
           others try again every few seconds, so the queue goes on when the owner quits. The owner
           loads the followed addresses, runs the one-time fixes, queues the watchlist addresses not
           followed yet and the followed ones whose memos are not complete, then works chunk by chunk.
           An error (a locked DB) does not end the thread, it would keep the lock: it tries again"""
        watchlist = [bytes(p) for p in puzzle_hashes_to_build]
        ready = False  # become_owner worked
        while True:
            if not self.owner:
                if not self.owner_lock.take():
                    time.sleep(5)
                    continue
                self.owner = True
            try:
                if not ready:
                    self.become_owner(watchlist)
                    ready = True
                worked = self.step()
            except Exception:
                UTILS.logging_traceback("CACHE QUEUE")
                worked = False
            if not worked:
                self.wake.wait(5)
                self.wake.clear()

    def become_owner(self, watchlist):
        cache_conn = get_connection(CONF.DB_CACHED_BLOCKCHAIN)
        try:
            self.followed = {bytes(row[0]) for row in
                             cache_conn.execute("SELECT puzzle_hash FROM cached_followed").fetchall()}
        finally:
            cache_conn.close()
        logging(debug_logger, "DEBUG", f"CACHE QUEUE owner, following {len(self.followed)} addresses")
        try:
            self.fix_once('phantom timestamps at orphan heights', fix_orphan_phantom_timestamps)
        except Exception:
            UTILS.logging_traceback("CACHE UPDATER FIX")
        for puzzle_hash in watchlist:
            if puzzle_hash not in self.followed:
                self.request(puzzle_hash)
        cache_conn = get_connection(CONF.DB_CACHED_BLOCKCHAIN)
        try:
            for puzzle_hash in self.followed:
                # its memos are not all tried (the first pass stopped when roto quit)
                progress = cache_conn.execute("SELECT last_confirmed_index FROM cached_memo_progress "
                                              "WHERE puzzle_hash = ?", (puzzle_hash,)).fetchone()
                newest = cache_conn.execute("SELECT MAX(confirmed_index) FROM cached_coin_record "
                                            "WHERE puzzle_hash = ?", (puzzle_hash,)).fetchone()[0]
                if newest is not None and (progress is None or newest > progress[0]):
                    with self.jobs_lock:
                        self.jobs.setdefault(puzzle_hash, AddressJob(puzzle_hash, stage=CacheStage.MEMOS))
        finally:
            cache_conn.close()

    def request(self, puzzle_hash, follow: bool = True):
        """Build an address (its coins, details, memos), followed after it (follow False: built,
           not followed: a link). Nothing to do for a followed address; one not followed whose last
           build is over (a link, or an error) is built again. In the owner it joins the queue;
           another process writes it in cached_build_requests for the owner"""
        puzzle_hash = bytes(puzzle_hash)
        if puzzle_hash in self.followed:
            return
        if not self.owner:
            cache_conn = get_connection(CONF.DB_CACHED_BLOCKCHAIN)
            try:
                cache_conn.execute("INSERT OR IGNORE INTO cached_build_requests (puzzle_hash, follow) VALUES (?, ?)",
                                   (puzzle_hash, int(follow)))
                cache_conn.commit()
            finally:
                cache_conn.close()
            return
        with self.jobs_lock:
            job = self.jobs.get(puzzle_hash)
            if job is None or job.stage == CacheStage.DONE:
                self.jobs[puzzle_hash] = AddressJob(puzzle_hash, follow=follow)
            elif follow:
                job.follow = True
        self.wake.set()

    def focus_on(self, puzzle_hash):
        """The viewer draws this address now: its chunks before the others (for FOCUS_FOR seconds)"""
        ph = bytes(puzzle_hash)
        now = time.time()
        self.focus = (ph, now)
        if now - self._opened_touched.get(ph, 0.0) >= 60.0:
            self._opened_touched[ph] = now
            threading.Thread(target=touch_cache_address_opened,
                             args=(CONF.DB_CACHED_BLOCKCHAIN, ph, now), daemon=True).start()

    def job_state(self, puzzle_hash):
        """(stage, done, total) of an address in the queue, None when it has nothing to do (or the
           queue runs in another process: CacheUpdater.owner)"""
        job = self.jobs.get(bytes(puzzle_hash))
        if job is None or job.stage == CacheStage.DONE:
            return None
        return job.stage, job.done, job.total

    FOCUS_FOR = 5  # s: the viewer draws its address many times a second

    def next_job(self):
        """The address of the next chunk: the one on screen first, then by stage (every address its
           coins before any details, the details before the memos), in turns (the one served least
           recently)"""
        focus, seen = self.focus
        focused = focus if time.time() - seen < self.FOCUS_FOR else None
        with self.jobs_lock:
            jobs = [job for job in self.jobs.values() if job.stage != CacheStage.DONE]
        if not jobs:
            return None
        return min(jobs, key=lambda job: (job.puzzle_hash != focused, job.stage, job.last_turn))

    def take_requests(self):
        """The addresses another process asked for (cached_build_requests)"""
        cache_conn = get_connection(CONF.DB_CACHED_BLOCKCHAIN)
        try:
            rows = cache_conn.execute("SELECT puzzle_hash, follow FROM cached_build_requests").fetchall()
            if rows:  # only the ones read: another process can add one now
                cache_conn.executemany("DELETE FROM cached_build_requests WHERE puzzle_hash = ?",
                                       [(row[0],) for row in rows])
                cache_conn.commit()
        finally:
            cache_conn.close()
        for puzzle_hash, follow in rows:
            self.request(puzzle_hash, bool(follow))

    def step(self) -> bool:
        """One piece of work, the caller loops: a pass after a new block (then the memos of its new
           coins), else one chunk of the next address (next_job). False when there is nothing to do"""
        if self.sync_pending:
            self.sync_pending = False
            changed = self.sync()
            # the memos of the new coins: a few, for an address whose first memos are done
            cache_conn = get_connection(CONF.DB_CACHED_BLOCKCHAIN)
            try:
                for puzzle_hash in changed:
                    job = self.jobs.get(puzzle_hash)
                    if job is None or job.stage == CacheStage.DONE:
                        with self.lock:
                            FetchMaker.memo_fetcher(cache_conn, puzzle_hash)
            finally:
                cache_conn.close()
            return True
        self.take_requests()
        job = self.next_job()
        if job is None:
            return False
        db_conn = get_connection(CONF.DB_BLOCKCHAIN_RO)
        cache_conn = get_connection(CONF.DB_CACHED_BLOCKCHAIN)
        cache_conn.execute("PRAGMA cache_size = -64000;")  # KB, not 2 MB: the rows go all over the indexes
        try:
            with self.lock:
                self.chunk(job, db_conn, cache_conn)
        except Exception as e:
            UTILS.logging_traceback("CACHE QUEUE CHUNK")
            job.error = str(e)
            job.stage = CacheStage.DONE  # not tried again until it is asked for again
        finally:
            cache_conn.close()
            db_conn.close()
        job.last_turn = time.monotonic()
        return True

    def chunk(self, job, db_conn, cache_conn):
        """One chunk of an address, by its stage: its coins (the first time: how many, the node
           height it is built at), their details (then followed and its balance), its memos"""
        puzzle_hash = job.puzzle_hash
        match job.stage:
            case CacheStage.COINS:
                if job.total is None:
                    job.built_height = self.node_peak(db_conn)[0]
                    job.total = db_conn.execute("SELECT COUNT(*) FROM coin_record WHERE puzzle_hash = ?",
                                                (puzzle_hash,)).fetchone()[0]
                    cached, cached_spent = cache_conn.execute(
                        "SELECT COUNT(*), COALESCE(SUM(spent_index), 0) FROM cached_coin_record WHERE puzzle_hash = ? "
                        f"AND record_type = {TYPES.CacheCoinRecordType.NORMAL}", (puzzle_hash,)).fetchone()
                    logging(debug_logger, "DEBUG", f"CACHE QUEUE {puzzle_hash.hex()}: {job.total:,} coins, "
                                                   f"{cached:,} cached")
                    # a build stopped after its coins: their details are missing (not when a coin was
                    # spent since then: the coins are read again)
                    if cached >= job.total and cached_spent == db_conn.execute(
                            "SELECT COALESCE(SUM(spent_index), 0) FROM coin_record WHERE puzzle_hash = ?",
                            (puzzle_hash,)).fetchone()[0]:
                        job.cursor = None
                        self.next_stage(job, cache_conn)
                        return
                done, job.cursor = FetchMaker.coins_chunk(db_conn, cache_conn, puzzle_hash, job.cursor)
                job.done += done
                if job.cursor is None:
                    self.next_stage(job, cache_conn)
            case CacheStage.DETAILS:
                done, job.cursor = FetchMaker.details_chunk(db_conn, cache_conn, puzzle_hash, job.cursor)
                job.done += done
                if not done:
                    rescan_children(db_conn, cache_conn, puzzle_hash)
                    if job.follow:
                        self.follow(puzzle_hash, job.built_height, db_conn, cache_conn)
                    refresh_cache_address_info(cache_conn, puzzle_hash)
                    self.next_stage(job, cache_conn)
            case CacheStage.MEMOS:
                if job.memo_above is None:
                    row = cache_conn.execute("SELECT last_confirmed_index FROM cached_memo_progress "
                                             "WHERE puzzle_hash = ?", (puzzle_hash,)).fetchone()
                    job.memo_above = row[0] if row else 0
                    job.memo_newest = cache_conn.execute(
                        "SELECT MAX(confirmed_index) FROM cached_coin_record WHERE puzzle_hash = ?",
                        (puzzle_hash,)).fetchone()[0] or 0
                done, job.cursor = FetchMaker.memo_chunk(db_conn, cache_conn, puzzle_hash, job.memo_above, job.cursor)
                job.done += done
                if job.cursor is None:
                    set_memo_progress(cache_conn, puzzle_hash, job.memo_newest)
                    self.next_stage(job, cache_conn)

    @staticmethod
    def next_stage(job, cache_conn):
        """The next stage of an address, with its count for the progress"""
        job.stage += 1
        job.done, job.cursor = 0, None
        if job.stage == CacheStage.DETAILS:
            job.total = cache_conn.execute(
                "SELECT COUNT(*) FROM cached_coin_record WHERE puzzle_hash = ? "
                f"AND record_type = {TYPES.CacheCoinRecordType.NORMAL} AND child_count IS NULL",
                (job.puzzle_hash,)).fetchone()[0]
        elif job.stage == CacheStage.MEMOS:
            job.total = cache_conn.execute(
                "SELECT COUNT(*) FROM cached_coin_record WHERE puzzle_hash = ? AND coinbase = 0 "
                "AND full_memo IS NULL", (job.puzzle_hash,)).fetchone()[0]
        logging(debug_logger, "DEBUG", f"CACHE QUEUE {job.puzzle_hash.hex()}: {CacheStage(job.stage).name}")

    def fix_once(self, name: str, fix):
        """Run fix(db_conn, cache_conn) once on this cache DB (cached_fixes): a correction of rows
           written by older code"""
        db_conn = get_connection(CONF.DB_BLOCKCHAIN_RO)
        cache_conn = get_connection(CONF.DB_CACHED_BLOCKCHAIN)
        try:
            if cache_conn.execute("SELECT 1 FROM cached_fixes WHERE name = ?", (name,)).fetchone():
                return
            changed = fix(db_conn, cache_conn)
            cache_conn.execute("INSERT INTO cached_fixes (name, done_at) VALUES (?, ?)", (name, time.time()))
            cache_conn.commit()
            logging(debug_logger, "DEBUG", f"CACHE UPDATER fix '{name}': {changed} rows")
        finally:
            cache_conn.close()
            db_conn.close()

    def clear(self):
        """Empty the cache DB and stop following every address. It waits for the running pass
           and memo fetch, so nothing is written while the tables are emptied"""
        with self.lock:
            cache_conn = get_connection(CONF.DB_CACHED_BLOCKCHAIN)
            try:
                clear_cache_db(cache_conn)
            finally:
                cache_conn.close()
            self.followed = set()
            with self.jobs_lock:
                self.jobs = {}
        logging(debug_logger, "DEBUG", "CACHE UPDATER cache cleared")

    def remove(self, puzzle_hash):
        """Delete one address from the cache DB and stop following it, like clear()"""
        puzzle_hash = bytes(puzzle_hash)
        with self.lock:
            cache_conn = get_connection(CONF.DB_CACHED_BLOCKCHAIN)
            try:
                delete_cache_address(cache_conn, puzzle_hash)
            finally:
                cache_conn.close()
            self.followed.discard(puzzle_hash)
            with self.jobs_lock:
                self.jobs.pop(puzzle_hash, None)
        logging(debug_logger, "DEBUG", f"CACHE UPDATER removed {puzzle_hash.hex()}")

    def remove_many(self, puzzle_hashes: list, compact: bool = True) -> int:
        """Delete multiple addresses from the cache DB and stop following them."""
        targets = [bytes(ph) for ph in puzzle_hashes]
        if not targets:
            return 0
        with self.lock:
            cache_conn = get_connection(CONF.DB_CACHED_BLOCKCHAIN)
            try:
                deleted = delete_cache_addresses(cache_conn, targets, vacuum=False)
            finally:
                cache_conn.close()
            for ph in targets:
                self.followed.discard(ph)
                with self.jobs_lock:
                    self.jobs.pop(ph, None)
        if compact and deleted:
            compact_db(CONF.DB_CACHED_BLOCKCHAIN)
        logging(debug_logger, "DEBUG", f"CACHE UPDATER removed {deleted} addresses")
        return deleted

    def is_followed(self, puzzle_hash) -> bool:
        return bytes(puzzle_hash) in self.followed

    def node_peak(self, db_conn):
        return db_conn.execute(
            "SELECT height, header_hash FROM full_blocks WHERE in_main_chain = 1 "
            "ORDER BY height DESC LIMIT 1").fetchone()

    def follow(self, puzzle_hash, built_height: int, db_conn, cache_conn):
        """Start following an address whose first build read the node up to built_height.
           The blocks between its build and the updater are read for this address only. The
           caller holds self.lock (the queue's chunk)"""
        puzzle_hash = bytes(puzzle_hash)
        if puzzle_hash in self.followed:
            return
        state = cache_conn.execute("SELECT height FROM cached_sync_state").fetchone()
        if state is None:
            # first followed address, the updater starts from its build
            self.save_state(cache_conn, built_height, None)
            sync_height = built_height
        else:
            sync_height = state[0]

        height = built_height
        while height < sync_height:
            to_height = min(height + self.WINDOW, sync_height)
            deltas = FetchMaker.cache_sync_range(db_conn, cache_conn, {puzzle_hash}, height, to_height)
            self.apply_deltas(cache_conn, deltas, height, to_height)
            cache_conn.commit()
            height = to_height

        cache_conn.execute("INSERT OR IGNORE INTO cached_followed (puzzle_hash) VALUES (?)", (puzzle_hash,))
        cache_conn.commit()
        self.followed.add(puzzle_hash)
        logging(debug_logger, "DEBUG", f"CACHE UPDATER follow {puzzle_hash.hex()} from {built_height}")

    def on_new_block(self, data):
        """Daemon NEW_BLOCK callback: the queue makes the pass (no work in a callback)"""
        if not data['data']['transaction_block']:
            return
        self.sync_pending = True
        self.wake.set()

    def sync(self):
        """Bring the followed addresses to the node peak, one pass. Returns the addresses changed"""
        self.lock.acquire()
        changed = set()
        try:
            db_conn = get_connection(CONF.DB_BLOCKCHAIN_RO)
            cache_conn = get_connection(CONF.DB_CACHED_BLOCKCHAIN)
            try:
                state = cache_conn.execute("SELECT height, header_hash FROM cached_sync_state").fetchone()
                if state is not None and self.followed:
                    height, header_hash = state
                    reorg = header_hash is not None and not self.in_main_chain(db_conn, header_hash)
                    if reorg:
                        height = self.rollback(cache_conn, self.fork_height(db_conn, cache_conn, height))
                    changed = self.advance(db_conn, cache_conn, height)
                    if reorg:
                        # the balances had the deltas of the orphaned blocks
                        for puzzle_hash in self.followed:
                            refresh_cache_address_info(cache_conn, puzzle_hash)
            finally:
                cache_conn.close()
                db_conn.close()
        except Exception:
            UTILS.logging_traceback("CACHE UPDATER")
        finally:
            self.lock.release()

        callbacks, self.after_sync = self.after_sync, {}
        for callback in callbacks.values():
            try:
                callback()
            except Exception:
                UTILS.logging_traceback("CACHE UPDATER CALLBACK")
        return changed

    def advance(self, db_conn, cache_conn, height):
        peak_height, peak_hash = self.node_peak(db_conn)
        changed = set()
        while height < peak_height:
            to_height = min(height + self.WINDOW, peak_height)
            deltas = FetchMaker.cache_sync_range(db_conn, cache_conn, self.followed, height, to_height)
            self.apply_deltas(cache_conn, deltas, height, to_height)
            changed |= deltas.keys()
            to_hash = db_conn.execute(
                "SELECT header_hash FROM full_blocks WHERE height = ? AND in_main_chain = 1",
                (to_height,)).fetchone()[0]
            self.save_state(cache_conn, to_height, to_hash)
            # commit per window: an interrupted pass restarts from the last window, no gaps
            cache_conn.commit()
            height = to_height
        if changed:
            logging(debug_logger, "DEBUG", f"CACHE UPDATER synced to {height}, {len(changed)} addresses changed")
        return changed

    @staticmethod
    def apply_deltas(cache_conn, deltas, from_height, to_height):
        """Add the changes of the range to the address info. An info computed after from_height
           (a new search recomputes it) already has them, so it is left as it is"""
        for puzzle_hash, (balance, total, unspent) in deltas.items():
            cache_conn.execute(
                "UPDATE cached_address_info SET "
                "balance = balance + ?, total_coin_count = total_coin_count + ?, "
                "unspent_coin_count = unspent_coin_count + ?, last_height = ? "
                "WHERE puzzle_hash = ? AND last_height <= ?",
                (balance, total, unspent, to_height, puzzle_hash, from_height))

    @staticmethod
    def in_main_chain(db_conn, header_hash):
        row = db_conn.execute("SELECT in_main_chain FROM full_blocks WHERE header_hash = ?",
                              (header_hash,)).fetchone()
        return bool(row and row[0])

    def rollback(self, cache_conn, fork_height):
        """Undo everything above fork_height, the next advance reads it again from the node"""
        logging(debug_logger, "DEBUG", f"CACHE UPDATER reorg, rolling back to {fork_height}")
        cache_conn.execute("DELETE FROM cached_coin_record WHERE confirmed_index > ?", (fork_height,))
        cache_conn.execute("DELETE FROM cached_sync_history WHERE height > ?", (fork_height,))
        cache_conn.execute("UPDATE cached_coin_record SET spent_index = 0, child_count = 0 "
                           "WHERE spent_index > ?", (fork_height,))
        cache_conn.execute("UPDATE cached_memo_progress SET last_confirmed_index = "
                           "MIN(last_confirmed_index, ?)", (fork_height,))
        self.save_state(cache_conn, fork_height, None)
        cache_conn.commit()
        return fork_height

    def fork_height(self, db_conn, cache_conn, height):
        """Where a reorg forked: the highest processed block still in the main chain
           (cached_sync_history), or REORG_DEPTH blocks back when none of them is"""
        for fork, header_hash in cache_conn.execute(
                "SELECT height, header_hash FROM cached_sync_history ORDER BY height DESC").fetchall():
            if self.in_main_chain(db_conn, header_hash):
                return fork
        return max(height - self.REORG_DEPTH, 0)

    @staticmethod
    def save_state(cache_conn, height, header_hash):
        cache_conn.execute("INSERT OR REPLACE INTO cached_sync_state (id, height, header_hash) "
                           "VALUES (0, ?, ?)", (height, header_hash))
        if header_hash is not None:
            cache_conn.execute("INSERT OR REPLACE INTO cached_sync_history (height, header_hash) VALUES (?, ?)",
                               (height, header_hash))
            cache_conn.execute("DELETE FROM cached_sync_history WHERE height <= ?", (height - CacheUpdater.HISTORY,))


@dataclass
class Fork:
    """A branch of blocks that left the main chain: from the orphaned tip down to the
    main chain block it starts from. With depth 1 it can also be a block that lost the
    race and was never the peak of the node"""
    tip_hash: bytes
    tip_height: int
    fork_height: int  # the last block shared with the main chain
    orphaned_blocks: int
    timestamp: int = None  # of the main chain transaction block at the tip height or under it

    @property
    def depth(self):
        return self.tip_height - self.fork_height


# version of the DB_FULL_NODE tables: an older DB is dropped, its data is read again from the node DB
FULL_NODE_DB_VERSION = 1


def create_full_node_db(conn):
    """The tables of DB_FULL_NODE: what rototiller works out from the node DB, kept between runs"""
    if conn.execute("PRAGMA user_version").fetchone()[0] < FULL_NODE_DB_VERSION:
        for table in ('reorg_orphans', 'reorg_timestamps', 'reorg_scan_state'):
            conn.execute(f"DROP TABLE IF EXISTS {table}")
        conn.execute(f"PRAGMA user_version = {FULL_NODE_DB_VERSION}")
    # the blocks out of the main chain (ReorgScanner.orphans)
    conn.execute("CREATE TABLE IF NOT EXISTS reorg_orphans ("
                 "header_hash BLOB PRIMARY KEY, height INTEGER, prev_hash BLOB)")
    conn.execute("CREATE INDEX IF NOT EXISTS reorg_orphans_height ON reorg_orphans (height)")
    # the timestamp of each fork tip (ReorgScanner.timestamps), it does not change
    conn.execute("CREATE TABLE IF NOT EXISTS reorg_timestamps ("
                 "tip_hash BLOB PRIMARY KEY, timestamp INTEGER)")
    # one row: the main chain peak of the last scan and its header hash, to see if the node DB
    # is still the same chain (not resynced or replaced)
    conn.execute("CREATE TABLE IF NOT EXISTS reorg_scan_state ("
                 "id INTEGER PRIMARY KEY CHECK (id = 0), scanned_height INTEGER, header_hash BLOB)")
    conn.commit()


class ReorgScanner:
    """Find the forks in the node DB: the blocks of full_blocks with in_main_chain = 0.
    The first scan reads the whole table (no index on in_main_chain = 0, ~30 sec cold),
    the next ones only the last blocks, with the height index.
    The state is saved in DB_FULL_NODE after each scan and loaded at the first refresh, so the whole
    table is read only once; it is read again if the saved peak is not in the node's main chain"""
    RESCAN_DEPTH = 64  # a reorg can flip the main chain blocks under the last scanned height

    def __init__(self, db_path=CONF.DB_FULL_NODE):
        self.db_path = db_path
        self.loaded = False  # the saved state was looked for
        self.lock = threading.Lock()
        self._start_lock = threading.Lock()
        self._thread = None
        self.orphans = {}  # header_hash -> (height, prev_hash)
        self.timestamps = {}  # tip_hash -> timestamp, they do not change
        self.scanned_height = None  # main chain peak at the last scan
        self.forks: list[Fork] = []
        self.status = 'not started'
        self.error = None
        self.last_scan = 0

    def is_running(self) -> bool:
        """True while a scan is running (including before the startup thread acquires the lock)"""
        return self.lock.locked() or (self._thread is not None and self._thread.is_alive())

    def start(self) -> bool:
        """Start refresh() in a daemon thread, unless a scan is already running. Returns True when started"""
        with self._start_lock:
            if self.is_running():
                return False
            self._thread = threading.Thread(target=self.refresh, daemon=True, name="reorg preload")
            self._thread.start()
            return True

    def refresh(self):
        """Scan the node DB, one scan at a time. Returns False if a scan is already running"""
        if not self.lock.acquire(blocking=False):
            return False
        try:
            db_conn = get_connection(CONF.DB_BLOCKCHAIN_RO)
            save_conn = get_connection(str(self.db_path))
            try:
                if not self.loaded:
                    self.status = 'loading the saved forks'
                    create_full_node_db(save_conn)
                    self._load(db_conn, save_conn)
                    self.loaded = True
                self.status = 'scanning the whole node DB' if self.scanned_height is None else 'scanning the last blocks'
                from_height = self._scan(db_conn)
                self._save(db_conn, save_conn, from_height)
            finally:
                db_conn.close()
                save_conn.close()
            self.error = None
            self.status = 'done'
        except Exception as e:
            UTILS.logging_traceback("REORG SCANNER")
            self.error = f"reorg scan error: {e}"
            self.status = 'error'
        finally:
            self.last_scan = time.time()
            self.lock.release()
        return True

    def _scan(self, db_conn):
        peak = db_conn.execute("SELECT max(height) FROM full_blocks WHERE in_main_chain = 1").fetchone()[0] or 0
        if self.scanned_height is None:
            from_height = None
            rows = db_conn.execute("SELECT header_hash, prev_hash, height FROM full_blocks "
                                   "WHERE in_main_chain = 0").fetchall()
            orphans = {}
        else:
            from_height = max(self.scanned_height - self.RESCAN_DEPTH, 0)
            rows = db_conn.execute("SELECT header_hash, prev_hash, height FROM full_blocks "
                                   "WHERE height > ? AND in_main_chain = 0", (from_height,)).fetchall()
            # the blocks above from_height are read again, also the ones back in the main chain
            orphans = {h: v for h, v in self.orphans.items() if v[0] <= from_height}
        for header_hash, prev_hash, height in rows:
            orphans[bytes(header_hash)] = (height, bytes(prev_hash))

        forks = self._build_forks(orphans, db_conn)

        self.orphans = orphans
        self.forks = forks
        self.scanned_height = peak
        return from_height

    def _build_forks(self, orphans, db_conn=None) -> list[Fork]:
        # a fork for each orphan that is not the parent of another orphan
        parents = {prev_hash for height, prev_hash in orphans.values() if prev_hash in orphans}
        forks = []
        for tip_hash, (tip_height, prev_hash) in orphans.items():
            if tip_hash in parents:
                continue
            count = 1
            base_height = tip_height
            while prev_hash in orphans:
                base_height, prev_hash = orphans[prev_hash]
                count += 1
            fork = Fork(tip_hash, tip_height, base_height - 1, count)
            if tip_hash not in self.timestamps and db_conn is not None:
                self.timestamps[tip_hash] = self._timestamp_at(db_conn, tip_height)
            fork.timestamp = self.timestamps.get(tip_hash)
            forks.append(fork)
        forks.sort(key=lambda f: f.tip_height, reverse=True)
        return forks

    def fork_blocks(self, fork: Fork) -> list:
        """The header hashes of the blocks of a fork, from its tip down to the first one"""
        blocks, block = [], fork.tip_hash
        while block in self.orphans and len(blocks) < fork.orphaned_blocks:
            blocks.append(block)
            block = self.orphans[block][1]
        return blocks or [fork.tip_hash]

    @staticmethod
    def _main_chain_hash(db_conn, height):
        row = db_conn.execute("SELECT header_hash FROM full_blocks WHERE height = ? AND in_main_chain = 1",
                              (height,)).fetchone()
        return bytes(row[0]) if row else None

    def _load(self, db_conn, save_conn):
        """The state of the last run, if its peak is still in the main chain of the node DB"""
        row = save_conn.execute("SELECT scanned_height, header_hash FROM reorg_scan_state WHERE id = 0").fetchone()
        if row is None or row[0] is None:
            return
        scanned_height, header_hash = row
        if header_hash is None or self._main_chain_hash(db_conn, scanned_height) != bytes(header_hash):
            return  # another chain (resynced or replaced node DB): scan it all again
        orphans = {bytes(h): (height, bytes(prev))
                   for h, height, prev in save_conn.execute("SELECT header_hash, height, prev_hash FROM reorg_orphans")}
        timestamps = {bytes(h): t for h, t in save_conn.execute("SELECT tip_hash, timestamp FROM reorg_timestamps")}
        self.timestamps = timestamps
        self.orphans = orphans
        self.forks = self._build_forks(orphans)
        self.scanned_height = scanned_height

    def _save(self, db_conn, save_conn, from_height):
        """Write the scan: all the orphans after a whole scan, else the ones above from_height"""
        with save_conn:
            if from_height is None:
                save_conn.execute("DELETE FROM reorg_orphans")
                rows = self.orphans.items()
            else:
                save_conn.execute("DELETE FROM reorg_orphans WHERE height > ?", (from_height,))
                rows = [(h, v) for h, v in self.orphans.items() if v[0] > from_height]
            save_conn.executemany("INSERT OR REPLACE INTO reorg_orphans (header_hash, height, prev_hash) "
                                  "VALUES (?, ?, ?)", [(h, height, prev) for h, (height, prev) in rows])
            save_conn.executemany("INSERT OR IGNORE INTO reorg_timestamps (tip_hash, timestamp) VALUES (?, ?)",
                                  list(self.timestamps.items()))
            save_conn.execute("INSERT OR REPLACE INTO reorg_scan_state (id, scanned_height, header_hash) "
                              "VALUES (0, ?, ?)",
                              (self.scanned_height, self._main_chain_hash(db_conn, self.scanned_height)))

    @staticmethod
    def _timestamp_at(db_conn, height):
        """Timestamp of the main chain transaction block at height or the closest one under it"""
        rows = db_conn.execute("SELECT block_record FROM full_blocks WHERE in_main_chain = 1 "
                               "AND height <= ? AND height > ? ORDER BY height DESC",
                               (height, height - 50)).fetchall()
        for (raw,) in rows:
            timestamp = BlockRecord.from_bytes(raw).timestamp
            if timestamp is not None:
                return int(timestamp)
        return None


REORG_SCANNER = ReorgScanner()


class DataChunkLoader:
    def __init__(self, db_path: str, table_name: str, chunk_size: int, fetch_fun: callable,
                 fetch_first_last_count_fun: callable, offset: int = 0, sorting_column=None,
                 row_offset=False, filters={}, data_struct=None, count_later=False):
        """offset = distance from the beging of the array of elements
           filters = a dic with filter and value. EG. {'pk_state_id': 2, 'other_filter': 'yellow'}
           row_offset: bool; use the row number to select item, instead of the value of the sorting column (NOT IMPLEMENTED: at the moment
           this behaviour is granted by soting_column=None)
           it is supposed that the chunk is small enough to not degrade performance using not indexed filters
           count_later: the first rows are ready at once (1 ms), total_row_count is only theirs until the
           caller runs count() (a second for millions of rows)"""

        self.db_path = db_path
        conn = self.create_sql_conneciton()

        self.table_name = table_name
        self.total_row_count = None
        #self.idx_last_item = None  # if there are double elements, this it could be different from the total row count
        self.last_item = None  # raw values of the last item. If double, only the first one is taken
        self.sorting_column = sorting_column
        self.lock = threading.Lock()
        self.current_offset: int = offset
        self.chunk_size: int = chunk_size
        self.chunk_arena_size = 5  # n. of chunks kept in memory
        self.chunk_arena: list[Chunk] = [None] * self.chunk_arena_size
        self.main_chunk_pointer: int = 0
        #self.fetcher = make_sql_fetcher(table_name, self.sorting_column)
        #self.fetcher_first_last = make_sql_fetcher_first_last_element(table_name, self.sorting_column)
        self.fetcher = fetch_fun
        self.fetcher_first_last_count = fetch_first_last_count_fun
        ### TODO: move the struct conversion in the FetchMaker
        self.data_struct = data_struct
        #self.filters = filters

        self.update_loader_thread = None

        if not count_later:
            self.count(conn)

        # fetch_main chunk
        self.chunk_arena[self.main_chunk_pointer] = self.fetch_chunk(conn, self.current_offset)
        if (self.current_offset - self.chunk_size) >= 0:
            pre_chunk_pointer = (self.main_chunk_pointer - 1) % self.chunk_arena_size
            self.chunk_arena[pre_chunk_pointer] = self.fetch_chunk(conn, self.current_offset - self.chunk_size)
        post_chunk_pointer = (self.main_chunk_pointer + 1) % self.chunk_arena_size
        self.chunk_arena[post_chunk_pointer] = self.fetch_chunk(conn, self.current_offset + self.chunk_size)
        if count_later:
            self.total_row_count = self.get_current_chunk().first_idx + sum(
                item is not None for i in (self.main_chunk_pointer, post_chunk_pointer) for item in self.chunk_arena[i].data)

        conn.close()

    def count(self, conn=None):
        """The rows of the table and the last one, in one read"""
        own = conn is None
        conn = self.create_sql_conneciton() if own else conn
        try:
            total_row_count, _, last_item = self.fetcher_first_last_count(conn)
        finally:
            if own:
                conn.close()
        with self.lock:
            self.total_row_count = total_row_count
            self.last_item = last_item or None

    def create_sql_conneciton(self):
        return sqlite3.connect(self.db_path, uri=True, timeout=SQL_TIMEOUT)

    def update_offset(self, offset: int):
        with self.lock:
            self.current_offset = offset

        # check if the new offset is still in the cache, if not fetch it
        current_chunk_idx = self.get_current_chunk().chunk_idx
        new_current_chunk_idx = self.current_offset // self.chunk_size

        # update cache if outside
        if abs(current_chunk_idx - new_current_chunk_idx) > 1:
            conn = self.create_sql_conneciton()

            # fetch the whole chunk
            ##fetched_chunk = self.fetch_chunk(conn, self.current_offset)

            # fetch the only the offset item in the chunk
            try:
                fetched_chunk = self.fetch_only_current_offset(conn)
            finally:
                conn.close()

            with self.lock:
                self.main_chunk_pointer = 2  # arbitrarly start from the middle chunk
                self.chunk_arena[self.main_chunk_pointer] = fetched_chunk

    # probably it is very slow
    def update_total_row_count(self, conn):
        total_row_count, _, _ = self.fetcher_first_last_count(conn)
        with self.lock:
            self.total_row_count = total_row_count
        return total_row_count

    #def update_idx_last_item(self, conn):
    #    """ Return the highest value of the sorted columns, it can differs from 
    #    the total_row_count in case of double entries"""
    #    self.idx_last_item = self.fetcher(conn, 1, 1, self.filters, 'DESC')
    #    return self.idx_last_item

    def update_last_item(self, conn):
        _, _, last_item = self.fetcher_first_last_count(conn)
        if last_item:
            with self.lock:
                self.last_item = last_item
        else:
            self.last_item = None
        return self.last_item

    def fetch_db(self, conn, start, count):
        return self.fetcher(conn, start, count)

    def fetch_chunk(self, conn, data_index):
        chunk_idx = data_index // self.chunk_size
        chunk_first_idx = chunk_idx * self.chunk_size
        # chunk_last_idx = chunk_first_idx + self.chunk_size
        data = self.fetch_db(conn, chunk_first_idx, self.chunk_size)
        ### TODO: move the struct conversion in the FetchMaker
        if self.data_struct is not None:
            sturctured_data = []
            for d in data:
                sturctured_data.append(self.data_struct(d))
            data = sturctured_data

        return Chunk(chunk_idx, chunk_first_idx, self.chunk_size, data)

    def fetch_only_current_offset(self, conn):
        chunk_idx = self.current_offset // self.chunk_size
        chunk_first_idx = chunk_idx * self.chunk_size

        data_offset = self.fetch_db(conn, self.current_offset, 1)
        if self.data_struct is not None:
            data_offset = self.data_struct(data_offset[0])

        data = [None] * self.chunk_size
        offset_local_idx = self.current_offset - chunk_first_idx
        data[offset_local_idx] = data_offset

        return Chunk(chunk_idx, chunk_first_idx, self.chunk_size, data)


    def update_current_chunk_pointer(self):
        current_chunk_idx = self.get_current_chunk().chunk_idx
        new_current_chunk_idx = self.current_offset // self.chunk_size

        if abs(current_chunk_idx - new_current_chunk_idx) > 1:
            raise ValueError("The offset is not in a consecutive chunk")

        if self.current_offset // self.chunk_size > current_chunk_idx:
            self.main_chunk_pointer = (self.main_chunk_pointer + 1) % self.chunk_arena_size
        elif self.current_offset // self.chunk_size < current_chunk_idx:
            self.main_chunk_pointer = (self.main_chunk_pointer - 1) % self.chunk_arena_size


    def get_current_item(self):
        with self.lock:
            current_chunk_idx = self.get_current_chunk().chunk_idx
            if self.current_offset // self.chunk_size > current_chunk_idx:
                self.main_chunk_pointer = (self.main_chunk_pointer + 1) % self.chunk_arena_size
            elif self.current_offset // self.chunk_size < current_chunk_idx:
                self.main_chunk_pointer = (self.main_chunk_pointer - 1) % self.chunk_arena_size

            data_idx = self.current_offset % self.chunk_size
            return self.get_current_chunk().data[data_idx]

    def get_item_by_idx(self, idx):
        with self.lock:
            chunk_idx = idx // self.chunk_size
            # check if the chunk is in the cache
            for i in self.chunk_arena:
                if i is not None and chunk_idx == i.chunk_idx:
                    data_idx = idx % self.chunk_size
                    return i.data[data_idx]
            return None

    def get_items_hot_chunks(self):
        """Return (data, chunk_idx, n_chunks) where:
        chunk_idx: is the index of the first valid chunk"""
        with self.lock:
            current_chunk: Chunk = self.get_current_chunk()
            pre_chunk: Chunk = self.chunk_arena[(self.main_chunk_pointer - 1) % self.chunk_arena_size]
            post_chunk: Chunk = self.chunk_arena[(self.main_chunk_pointer + 1) % self.chunk_arena_size]

            data = []
            chunk_idx = None
            if pre_chunk and pre_chunk.chunk_idx < current_chunk.chunk_idx:
                data.extend(pre_chunk.data)
                chunk_idx = pre_chunk.chunk_idx
            else:
                chunk_idx = current_chunk.chunk_idx
            data.extend(current_chunk.data)
            if post_chunk:
                data.extend(post_chunk.data)

            # data is a new list; the items are shared, the band only reads them
            return data, chunk_idx * self.chunk_size

    def start_updater_thread(self):
        """Start update_loader in a thread. Return False if one is still running"""
        with self.lock:
            if self.update_loader_thread is None or not self.update_loader_thread.is_alive():
                self.update_loader_thread = threading.Thread(target=self.update_loader, daemon=True)
                self.update_loader_thread.start()
                return True
            return False

    def is_complete(self, chunk: Chunk):
        """The chunk has all its items, up to the last item of the table: a chunk past the
        end (e.g. the one with the peak) is never full. A chunk with no rows yet is not
        complete: while the node syncs, the RPC peak can enter a new chunk before the DB
        has its rows, and the chunk must be read again later"""
        if chunk is None:
            return False
        if self.total_row_count is None:
            return chunk.is_full()
        expected = min(self.chunk_size, self.total_row_count - chunk.first_idx)
        if expected <= 0:
            return False
        return all(item is not None for item in chunk.data[:expected])

    def update_loader(self):
        conn = self.create_sql_conneciton()
        self.update_total_row_count(conn)

        # read chunks data
        with self.lock:
            # update total row and current chunk
            self.update_current_chunk_pointer()
            current_chunk: Chunk = self.get_current_chunk()

            current_chunk_pointer = self.main_chunk_pointer % self.chunk_arena_size
            pre_chunk_pointer = (self.main_chunk_pointer - 1) % self.chunk_arena_size
            post_chunk_pointer = (self.main_chunk_pointer + 1) % self.chunk_arena_size

            pre_chunk: Chunk = self.chunk_arena[pre_chunk_pointer]
            post_chunk: Chunk = self.chunk_arena[post_chunk_pointer]

        if current_chunk is None:
            raise ValueError("can we be None? the chunk is None")

        # current chunk, fetch again if not complete
        if not self.is_complete(current_chunk):
            fetched_chunk = self.fetch_chunk(conn, self.current_offset)
            if fetched_chunk is None:
                pass
            with self.lock:
                self.chunk_arena[current_chunk_pointer] = fetched_chunk

        # add logic to deal with empty chunks
        # post chunk
        if not self.is_complete(post_chunk) or current_chunk.chunk_idx + 1 != post_chunk.chunk_idx:
            fetched_chunk = self.fetch_chunk(conn, self.current_offset + self.chunk_size)
            with self.lock:
                self.chunk_arena[post_chunk_pointer] = fetched_chunk

        # pre chunk, do not fetch if we are at the beginning
        if current_chunk.chunk_idx > 0:
            if not self.is_complete(pre_chunk) or current_chunk.chunk_idx - 1 != pre_chunk.chunk_idx:
                fetched_chunk = self.fetch_chunk(conn, self.current_offset - self.chunk_size)
                with self.lock:
                    self.chunk_arena[pre_chunk_pointer] = fetched_chunk
        conn.close()

    def get_current_chunk(self):
        return self.chunk_arena[self.main_chunk_pointer]



if __name__ == "__main__":


    # hash

    db_path = "/mnt/chiaDB/mainnet/db/blockchain_v2_mainnet.sqlite"
    # read only read
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)

    height = 8568188
    query = "SELECT block FROM full_blocks WHERE height = ?"
    cursor = conn.cursor()
    cursor.execute(query, (height,))
    row = cursor.fetchall()

    print(row)
    print(len(row))
    exit()


    hash = "0x186c2aeb854c599627c4c7268a7e3f99bae52bde15768093aa6cf7a0642f65e5"
    hash = "186c2aeb854c599627c4c7268a7e3f99bae52bde15768093aa6cf7a0642f65e5"
    hash = bytes32.fromhex(hash)
    table = 'full_blocks'
    sorting_column = 'height'
    fetcher = make_sql_fetcher(table, sorting_column)
    obj = fetcher(conn, 0, 12_000_000, filters={'header_hash': hash})
    #obj = fetcher(conn, 0, 2, filters={'height': 100})
    print(obj)
    fetcher = make_sql_fetcher(table)
    obj = fetcher(conn, 0, 1, filters={'header_hash': hash})
    print(len(obj))
    print(obj)

    #test NFT
    coins = [
        ('1aefa2cd07cf5fd091f68226f9fc76acebb926d256f30e0a623bf7e41d0a5d8b', 6048761),  # orange with no delegated at the end
        ('40c6b2e7b86991873f63367102ad72224a42108bb6318da8d901e32637c99adb', 5868512),
        ('64be88280bca492c4729ddfc8bb00c17c6f25413cd1ad6754e1973b5c56ab8c9', 8061050),
        ('7781b5651c67fc2917c8fa6967fdb9fd81915a8abef5d34cd0b0e48e447a3f6a', 7714734),  # donald tre
        ('aed02d1208b2c137867f18b86ff7c7236b693f8968b1a10c2c99c5a85c49c777', 6712403),

    ]




    from chia_puzzles_py.programs import CAT_PUZZLE, NFT_STATE_LAYER
    CAT_MOD = PyProgram.from_bytes(CAT_PUZZLE)
    NFT_STATE_LAYER_MOD = PyProgram.from_bytes(NFT_STATE_LAYER)

    print("#############################################")
    print("#############################################")
    print("#############################################")
    print("#############################################")
    print("#############################################")

    for c, s in coins:
        out = RPC.call_rpc_node('get_puzzle_and_solution', coin_id=c, height=s)

        puzzle = PyProgram.fromhex(out['puzzle_reveal'])
        solution = PyProgram.fromhex(out['solution'])

        # 2. Run the puzzle with the solution (returns cost and conditions)
        # The 'run' method executes the CLVM code
        max_cost = 11_000_000_000
        try:
            cost, result = puzzle.run_with_cost(max_cost, solution)
        except Exception as e:
            print(f"Failed to run puzzle: {e}")

        # 3. Parse the result into a list of conditions
        # result is a Program object representing the list of conditions
        for condition in result.as_iter():
            cond_list = condition.as_python()
            opcode = cond_list[0]

            # Check for opcode 51 (CREATE_COIN)
            if opcode == ConditionOpcode.CREATE_COIN:
                # Format: (51 puzzle_hash amount [memos])
                if len(cond_list) > 3:
                    memos = cond_list[3]
                    print(f"Target: {cond_list[1].hex()} | Amount: {int.from_bytes(cond_list[2], 'big')}")
                    for memo in memos:
                        print(f"  -> Found Memo: {memo.hex()}")
                else:
                    print(f"Target: {cond_list[1].hex()} - No memos present.")

        base_mod, args = puzzle.uncurry()
        if base_mod == CAT_MOD:
            print("IT IS A CAT")
        elif base_mod == NFT_STATE_LAYER_MOD:
            print("THIS IS A EWAL NFT")
        else:
            print("Standard or Other... BOOORINGGG")

        name = PUZ.compare_to_known_puzzles(base_mod.get_tree_hash().hex())
        print(name)
        print(puzzle.get_tree_hash().hex())

        unroll_puzzles = PUZ.unroll_puzzle_to_nodes(puzzle)
        print("LEVELLL")
        print("LEVELLL")
        UTILS.print_json(unroll_puzzles)
        print("####LEVELLL'#####")
        print("####LEVELLL'#####")
        names, hashes = PUZ.puzzle_layers(puzzle)

        for n, h in zip(names, hashes):
            print(f"{n.upper()} with hash; {h}")

        puzzle_type, name = PUZ.compare_unrolled_puzzle_to_known_layered_puzzles(hashes)
        print(f"THE NAME: {name}")
        for i in unroll_puzzles:
            print(i)

    def is_hex_bytes(s: str) -> bool:
        if not isinstance(s, str):
            return False
        s = s.removeprefix("0x")
        return len(s) % 2 == 0 and all(c in "0123456789abcdefABCDEF" for c in s)

    def classify_number(s: str):
        if not isinstance(s, str) or not s:
            return "invalid"

        # decimal int (no prefix)
        if s.isdigit():
            return "int"

        # hex (with or without 0x)
        t = s.removeprefix("0x").removeprefix("0X")
        if t and all(c in "0123456789abcdefABCDEF" for c in t):
            return "hex"

        return "invalid"


    hash = "0x186c2aeb854c599627c4c7268a7e3f99bae52bde15768093aa6cf7a0642f65e5"
    print(is_hex_bytes(hash))
    print(classify_number(hash))
    hash = "1234"
    print(is_hex_bytes(hash))
    print(classify_number(hash))
    hash = "186c2aeb854c599627c4c7268a7e3f99bae52bde15768093aa6cf7a0642f65e5"
    print(is_hex_bytes(hash))
    print(classify_number(hash))
    hash = "186c22eb854c599627c4c7268a7e3f99bae52bde15768093aa6cf7a0642f65e5"
    print(3, " ", is_hex_bytes(hash))
    print(classify_number(hash))
    hash = "186c2aeb8k4c599627c4c7268a7e3f99bae52bde15768093aa6cf7a0642f65e5"
    print(is_hex_bytes(hash))
    print(classify_number(hash))
    hash = "186c2aeb854c599627c4c7268a7e3f99bae52bde15768093aa6cf7a0642f65e5"
    hash = bytes32.fromhex(hash)
    print(is_hex_bytes(hash))
    print(classify_number(hash))

    print(obj[0][2])

    fe = FetchMaker.block_first_last_count_fetcher(table, sorting_column)
    print(fe)
    a = fe(conn)
    print(a)
    for i in a:
        print(i)
    print(len(a))



    print("IT IS NOW")
    ACH = 'xch1lv34uumcyg892zrv35rhrx87hu5nx87em7zcag5nc2vjecupkdzspc9xn6'  # only nft
    bram = 'xch1322stwc3cw307dqnry884tu3as7jahzgxkavcqqatetqs3lkl72qhgcd7g'  # only cat
    oran = 'xch1xwapr2g9vd3tl85c8vsdpxqyq686ecqyvt6trmyua3lhcw4tch6qkqfrd0'  # nft and cat

    ACH_bytes: bytes32 = decode_puzzle_hash(bram)
    ACH_bytes: bytes32 = decode_puzzle_hash(oran)
    ACH_bytes: bytes32 = decode_puzzle_hash(ACH)
    print(ACH_bytes.hex())

    blob: bytes = bytes(ACH_bytes)

    #PUZ.unroll_puzzle_to_nodes(program)

    fetcher = FetchMaker.puzzle_hash_fetcher(blob, 'confirmed_index', 0, uint32((2**32) - 1), True)












    #i = fetcher(conn, 0, uint32((2**32) - 1))
    i = fetcher(conn, 0, 1000)


    print(i)
    print("END")
    exit()




    #def print_query_plan(connection, sql, params=()):
    #    print("--- QUERY PLAN ---")
    #    # Prepend the EXPLAIN command
    #    explain_sql = f"EXPLAIN QUERY PLAN {sql}"
    #    
    #    cursor = connection.execute(explain_sql, params)
    #    rows = cursor.fetchall()
    #    
    #    for row in rows:
    #        # row[3] is typically the 'detail' column in SQLite
    #        print(f"| {row[3]}")
    #    print("------------------\n")

    ## Usage with your CTE
    #sql_query = puzzle_hash_base_cte(True, True) + " SELECT * FROM filtered"
    #params = (b'my_puzzle_hash', 1000000, 2000000, b'my_puzzle_hash')

    #print_query_plan(src_conn, sql_query, params)











    a, b, c, _, _ = FetchMaker.get_total_amount_and_type_count_from_puzzle_hash(db_path, blob)
    print(a)
    print(b)
    print(c)
    print("ALLLAOLK")
    #a = FetchMaker.get_coins_by_hint(db_path, blob)

#    with open('watchlist.csv', 'w', newline='') as f:
#        writer = csv.writer(f)
#        # Optional: Add a header row
#        writer.writerow(["confirmed_index", "spent_index", "coinbase", "puzzle_hash", "coin_parent", "amount", "timestamp", "parent_puzzle_hash"])
#        # Write all tuples at once
#        writer.writerows(data)
#
#    print("one")
#    exit()
#

    coin_id = None
    spent_height = None
    fetcher = FetchMaker.puzzle_hash_fetcher(blob, 'confirmed_index', 0, uint32((2**32) - 1), True)
    i = fetcher(conn, 0, 100)
    for a in i:
        if a.spent_block_index != 0:
            print(a)
            spent_height = a.spent_block_index
            print(a.coin.puzzle_hash)
            address = encode_puzzle_hash(a.coin.puzzle_hash, 'xch')
            print(address)


            ########## PART copied from coin hint
            coin_name = UTILS.calc_coin_id(a.coin.parent_coin_info, a.coin.puzzle_hash, a.coin.amount)

            #coin_name = bytes32.from_bytes(i[0])
            spent_height = a.confirmed_block_index
            parent = a.coin.parent_coin_info
            puzzle = a.coin.puzzle_hash
            #amount = int_from_bytes(i[4])
            amount = a.coin.amount

            out = RPC.call_rpc_node('get_puzzle_and_solution', coin_id=parent.hex(), height=spent_height)

            puzzle_program = PyProgram.fromhex(out['puzzle_reveal'])
            solution_program = PyProgram.fromhex(out['solution'])

            # find the puzzle type
            names, hashes = PUZ.puzzle_layers(puzzle_program)

            for n, h in zip(names, hashes):
                print(f"{n.upper()} with hash; {h}")

            puzzle_type, name = PUZ.compare_unrolled_puzzle_to_known_layered_puzzles(hashes)


            # Run the puzzle with the solution (returns cost and conditions)
            max_cost = 11_000_000_000
            try:
                cost, result = puzzle_program.run_with_cost(max_cost, solution)
            except Exception as e:
                print(f"Failed to run puzzle: {e}")

            # result is a Program object representing the list of conditions
            for condition in result.as_iter():
                cond_list = condition.as_python()
                opcode = cond_list[0]

                # Check for opcode 51 (CREATE_COIN)
                if opcode == ConditionOpcode.CREATE_COIN:
                    # Format: (51 puzzle_hash amount [memos])
                    if len(cond_list) > 3:
                        memos = cond_list[3]
                        print(f"Target: {cond_list[1].hex()} | Amount: {int.from_bytes(cond_list[2], 'big')}")
                        for memo in memos:
                            print(f"  -> Found Memo: {memo.hex()}")
                    else:
                        print(f"Target: {cond_list[1].hex()} - No memos present.")

            unrolled = PUZ.unroll_puzzle_to_nodes(puzzle_program)
            UTILS.print_json(unrolled)
            print()
            print(name)

            break

    #print("puzzle")
    #print(parent)
    #print(puzzle)
    #print(amount)
    #import src.UTILStiller as UTILS
    #coin_name = UTILS.calc_coin_id(parent, puzzle, amount)
    #print("coin name")
    #print(coin_name)

    #import src.RPCtiller as RPC
    #import src.PUZZLEtiller as PUZ
    #out = RPC.call_rpc_node('get_puzzle_and_solution', coin_id=coin_name.hex(), height=spent_height)

    #print(out)
    #program = PyProgram.fromhex(out['puzzle_reveal'])
    #puzzle = PUZ.unroll_coin_puzzle_to_puzzle_hashes(program)
    #print(puzzle)
    #puz_name = []
    #for p in puzzle:
    #    puz_name.append(PUZ.compare_to_known_puzzles(p))

    #print("name")
    #print(puz_name)
    #from clvm_tools.binutils import assemble, disassemble
    #dd = disassemble(program)
    #print(dd)
    exit()


    # test ddos db

    table_name = 'full_blocks'
    chunk_size = 30  # height * 2  # to be sure to have at least 2 full screen of data
    offset = 100000  #34000
    sorting_column = 'height'
    filters = {'in_main_chain': 1}
    sqlite_path ="file:/mnt/chiaDB/mainnet_sync/db/blockchain_v2_mainnet.sqlite?mode=ro"
    data_loader: DataChunkLoader = DataChunkLoader(sqlite_path, table_name, chunk_size, offset, filters=filters, sorting_column=sorting_column, data_struct=BlockState)


    last_item = data_loader.get_current_item()
    print(f"last item = {last_item}")

    delta = 160

    for i in range(1000):
        data_loader.update_offset(data_loader.current_offset + delta)
        data_loader.update_loader()
        last_item = data_loader.get_current_item()
        print(f"last item = {last_item}")

        time.sleep(0.01)

    exit()











    #### test rebuild spendbundle info
    ## fee
    ## cost
    ## cost / fee

    # spend_bundle_hash = spend_bundle_hash
    # cost = json_item['cost']
    # fee = json_item['fee']
    #
    # addition_amount = json_item['npc_result']['conds']['addition_amount']
    # removal_amount = json_item['npc_result']['conds']['removal_amount']
    # additions = json_item['additions']
    # removals = json_item['removals']
    # spend_bundle = json_item['spend_bundle']
    # added_coins_count = len(self.additions)
    # removed_coins_count = len(self.removals)
    # fee_per_cost = self.fee / self.cost
    #
    # added_at = time.time()
    # removed_at = None
    # coin_types = None
    # removed_at = None
    # single_coins_with_all_type = None  # list of internal puzzle
    #
    #
    #### test spendbundle db

    with open('mempool_items.json', 'r') as f:
        meme = json.load(f)

    item_ids = list(meme['mempool_items'].keys())
    print(item_ids)
    idx = 0
    item = meme['mempool_items'][item_ids[idx]]
    print(item)

    mempool_item: MempoolItem = MempoolItem(item_ids[idx], item)
    print(mempool_item)
    print(type(mempool_item.spend_bundle))
    sp = SpendBundle.from_json_dict(mempool_item.spend_bundle)
    print("spend")
    print(sp)
    print(type(sp))



#def validate_clvm_and_signature(
#    new_spend: SpendBundle,

#    constants: ConsensusConstants,
#    peak_height: int,
#) -> tuple[SpendBundleConditions, list[tuple[bytes32, GTElement]], float]: ...

    a: SpendBundleConditions = validate_clvm_and_signature(
        sp,
        1000000000,
        DEFAULT_CONSTANTS,
        1000000000
    )

    print(a)
    print("conditions")
    print(a[0])
    a = a[0]
    print("condition cost ", a.condition_cost)
    print("execution cost ", a.execution_cost)
    print("cost ", a.cost)
    print("original cost ", mempool_item.cost)
    print(a.addition_amount)
    print(a.removal_amount)
    print("fee")
    print(a.addition_amount - a.removal_amount)
    print(a.reserve_fee)
    print('other')

    spends = a.spends

    print(f"spend conditions count: {len(spends)}")
    print(spends)
    for i in spends:
        print()
        print(i)
        print(type(i))



    print("recreate spends")

    removals_dict: dict[bytes32, Coin] = {}
    additions_dict: dict[bytes32, Coin] = {}
    addition_amount: int = 0
    removal_amount: int = 0

    for spend in a.spends:
        coin_id = bytes32(spend.coin_id)
        removals_dict[coin_id] = Coin(spend.parent_id, spend.puzzle_hash, spend.coin_amount)
        removal_amount += spend.coin_amount
        spend_additions = []
        for puzzle_hash, amount, _ in spend.create_coin:
            child_coin = Coin(coin_id, puzzle_hash, uint64(amount))
            spend_additions.append(child_coin)
            additions_dict[child_coin.name()] = child_coin
            addition_amount += child_coin.amount

    print(f"type spends {a}")
    print(f"type spend {a.spends[0]}")
    print(f"type create coin {a.spends[0].create_coin}")
    print(f"type create coin [] {a.spends[0].create_coin[0]}")

    print(f"addition amount: {addition_amount}")
    print(f"removal amount: {removal_amount}")
    print(f"removals name: {removals_dict}")
    print(f"fee: {removal_amount - addition_amount}")
    print(f"fee from the mempool item: {mempool_item.fee}")




    print('meta plinto')

    raw_sp = mempool_item.spend_bundle
    new_mem = MempoolItem(raw_json_spendbundle=raw_sp, timestamp=mempool_item.added_at)
    print('original')
    print(mempool_item)
    print("new mem")
    print(new_mem)

    exit()


    conn = sqlite3.connect(DB_SB, timeout=SQL_TIMEOUT)
    sp_db = create_spend_bundle_db(conn)
    print(sp_db)

    with open('./tests/sb_SBX-XCH_swap.json', 'r') as f:
        sp = json.load(f)

    print()
    print('swap transaction')
    sp = SpendBundle.from_json_dict(sp)
    print(sp)

    print("add SB")
    insert_spend_bundle(conn, sp)



    conn.close()
    exit()



    #### test block and double block 

    from CONFtiller import DB_WDB, SQL_TIMEOUT
    from RPCtiller import call_rpc_node
    from time import sleep
    import time
    import traceback
    import multiprocessing
    conn = sqlite3.connect(DB_WDB, timeout=SQL_TIMEOUT)

    # fing the peak
    blockchain_state = call_rpc_node('get_blockchain_state')
    height_last_block = int(blockchain_state['peak']['height'])
    print(f'peak {height_last_block}')

    # test blockchain DB
    db_path = "/mnt/chiaDB/mainnet/db/blockchain_v2_mainnet.sqlite"
    sqlite_path ="file:/mnt/chiaDB/mainnet/db/blockchain_v2_mainnet.sqlite?mode=ro"

    # connection = sqlite3.connect(db_path)
    # read only read
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)

    fetch_item = make_sql_fetcher('full_blocks', sorting_column='height')
    fetch_last_item = make_sql_fetcher_first_last_element('full_blocks', sorting_column='height')

    table_name = 'full_blocks'
    chunk_size = 20  # height * 2  # to be sure to have at least 2 full screen of data
    offset = 4315870 #34000
    sorting_column = 'height'
    filters = {'in_main_chain': 1}

    fe = FetchMaker.block_first_last_count_fetcher(table_name, sorting_column)
    data_loader = DataChunkLoader(sqlite_path, table_name, chunk_size, offset, filters=filters, sorting_column=sorting_column, data_struct=BlockState)

    last_item1 = data_loader.total_row_count
    print(f"row count = {last_item1}")
    #last_item = data_loader.fetch_last_item()
    #print(f"last item = {last_item}")
    #last_item = data_loader.idx_last_item[0][2]
    #print(f"last item height = {last_item}")
    #print(f"last item bd {last_item1} = {last_item}")
    #print(f"fiff = {last_item1 - last_item}")
    #print(f"diff from peak: {last_item1 - height_last_block}")

    a1 = time.perf_counter()
    a = (fetch_last_item(conn, filters, 'DESC'))
    a2 = time.perf_counter()
    b = (fetch_last_item(conn, {}, 'DESC'))
    a3 = time.perf_counter()
    c = (fetch_last_item(conn, filters, 'DESC'))
    a4 = time.perf_counter()

    print(f"t1: {a2-a1}")
    print(f"t2: {a3-a2}")
    print(f"t2: {a4-a3}")
    l = fetch_last_item(conn, {}, 'DESC')
    print(BlockState(l[0], True))



    start = offset
    for i in range(start, start + 10):
        items = fetch_item(conn, i, 2)
        print(f"n. items {len(items)}")
        for m in items:
            b = BlockState(m, True)
            print(f"idx {i} and height {b.height}, hash: {b.header_hash}, {b.weight}")
        print("----")

    print("___________________________")
    curr = conn.cursor()
    query = f"SELECT * FROM full_blocks WHERE height = ?"
    value = [4315872]
    curr.execute(query, value)
    items = curr.fetchall()
    print(f"n. items {len(items)}")
    for m in items:
        b = BlockState(m, True)
        print(f"idx {i} and height {b.height}, hash: {b.header_hash}, {b.weight}")



    block_ranger = make_sql_fetcher("full_blocks", sorting_column="height")
    p1 = time.perf_counter()
    blocks = block_ranger(conn, offset, 10000, filters=filters)
    p2 = time.perf_counter()
    blocks = block_ranger(conn, offset, 10000)
    p3 = time.perf_counter()
    print(f"time 1 {p2 - p1}")
    print(f"time 2 {p3 - p2}")


    p4 = time.perf_counter()
    data_loader.update_total_row_count(conn)
    p5 = time.perf_counter()
    a = get_row_count(conn, 'full_blocks', filters={'in_main_chain': 1})
    p6 = time.perf_counter()
    print(f"time 3 {p5 - p4}")
    print(f"time 4 {p6 - p5}")

    exit()
    for m in blocks:
        b = BlockState(m, False)
        print(f"idx {i} and height {b.height}, hash: {b.header_hash}, {b.weight}")


    # prototype for forks searcher
    import queue
    #block_queue = queue.Queue(maxsize=100_000)
    block_queue = multiprocessing.Queue(maxsize=10_000)
    llock = threading.Lock()

    def load_blocks(lock):

        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, check_same_thread=False)
        size_count = 0
        count = offset
        step = 5_000
        start = time.perf_counter()
        while True:

            p0 = time.perf_counter()
            pre_calc = p0 - start
            p1 = time.perf_counter()
            broks = block_ranger(conn, count, step)
            p2 = time.perf_counter()
            count += step

            for b in broks:
                block_queue.put(b)
            p3 = time.perf_counter()

            size_count += 1
            end = time.perf_counter()
            delta_time = end - start
            #print(f"precalc: {pre_calc}")
            #print(f"db loading: {p2 - p1}")
            #print(f"queueing: {p3 - p2}")
            if size_count % 10 == 0:
                print(f"queue size = {block_queue.qsize()}")
                print(f"tot time: {delta_time}")
                print(f"_____________________________")
            start = end

    #loader_man_thread = threading.Thread(target=load_blocks, args=(llock,), daemon=True)
    loader_man_thread = multiprocessing.Process(target=load_blocks, args=(llock,))
    loader_man_thread.start()


    # offset = 4315870 #34000
    count = offset
    file = "forks.text"
    prev_forked_block = 0
    fork = 0
    diff = 0

    start = time.perf_counter()
    while True:
        c: BlockState = BlockState(block_queue.get(), False)
        if int(c.height) != (count - diff):
            diff += 1
            if prev_forked_block != int(c.height - 1):
                fork += 1
            with open(file, "a") as f:
                f.write(f"height {c.height} count: {count} fork: {fork}\n")
                #raise Exception(f"c height {c.height} count: {count}")

            prev_forked_block = int(c.height)

        if count % 10_000 == 0:
            print('||||||||||||||||')
            print(f"counting: {count}")
            print(f"c height {c.height} count: {count - diff} effective count: {count}")
            print(f"queue size = {block_queue.qsize()}")
            end = time.perf_counter()
            delta_time = end - start
            print(f"tot time processing: {delta_time}")
            start = end
            print('||||||||||||||||')
        if count % 100_000 == 0:
            print(f"c height {c.height} count: {count - diff} effective count: {count}")
            time.sleep(0.01)
        #print(f"c height {c.height} count: {count - diff} effective count: {count}")
        count += 1
        #if count == 4330883:
        #    break

    exit()














    count = offset
    file = "forks.text"
    prev_forked_block = 0
    fork = 0
    diff = 0

    while True:
        c: BlockState = data_loader.get_current_item()
        if int(c.height) != (count - diff):
            diff += 1
            with open(file, "a") as f:
                f.write(f"height {c.height} count: {count} fork: {fork}\n")
                #raise Exception(f"c height {c.height} count: {count}")
            if prev_forked_block != int(c.height - 1):
                fork += 1

            prev_forked_block = int(c.height)

        if count % 100 == 0:
            print(count)
        count += 1
        data_loader.update_offset(count)
        if count % chunk_size == 0:
            data_loader.update_loader()
        if count % 1000 == 0:
            print(f"c height {c.height} count: {count -1}")
            time.sleep(1)
    exit()

    ## one block
    ## fetch all the coins
    ## Define the query
    #query = "SELECT * FROM full_blocks WHERE height = ?"

    #height = 333_222

    ## Execute the query with a parameter
    #cursor = conn.cursor()
    #cursor.execute(query, (height,))

    ## Fetch all matching rows
    #rows = cursor.fetchall()[0]

    #for row in rows:
    #    print(row)
    #    print("|||||||||||")


    #print('rows 6')
    #print(rows[6])
    #fb = FullBlock.from_bytes(zstd.decompress(rows[6]))
    #print_json(fb.to_json_dict())

    #fbJ = fb.to_json_dict()
    #print(fbJ.keys())
    #print(fbJ['reward_chain_block']['challenge_chain_ip_vdf']['output']['data'])

    ## block record
    #br = rows[7]
    #br = BlockRecord.from_bytes(rows[7])
    #print_json(br.to_json_dict())
    #brJ = br.to_json_dict()
    #print(brJ['infused_challenge_vdf_output']['data'])

    #print('show blocks in the chunks')
    #print('_________________________')

    bbs, idx = data_loader.get_items_hot_chunks()
    print(len(bbs))
    for b in bbs:
        print(b)



    offset = height_last_block
    offset = 0
    data_loader = DataChunkLoader(conn, table_name, chunk_size, offset, filters=filters, sorting_column=sorting_column, data_struct=BlockState)
    bbs, idx = data_loader.get_items_hot_chunks()
    print(len(bbs))

    for b in bbs:
        print(b)

    print(f'peak {height_last_block:_}')

    ## one block
    ## fetch all the coins
    ## Define the query
    query = "SELECT * FROM full_blocks WHERE height = ?"
    query = "SELECT * FROM full_blocks  ORDER BY height LIMIT ? OFFSET ?"
    query = "SELECT * FROM full_blocks WHERE height > ? ORDER BY height LIMIT ?;"

    values = (height_last_block,)
    values = (5, 10)
    values = (5, height_last_block - 1000)
    values = (height_last_block + 5, 5)

    # Execute the query with a parameter
    cursor = conn.cursor()
    cursor.execute(query, values)

    # Fetch all matching rows
    rows = cursor.fetchall()

    print(f'peak {height_last_block:_}')
    print(f"values: {values}")
    for row in rows:
        print('row block')
        print(row[0])
        print(row[1])
        print(row[2])

    print('boom')

    conn.close()

    exit()

    # test loading chunks

    def th_update_loader(loader: DataChunkLoader):
        try:
            th_conn = sqlite3.connect(DB_WDB, timeout=SQL_TIMEOUT)
            while True:
                loader.update_loader(th_conn)
                sleep(1.01)
        except Exception:
            traceback.print_exc()

    # row count
    c = get_row_count(conn, "addresses")
    print('row')
    print(type(c))
    print(c)


    # change name of the address table from addresses to address
    fi = retrive_address(conn, 291595168, 1)
    print(fi)

    fo = retrive_address_range(conn, 1, 1, 5)
    print(fo)


    table_name = 'addresses'
    chunk_size = 3
    offset = 0
    #filters = {'pk_state_id': 2,}
    filters = {'pk_state_id': 2, 'hardened': False}
    data_chunk_loader = DataChunkLoader(conn, table_name, chunk_size, offset, filters=filters)

    cu = data_chunk_loader.get_current_item()
    print('current item: ', cu)


    chunks_preloaded = data_chunk_loader.get_items_hot_chunks()[0]
    print("chunks preloaded")
    for e, i in enumerate(chunks_preloaded):
        print(f"{e} - {i}")

    loader_thread = threading.Thread(target=th_update_loader, args=(data_chunk_loader,), daemon=True)
    loader_thread.start()

    for i in range(30):
        cu = data_chunk_loader.get_current_item()
        print(f'{i} - current item: {cu}')
        data_chunk_loader.update_offset(data_chunk_loader.current_offset + 1)
        sleep(0.55)
        #data_chunk_loader.update_loader(conn)
        if i == 20:
            chunks_preloaded = data_chunk_loader.get_items_hot_chunks()[0]
            print("chunks preloaded")
            for e, i in enumerate(chunks_preloaded):
                print(f"{e} - {i}")

    conn.close()





######################## storage ##########################
# EXPLORING: storage (internal/storage.md)
# The space of the DBs and folders (the storage menu), the spend bundle deletes, the compacting
# (VACUUM) and the daily maintenance of the service. A watched bundle (keep = 1) is never deleted.

# the deletes of the spend bundles: what each takes (never a watched bundle)
SB_NEVER_CONFIRMED = ('conflict', 'replaced', 'expired')
SB_DELETES = {
    'never_confirmed_old': "the never confirmed, by age",
    'old': "all, by age",
    'except_watchlist': "everything except watch later",
    'all': "everything (including watch later)",
}
# the keep policy of the spend bundles (setting CONF.SB_KEEP, its time CONF.SB_KEEP_AFTER), applied by
# the daily maintenance; a policy by age is one of the deletes
SB_KEEPS = {
    'everything': "keep everything",
    'never_confirmed_old': "delete the never confirmed",
    'old': "delete every bundle",
}
KEEPS_BY_AGE = ('days', 'never_confirmed_old', 'old', 'unused')  # the policies with a time (SPLASH_KEEPS, SB_KEEPS, CACHE_KEEPS)


def sb_keep() -> str:
    """The keep policy of the spend bundles; without the setting, the old switch (CONF.SB_DELETE_OLD)"""
    keep = CONF.load_setting(CONF.SB_KEEP, None)
    if keep in SB_KEEPS:
        return keep
    return 'never_confirmed_old' if CONF.load_setting(CONF.SB_DELETE_OLD, False) else 'everything'


def sb_keep_days() -> int:
    return keep_after_days(CONF.SB_KEEP_AFTER, CONF.SB_KEEP_DAYS)
SB_DELETE_CHUNK = 2_000  # bundles per transaction: the mempool recorder writes between two


def _sb_delete_where(kind: str, keep_days: float = None):
    """The WHERE of the bundles a delete takes, and its parameters.
    Only 'all' deletes watched bundles (keep = 1); all other deletes preserve them."""
    keep_days = CONF.SB_KEEP_DAYS if keep_days is None else keep_days
    before = time.time() - keep_days * 86400
    if kind == 'never_confirmed_old':
        marks = ', '.join('?' * len(SB_NEVER_CONFIRMED))
        return f"keep = 0 AND first_seen < ? AND status IN ({marks})", (before, *SB_NEVER_CONFIRMED)
    if kind == 'old':
        return "keep = 0 AND first_seen < ?", (before,)
    if kind == 'except_watchlist':
        return "keep = 0", ()
    if kind == 'all':
        return "1 = 1", ()
    raise ValueError(f"unknown spend bundle delete {kind!r}")


def sb_storage_stats(conn, keep_days: float = None) -> dict:
    """What the spend bundles screen shows: bundles by status, full and trimmed, the watched
    ones, and for each delete how many bundles and spends it takes"""
    out = {'by_status': {}, 'full': 0, 'trimmed': 0, 'watched': 0, 'deletes': {}}
    for status, trimmed, keep, count in conn.execute(
            "SELECT status, trimmed, keep, COUNT(*) FROM spend_bundles GROUP BY 1, 2, 3;"):
        out['by_status'][status] = out['by_status'].get(status, 0) + count
        out['trimmed' if trimmed else 'full'] += count
        out['watched'] += count if keep else 0
    for kind in SB_DELETES:
        where, params = _sb_delete_where(kind, keep_days)
        bundles, spends = conn.execute(
            f"SELECT COUNT(*), (SELECT COUNT(*) FROM coin_spends WHERE spend_bundle_id IN "
            f"(SELECT id FROM spend_bundles WHERE {where})) FROM spend_bundles WHERE {where};",
            params + params).fetchone()
        out['deletes'][kind] = {'bundles': bundles, 'spends': spends}
    return out


def delete_spend_bundles(conn, kind: str, keep_days: float = None) -> int:
    """Delete the bundles of a delete (SB_DELETES), with their spends and created coins, never a
    watched one; a chunk per transaction. Returns how many bundles. Does not compact"""
    where, params = _sb_delete_where(kind, keep_days)
    deleted = 0
    while True:
        ids = [r[0] for r in conn.execute(f"SELECT id FROM spend_bundles WHERE {where} LIMIT ?;",
                                          params + (SB_DELETE_CHUNK,))]
        if not ids:
            return deleted
        marks = ', '.join('?' * len(ids))
        with conn:
            for table in ('coin_spends', 'created_coins', 'spend_bundle_groups', 'bundle_solution_actions'):
                conn.execute(f"DELETE FROM {table} WHERE spend_bundle_id IN ({marks});", ids)
            conn.execute(f"UPDATE spend_bundles SET replaced_by = NULL WHERE replaced_by IN ({marks});", ids)
            conn.execute(f"DELETE FROM spend_bundles WHERE id IN ({marks});", ids)
        deleted += len(ids)


WASTE_THREADS = 4  # tables and indexes of a DB read together by unused_bytes
WASTE_KEEP = 600  # s a measure of a DB that changed since is still good (db_waste)
_db_waste = {}  # path -> (its files then, when, (waste, share)), see db_waste


def unused_bytes(path) -> int:
    """The empty space inside the pages of a DB (dbstat: it reads every page), its tables and indexes
    in WASTE_THREADS threads (sqlite reads without the GIL): 1 s for 4.6 GB in memory, a third of one read"""
    def one(name):
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=CONF.SQL_TIMEOUT)
        try:
            return conn.execute("SELECT SUM(unused) FROM dbstat WHERE name = ? AND aggregate = 1;",
                                (name,)).fetchone()[0] or 0
        finally:
            conn.close()
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=CONF.SQL_TIMEOUT)
    try:
        names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE rootpage > 0;")]
    finally:
        conn.close()
    with ThreadPoolExecutor(WASTE_THREADS) as pool:
        return sum(pool.map(one, names + ['sqlite_schema']))


def db_files_state(path) -> tuple:
    """The size and the time of change of a DB file and of its WAL: the same, the DB did not change"""
    return tuple((p.stat().st_mtime_ns, p.stat().st_size) if p.exists() else None
                 for p in (Path(path), Path(f"{path}-wal")))


def db_waste(path, measure: bool = True, fresh: bool = False):
    """(waste, its share) of a DB for the storage screens (db_space), kept while the DB does not change,
    and WASTE_KEEP seconds when it does (the holes change slowly). measure False: only what is kept,
    None without it; fresh: measured now"""
    key, state = str(path), db_files_state(path)
    kept = _db_waste.get(key)
    if kept is not None and not fresh and (kept[0] == state or time.time() - kept[1] < WASTE_KEEP):
        return kept[2]
    if not measure:
        return None
    space = db_space(path)
    _db_waste[key] = (state, time.time(), (space['waste'], space['waste_share']))
    return _db_waste[key][2]


def db_space(path, deep: bool = True) -> dict:
    """The size of a DB file (with its WAL) and its waste: free pages, and with deep the empty
    space inside the pages too (unused_bytes)"""
    path = Path(path)
    wal = Path(f"{path}-wal")
    out = {'file_size': path.stat().st_size, 'wal_size': wal.stat().st_size if wal.exists() else 0}
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=CONF.SQL_TIMEOUT)
    try:
        page_size = conn.execute("PRAGMA page_size;").fetchone()[0]
        size = page_size * conn.execute("PRAGMA page_count;").fetchone()[0]
        waste = page_size * conn.execute("PRAGMA freelist_count;").fetchone()[0]
        if deep:
            waste += unused_bytes(path)
    finally:
        conn.close()
    out['waste'] = waste
    out['waste_share'] = waste / size if size else 0
    return out


def needs_compacting(space: dict) -> bool:
    return space['waste'] > CONF.COMPACT_MIN_BYTES and space['waste_share'] > CONF.COMPACT_SHARE


def compact_db(path) -> tuple:
    """VACUUM a DB (it rewrites the file without the holes), then empty the WAL. It holds the
    write lock for the time it takes: a writer waits (SQL_TIMEOUT). Returns (size before, after)"""
    path = Path(path)
    before = path.stat().st_size
    conn = sqlite3.connect(path, timeout=CONF.SQL_TIMEOUT)
    try:
        conn.execute("VACUUM;")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
    finally:
        conn.close()
    after = path.stat().st_size
    _db_waste.pop(str(path), None)
    record_maintenance(path, compacted_at=time.time(), before=before, after=after)
    return before, after


def load_maintenance() -> dict:
    """CONF.MAINTENANCE_FILE: {'last_run': time, 'last_result': text, 'dbs': {path: {...}}}"""
    try:
        with open(CONF.MAINTENANCE_FILE) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


_MAINTENANCE_LOCK = threading.Lock()


def record_maintenance(db_path=None, **values):
    """Write in CONF.MAINTENANCE_FILE: the values of one DB, or of the whole run without db_path"""
    with _MAINTENANCE_LOCK:
        data = load_maintenance()
        if db_path is None:
            data.update(values)
        else:
            data.setdefault('dbs', {}).setdefault(str(db_path), {}).update(values)
        UTILS.write_json_atomic(CONF.MAINTENANCE_FILE, data)


def maintained_dbs(folder=None) -> list:
    """The DBs the daily maintenance may compact: every DB of the folder but the cache DB (4.4 GB:
    about a minute and as much free disk again), which is compacted by hand only"""
    folder = Path(folder or CONF.DB_FOLDER)
    cache = Path(CONF.DB_CACHED_BLOCKCHAIN).name
    return sorted(p for p in folder.glob('*.db') if p.name != cache)


def daily_maintenance(folder=None, report=print) -> list:
    """The daily maintenance of the service: the spend bundles by their keep policy (sb_keep, keep
    everything by default), the Splash offers by their keep policy
    (CONF.SPLASH_OFFERS_KEEP, keep everything by default), then the compacting of each DB that wastes more
    than COMPACT_SHARE and COMPACT_MIN_BYTES, then the trim of the Splash log (CONF.SPLASH_LOG_MAX).
    Returns the lines it reported"""
    lines = []

    def say(text):
        lines.append(text)
        report(text)

    sb_policy = sb_keep()
    sb_path = Path(CONF.DB_SB) if folder is None else Path(folder) / Path(CONF.DB_SB).name
    if sb_policy != 'everything' and sb_path.exists():
        conn = sqlite3.connect(sb_path, timeout=CONF.SQL_TIMEOUT)
        try:
            days = sb_keep_days()
            n = delete_spend_bundles(conn, sb_policy, keep_days=days)
            say(f"spend bundles: {n:,} deleted ({keep_label(SB_KEEPS, sb_policy, days)})")
        except sqlite3.Error as e:
            say(f"spend bundles not deleted: {e}")
        finally:
            conn.close()
    cache_policy = cache_keep()
    cache_path = Path(CONF.DB_CACHED_BLOCKCHAIN) if folder is None else Path(folder) / Path(CONF.DB_CACHED_BLOCKCHAIN).name
    if cache_policy != 'everything' and cache_path.exists():
        conn = get_connection(cache_path)
        try:
            days = cache_keep_days()
            targets = cache_addresses_to_delete(conn, cache_policy, days=days)
            if targets:
                n = delete_cache_addresses(conn, targets, vacuum=False)
                say(f"cache blockchain DB: {n:,} addresses deleted ({keep_label(CACHE_KEEPS, cache_policy, days)})")
        except sqlite3.Error as e:
            say(f"cache blockchain DB not cleaned: {e}")
        finally:
            conn.close()
    keep = CONF.load_setting(CONF.SPLASH_OFFERS_KEEP, 'everything')
    if keep != 'everything':
        splash_path = CONF.DB_SPLASH if folder is None else Path(folder) / Path(CONF.DB_SPLASH).name
        if Path(splash_path).exists():
            conn = splash_connection(splash_path)
            try:
                days = splash_keep_days()
                n = delete_splash_offers(conn, keep, days=days)
                if n:
                    say(f"Splash offers: {n:,} deleted ({keep_label(SPLASH_KEEPS, keep, days)})")
            except sqlite3.Error as e:
                say(f"Splash offers not deleted: {e}")
            finally:
                conn.close()
    for path in maintained_dbs(folder):
        try:
            space = db_space(path)
            if not needs_compacting(space):
                continue
            before, after = compact_db(path)
            say(f"{path.name}: compacted, {UTILS.human_bytes(before)} -> {UTILS.human_bytes(after)}")
        except (OSError, sqlite3.Error) as e:
            say(f"{path.name}: not compacted: {e}")
    # the log of the folder maintained: a test with its own folder never trims the real one
    splash_log = CONF.SPLASH_LOG if folder is None else Path(folder) / CONF.SPLASH_LOG.parent.name / CONF.SPLASH_LOG.name
    removed = UTILS.trim_log(splash_log, CONF.SPLASH_LOG_MAX, CONF.SPLASH_LOG_KEEP)
    if removed:
        say(f"Splash log: trimmed, {UTILS.human_bytes(removed)} removed")
    record_maintenance(last_run=time.time(), last_result='; '.join(lines) or 'nothing to do')
    try:
        rows = storage_rows(folder=folder, include_chia=(folder is None))
        record_size_snapshots({r['path']: r['size'] for r in rows})
    except (OSError, sqlite3.Error):
        pass
    return lines


FREE_SPACE_RED = 10_000_000_000     # 10 GB (base-1000, matches UTILS.human_bytes)
FREE_SPACE_YELLOW = 50_000_000_000  # 50 GB
CHIA_GENESIS_TS = 1616112000        # 2021-03-19 UTC
SIZE_SNAPSHOT_MIN_GAP = 12 * 3600   # record at most one snapshot per 12 hours
SIZE_SNAPSHOT_KEEP = 35 * 86400     # keep 35 days of daily snapshots


def disk_free_bytes(path=None):
    """Free bytes on the filesystem containing path (default: CONF.DB_FOLDER), or None on error."""
    try:
        return shutil.disk_usage(Path(path or CONF.DB_FOLDER)).free
    except OSError:
        return None


def _sqlite_file_size(path: Path) -> int:
    """Size of a SQLite file plus its -wal and -shm sidecars, without opening the DB."""
    total = 0
    for candidate in (path, Path(f'{path}-wal'), Path(f'{path}-shm')):
        try:
            total += candidate.stat().st_size
        except OSError:
            pass
    return total


def chia_storage_entries() -> list:
    """Existing Chia node DBs and data folders: list of (group, name, path)."""
    bc_path = Path(CONF.blockchain_db_path)
    root = Path(CONF.DEFAULT_ROOT_PATH)
    candidates = (
        ('chia', 'blockchain DB', bc_path),
        ('chia', 'height-to-hash', bc_path.parent / 'height-to-hash'),
        ('chia', 'wallet DB', root / 'wallet' / 'db'),
        ('chia', 'Chia logs', root / 'log'),
        ('chia', 'DataLayer DB', root / 'data_layer' / 'db'),
    )
    return [(g, name, p) for g, name, p in candidates if p.exists()]


def record_size_snapshots(sizes: dict, now: float = None):
    """Record daily size snapshots in CONF.MAINTENANCE_FILE under 'size_history'.
    Only appends if no snapshot exists or the last one is >= 12 h old; prunes entries > 35 days old."""
    if not sizes:
        return
    now = time.time() if now is None else now
    cutoff = int(now - SIZE_SNAPSHOT_KEEP)
    with _MAINTENANCE_LOCK:
        data = load_maintenance()
        history = data.get('size_history')
        if not isinstance(history, dict):
            history = {}
        changed = False
        for path_str, size in sizes.items():
            entries = history.get(path_str)
            if not isinstance(entries, list):
                entries = []
            pruned = [e for e in entries if isinstance(e, list) and len(e) == 2 and e[0] >= cutoff]
            if len(pruned) != len(entries):
                changed = True
            if not pruned or (now - pruned[-1][0]) >= SIZE_SNAPSHOT_MIN_GAP:
                pruned.append([int(now), int(size)])
                changed = True
            history[path_str] = pruned
        if changed:
            data['size_history'] = history
            UTILS.write_json_atomic(CONF.MAINTENANCE_FILE, data)


_DB_SPAN_QUERIES = {
    'DBiller_spend_bundles.db': 'SELECT MIN(first_seen), MAX(first_seen) FROM spend_bundles',
    'DBiller_splash_offers.db': 'SELECT MIN(first_seen), MAX(first_seen) FROM splash_offers',
    'DBiller_nodes.db': 'SELECT MIN(first_seen), MAX(seen) FROM nodes',
    'DBiller_events.db': 'SELECT MIN(created_at), MAX(created_at) FROM events',
}
_CHAIN_HISTORY_DBS = ('DBiller_puzzles.db', 'DBiller_prices.db', 'DBiller_tails.db')


def estimate_7d_growth(path, size: int, is_db: bool, group: str, history: list, now: float = None) -> tuple:
    """Return (delta_bytes_per_7d, is_estimated). Uses recorded snapshots when at least 1 day old;
    otherwise computes a best-effort estimate marked estimated=True."""
    now = time.time() if now is None else now
    if history:
        candidates = [
            e for e in history
            if isinstance(e, list) and len(e) == 2 and 86400 <= (now - e[0]) <= 14 * 86400
        ]
        if candidates:
            old_ts, old_size = min(candidates, key=lambda e: abs((now - e[0]) - 7 * 86400))
            elapsed_days = (now - old_ts) / 86400.0
            scaled = int(round((size - old_size) * 7.0 / elapsed_days))
            return scaled, elapsed_days < 6.5

    if size == 0:
        return 0, True

    p = Path(path)
    if group == 'chia' and p == Path(CONF.blockchain_db_path):
        age_days = max(1.0, (now - CHIA_GENESIS_TS) / 86400.0)
        return int(size * 7.0 / age_days), True

    if p.is_dir():
        week_ago = now - 7 * 86400
        recent = 0
        for root, _, files in os.walk(p):
            for name in files:
                try:
                    st = os.lstat(os.path.join(root, name))
                    if st.st_mtime >= week_ago:
                        recent += st.st_size
                except OSError:
                    pass
        return recent, True

    if p.is_file():
        try:
            st = p.stat()
            last_mod = st.st_mtime
            wal = Path(f'{p}-wal')
            if wal.exists():
                last_mod = max(last_mod, wal.stat().st_mtime)
            if now - last_mod > 7 * 86400:
                return 0, True
        except OSError:
            return None, True

        query = _DB_SPAN_QUERIES.get(p.name)
        if query:
            try:
                conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=1)
                try:
                    row = conn.execute(query).fetchone()
                finally:
                    conn.close()
                if row and row[0] is not None and row[1] is not None and row[1] > row[0]:
                    span_days = max(1.0, (row[1] - row[0]) / 86400.0)
                    return int(size * 7.0 / span_days), True
            except sqlite3.Error:
                pass

        if p.name in _CHAIN_HISTORY_DBS:
            age_days = max(1.0, (now - CHIA_GENESIS_TS) / 86400.0)
            return int(size * 7.0 / age_days), True

        age_days = max(7.0, (now - st.st_ctime) / 86400.0)
        return int(size * 7.0 / age_days), True

    return None, True


def format_growth(delta, estimated: bool = False) -> str:
    """Format a 7-day growth delta for display."""
    if delta is None:
        return '-'
    if delta == 0:
        return "0 B"
    if delta > 0:
        return f"+{UTILS.human_bytes(delta)}"
    return UTILS.human_bytes(delta)


def storage_name_sort_key(row: dict) -> tuple:
    """Folder-shaped sort key for disk use overview: groups db/*.db together first, then db/
    subfolders, logs/, resources/, and chia/ by parent directory."""
    p = Path(row['path'])
    parts = tuple(part.casefold() for part in p.parts)
    if row.get('group') == 'chia':
        return (3, 0, parts[:-1], row['name'].casefold())
    if parts and parts[0] == 'db':
        if row.get('is_db'):
            return (0, 0, (), row['name'].casefold())
        sub = parts[1:-1] if len(parts) > 2 else parts[1:]
        return (0, 1, sub, row['name'].casefold())
    if parts and parts[0] == 'logs':
        return (1, 0, parts[1:-1], row['name'].casefold())
    if parts and parts[0] == 'resources':
        return (2, 0, parts[1:-1], row['name'].casefold())
    return (4, 0, parts[:-1], row['name'].casefold())


def folder_size(path) -> int:
    """The bytes of every file under a folder (or of one file); 0 when it is missing"""
    path = Path(path)
    if path.is_file():
        return path.stat().st_size
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


# the folders of the disk use screen besides the DBs: (group, name, path)
STORAGE_FOLDERS = (
    ('db', 'chia log archive', CONF.DB_FOLDER / 'chia_log'),
    ('db', 'user files', CONF.USER_DIR),
    ('logs', 'logs', Path('logs')),
    ('logs', 'Splash log', CONF.SPLASH_LOG),
    ('catalog', 'git clones', CONF.PUZZLE_DATA_DIR / 'repo_sources'),
    ('catalog', 'built puzzles', CONF.PUZZLE_DATA_DIR / 'build'),
    ('catalog', 'catalog files', Path('resources/puzzles/catalog')),
    ('catalog', 'chain scan', CONF.CHAIN_SCAN_DIR),
    ('catalog', 'harvested puzzles', Path(CONF.PUZZLE_HARVESTING_DIR)),
)


def storage_rows(folder=None, fresh: bool = False, show=None, include_chia: bool = None) -> list:
    """The rows of the disk use overview screen: a dict per DB (with its waste and last compacting),
    per folder of STORAGE_FOLDERS, and (when include_chia, default when folder is None) Chia's own
    DBs and logs; biggest first in each group. show(rows): called with the sizes (a few ms), then
    after each DB measured (db_waste, the small ones first; fresh: all again); a DB still to measure
    has 'measuring'. Also attaches 7-day growth and records daily snapshots."""
    if include_chia is None:
        include_chia = (folder is None)
    folder = Path(folder or CONF.DB_FOLDER)
    maint = load_maintenance()
    compacted = maint.get('dbs', {})
    size_history = maint.get('size_history', {}) if isinstance(maint.get('size_history'), dict) else {}
    now = time.time()
    rows = []
    for path in sorted(folder.glob('*.db')):
        row = {'group': 'db', 'name': path.name, 'path': str(path), 'is_db': True}
        try:
            space = db_space(path, deep=False)
            row['size'] = space['file_size'] + space['wal_size']
            waste = db_waste(path, measure=False, fresh=fresh)
            if waste is None:
                row['measuring'] = True
            else:
                row['waste'], row['waste_share'] = waste
        except (OSError, sqlite3.Error) as e:
            row.update(size=folder_size(path), error=str(e))
        row['compacted_at'] = compacted.get(str(path), {}).get('compacted_at')
        rows.append(row)
    for group, name, path in STORAGE_FOLDERS:
        rows.append({'group': group, 'name': name, 'path': str(path), 'is_db': False,
                     'size': folder_size(path)})
    if include_chia:
        bc_path = Path(CONF.blockchain_db_path)
        for group, name, path in chia_storage_entries():
            size = _sqlite_file_size(path) if path == bc_path else folder_size(path)
            rows.append({'group': group, 'name': name, 'path': str(path), 'is_db': False, 'size': size})
    for row in rows:
        delta, estimated = estimate_7d_growth(
            row['path'], row['size'], row['is_db'], row['group'],
            size_history.get(row['path'], []), now=now)
        row['growth_7d'] = delta
        row['growth_estimated'] = estimated
    record_size_snapshots({r['path']: r['size'] for r in rows}, now=now)
    order = {'db': 0, 'logs': 1, 'catalog': 2, 'chia': 3}
    rows.sort(key=lambda r: (order.get(r['group'], 99), -r['size']))
    for i in sorted((i for i, r in enumerate(rows) if r.get('measuring')), key=lambda i: rows[i]['size']):
        if show is not None:
            show(list(rows))
        row = {k: v for k, v in rows[i].items() if k != 'measuring'}
        try:
            row['waste'], row['waste_share'] = db_waste(row['path'], fresh=fresh)
        except (OSError, sqlite3.Error) as e:
            row['error'] = str(e)
        rows[i] = row
    return rows
