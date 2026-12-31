"""Puzzle scanners.

Background jobs feed a catalog of the puzzles seen:
- the live chain scanner reads every new block of the node DB and counts the puzzles spent
- the full scan (the full_scan job of LAUNCHtiller, a separate process started from the services screen)
  scans the whole chain once, in chunks of heights, with several workers
- the mempool scanner looks at the coin spends of the transactions in the mempool
- the TAIL scan (being explored) finds every TAIL that ran on chain, in its own DB: a full scan
  job (tail_scan) and a live scanner, as the price scanner does

A puzzle is identified by its layers: the mod hashes found uncurrying the puzzle reveal,
joined with '|'. It is the layered puzzle fingerprint, the same one used in
layered_puzzle_overrides.json. A puzzle that is not curried has no layers, it is grouped by its shape
instead of its hash (see classify_puzzle), or every coin with different data in the code
would be a new puzzle.

Two lists:
- known puzzles: layered_puzzle_overrides.json and taxonomy_overrides.json in resources/puzzles/catalog.
  The names given by the user are saved there, the files are in the repo so the
  names can be shared on github and used by other apps. They can be edited by hand
  while roto runs: the changes are reloaded and roto never overwrites them.
- puzzles seen: DB_PUZZLES, the sightings (spends counted, first and last seen, example
  coin) and the spends per block: the counts of any time window, the spends heat map. It can
  be deleted and scanned again, the names are not lost.

The full scan and the live scanner never scan the same heights: the full scan takes [0, the
tip when it starts), the live scanner goes on from there. Both add their counts to the DB
(upserts), the catalog in memory is reloaded from the DB while the full scan runs.
"""
import contextlib
import hashlib
import itertools
import json
import multiprocessing as mp
import os
import re
import signal
import subprocess
import sys
import sqlite3
import time
from pathlib import Path
import threading
from array import array
from collections import Counter, deque
from dataclasses import dataclass, replace

import zstd
from chia.consensus.default_constants import DEFAULT_CONSTANTS
from chia.types.blockchain_format.program import Program as PyProgram
from chia_rs import (Coin, CoinSpend, FullBlock, G2Element, SpendBundle, get_conditions_from_spendbundle,
                     get_spends_for_trusted_block)
from chia_rs.sized_bytes import bytes32
from chia_rs.sized_ints import uint64

import src.CONFtiller as CONF
from src.CONFtiller import logging, debug_logger
import src.RPCtiller as RPC
import src.PUZZLEtiller as PUZ
import src.TYPEStiller as TYPES
import src.UTILStiller as UTILS
import src.WDBtiller as WDB


SOURCE_CHAIN = 'chain'
SOURCE_MEMPOOL = 'mempool'

# a puzzle that only returns its conditions: (q . conditions)
QUOTED_CONDITIONS_FINGERPRINT = PUZ.QUOTED_CONDITIONS_FINGERPRINT
# prefix of the fingerprint of a puzzle not curried, grouped by shape
SHAPE_FINGERPRINT_PREFIX = PUZ.SHAPE_FINGERPRINT_PREFIX
SHAPE_DATA_ATOM_LENGTH = PUZ.SHAPE_DATA_ATOM_LENGTH
shape_hash = PUZ.shape_hash

# version of the DB_PUZZLES tables: an older DB is dropped and the chain is scanned again
# (6: the spends per block replace the spends per day and the last 30 days, one by one)
PUZZLES_DB_VERSION = 6

# puzzle_hash -> layered_puzzle_fingerprint, many coins share the same puzzle
PUZZLE_HASH_CACHE_SIZE = 100_000

# the spends are counted per puzzle per block (puzzle_spends_blocks, the times in block_times):
# the spends of a block have its time, so it is as exact as a row a spend, ~300 MB for the
# whole chain against ~6 GB
DAY = 86_400
# time windows of the all puzzles view: label -> seconds (None: since the first block)
TIME_WINDOWS = {'all': None, '1y': 365 * DAY, '1m': 30 * DAY, '1w': 7 * DAY, '1d': DAY, '1h': 3_600}

FULL_SCAN_JOB = 'full'
LIVE_SCAN_JOB = 'live'
FULL_SCAN_CHUNK = 20_000  # heights per chunk of the full scan
FULL_SCAN_LOG = Path('logs') / 'full_scan.log'
# the live scanner keeps the header hash of its last heights: a reorg deeper than this is not seen
LIVE_REORG_DEPTH = 100
# held by the live scanner of one roto: a second roto on the same DB does not scan
LIVE_SCAN_LOCK = 'live_scan'  # db/runtime/live_scan.lock (UTILS.OwnerLock): the name an older roto uses too


def strip_0x(hex_str: str) -> str:
    return hex_str[2:] if hex_str.startswith('0x') else hex_str


def create_puzzles_db(conn):
    if conn.execute("PRAGMA user_version").fetchone()[0] < PUZZLES_DB_VERSION:
        # an older shape: only sightings, the chain can be scanned again
        # puzzle_spends_daily and puzzle_spends_recent: the tables of version 5
        for table in ('puzzles', 'scan_state', 'puzzle_spends_daily', 'puzzle_spends_recent', 'scan_chunks',
                      'puzzle_spends_blocks', 'block_times', 'live_blocks', 'puzzle_reveals_blocks',
                      'puzzle_reveals_stamps'):
            conn.execute(f"DROP TABLE IF EXISTS {table}")
        conn.execute(f"PRAGMA user_version = {PUZZLES_DB_VERSION}")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS puzzles (
            id INTEGER PRIMARY KEY,
            layered_puzzle_fingerprint TEXT UNIQUE NOT NULL,  -- mod hashes of the layers joined by '|', or a shape fingerprint
            sub_puzzle_hashes TEXT,       -- json list of the mod hashes
            source TEXT,                  -- where it was seen first: chain or mempool
            first_seen REAL,              -- block timestamps (the time it was seen, in the mempool)
            last_seen REAL,
            seen_count INTEGER DEFAULT 0, -- spends on chain
            first_height INTEGER,
            last_height INTEGER,
            example_coin_id TEXT,
            example_height INTEGER,       -- spent height, NULL if seen in the mempool
            example_puzzle_reveal BLOB
        )""")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS puzzle_spends_blocks (
            puzzle_id INTEGER,
            height INTEGER,
            spends INTEGER,
            PRIMARY KEY (puzzle_id, height)
        ) WITHOUT ROWID""")
    # the spends of a puzzle whose solution says what was done (splits_puzzle), by what it says: the puzzle a
    # 1-of-n reveals, the solution actions. A split of puzzle_spends_blocks, beside the fingerprint and not in
    # it: an unspent coin has none
    conn.execute("""
        CREATE TABLE IF NOT EXISTS puzzle_reveals_blocks (
            puzzle_id INTEGER,
            height INTEGER,
            revealed TEXT,                -- revealed puzzle key(s) and/or spend_actions_key
            spends INTEGER,
            PRIMARY KEY (puzzle_id, height, revealed)
        ) WITHOUT ROWID""")
    # how those rows were read (split_stamp): when the rules of a puzzle change, its rows are read again
    conn.execute("CREATE TABLE IF NOT EXISTS puzzle_reveals_stamps (puzzle_id INTEGER PRIMARY KEY, stamp TEXT)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS block_times (
            height INTEGER PRIMARY KEY,   -- the transaction blocks scanned
            timestamp INTEGER
        )""")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS live_blocks (
            height INTEGER PRIMARY KEY,   -- the last LIVE_REORG_DEPTH heights counted by the live scanner
            header_hash BLOB              -- its block: when the node's main chain has another, a reorg
        )""")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS scan_chunks (
            start INTEGER PRIMARY KEY,    -- heights [start, end) of the full scan
            end INTEGER,
            tx_blocks INTEGER,
            spends INTEGER,
            errors INTEGER,
            seconds REAL,
            done_at REAL
        )""")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS scan_state (
            job TEXT PRIMARY KEY,         -- 'live': heights [start_height, last_height]; 'full': [0, end_height)
            start_height INTEGER,
            last_height INTEGER,
            end_height INTEGER,
            updated_at REAL,
            info TEXT                     -- json: full scan pid, workers, started_at, finished_at
        )""")
    # EXPLORING: tree system (internal/tree-system.md): the tree of each puzzle and the code index,
    # added to a DB of any version (an older DB keeps its rows: the trees come from the examples)
    for column, kind in (('tree_fingerprint', 'TEXT'),       # PUZ.tree_fingerprint of the example
                         ('tree_flat_matches', 'INTEGER')):  # 1: the tree in pre-order is the fingerprint
        if column not in {row[1] for row in conn.execute("PRAGMA table_info(puzzles)")}:
            try:
                conn.execute(f"ALTER TABLE puzzles ADD COLUMN {column} {kind}")
            except sqlite3.OperationalError as e:  # another process added it first
                if 'duplicate column' not in str(e):
                    raise
    # the trees: one row per tree, the example of its most spent puzzle
    conn.execute("""
        CREATE VIEW IF NOT EXISTS trees AS
        SELECT tree_fingerprint, layered_puzzle_fingerprint, tree_flat_matches AS flat_matches,
               sum(seen_count) AS seen_count, min(first_height) AS first_height, max(last_height) AS last_height,
               example_coin_id, example_height, example_puzzle_reveal, max(seen_count) AS most_seen
        FROM puzzles WHERE tree_fingerprint IS NOT NULL AND first_height IS NOT NULL
        GROUP BY tree_fingerprint""")
    create_tree_index_tables(conn)
    conn.commit()


def catalog_classification(layered_puzzle_fingerprint: str, puzzle_reveal: bytes = None, example: bool = False) -> dict:
    """PUZ.classify_fingerprint of a layered puzzle fingerprint, with its label and status. puzzle_reveal: the puzzle of
    the coin, or (example) one with the same layers, for the custody"""
    if not puzzle_reveal and 'CATALOG' in globals():
        example = True
        # the custody needs an example: the catalog's, so every caller gives the same label
        puzzle_reveal = CATALOG.example_reveal(layered_puzzle_fingerprint)
    puzzle = PUZ.hashed_program(puzzle_reveal) if puzzle_reveal else None  # its hashes are asked many times
    c = PUZ.classify_fingerprint(layered_puzzle_fingerprint, puzzle, example=example)
    c['label'] = PUZ.classification_label(c, layered_puzzle_fingerprint)
    # the label from the layers only (PUZ.auto_label), when a person saved a name or overrides
    # for it; else it is the label
    c['auto_label'] = (PUZ.classification_label(PUZ.classify_fingerprint(layered_puzzle_fingerprint, puzzle,
                                                                         overrides=False, example=example),
                                               layered_puzzle_fingerprint)
                       if CONF.KNOWN_LAYERED_PUZZLES.get(layered_puzzle_fingerprint) else c['label'])
    c['status'] = PUZ.layered_puzzle_status(layered_puzzle_fingerprint)
    # how many puzzles deep (PUZ.puzzle_depth): from the example, None without one. A puzzle
    # that is not curried (shape_, quoted conditions) is 1, like its one layer
    if layered_puzzle_fingerprint not in PUZ._depth_cache and puzzle_reveal:
        PUZ._depth_cache[layered_puzzle_fingerprint] = PUZ.puzzle_depth(puzzle_reveal) or 1
    c['depth'] = PUZ._depth_cache.get(layered_puzzle_fingerprint)
    return c


def catalog_label(layered_puzzle_fingerprint: str, puzzle_reveal: bytes = None, example: bool = False):
    """Return (label, family, status): the name in resources/puzzles/catalog, or a label made
    from the classification; the family; KNOWN when every layer is known or it is named"""
    c = catalog_classification(layered_puzzle_fingerprint, puzzle_reveal, example)
    return c['label'], c['family'][0] or '', c['status']


def spend_label(catalog, layered_puzzle_fingerprint: str, puzzle_reveal: bytes) -> str:
    """The label of the puzzle of one coin: the catalog's, one per layered puzzle fingerprint, but from
    its own puzzle when the layers can be a DataLayer store or an NFT (PUZ.store_or_nft)"""
    if PUZ.store_or_nft(layered_puzzle_fingerprint):
        return catalog_label(layered_puzzle_fingerprint, puzzle_reveal)[0] or 'unknown'
    return catalog.label(layered_puzzle_fingerprint)[0] or 'unknown'


def classify_puzzle(puzzle: PyProgram):
    """(layered_puzzle_fingerprint, sub_puzzle_hashes) of a puzzle: the layers of its layer tree
    in pre-order (PUZ.puzzle_layers). A puzzle not curried and not in the catalog is one layer,
    its uncurried code fingerprint: its hash changes with every value written in the code"""
    names, hashes = PUZ.puzzle_layers(puzzle)
    return shared_classification('|'.join(hashes), hashes)


_shared_classifications = {}  # layered puzzle fingerprint -> (it, its sub puzzle hashes): shared_classification


def shared_classification(layered_puzzle_fingerprint: str, sub_puzzle_hashes: list) -> tuple:
    """The result of classify_puzzle as one object per layered puzzle fingerprint (the sub puzzle
    hashes are its parts): the caches of the scanners hold up to PUZZLE_HASH_CACHE_SIZE puzzle
    hashes of a few hundred puzzles, each with its own copy was ~58 MB a scanner. The list is
    shared: do not change it"""
    hit = _shared_classifications.get(layered_puzzle_fingerprint)
    if hit is None:
        if len(_shared_classifications) > PUZZLE_HASH_CACHE_SIZE:
            _shared_classifications.clear()
        hit = _shared_classifications[layered_puzzle_fingerprint] = (layered_puzzle_fingerprint, sub_puzzle_hashes)
    return hit


def sub_puzzle_name(sub_puzzle_hash: str) -> str:
    """Name of a layer, also for the fingerprints of the puzzles that are not curried"""
    return PUZ.code_fingerprint_name(sub_puzzle_hash) or PUZ.compare_to_known_puzzles(sub_puzzle_hash)


# --- scanning blocks: shared by the full scan (worker processes) and the live scanner -----------

def node_connection():
    """Read-only connection to the node DB"""
    import sqlite3
    return sqlite3.connect(CONF.DB_BLOCKCHAIN_RO, uri=True, timeout=60)


def spends_at_height(node_conn, height: int, ref_cache: dict) -> dict:
    """coin id (bytes) -> coin spend of the block at a height of the node DB (main chain)"""
    row = node_conn.execute("SELECT block FROM full_blocks WHERE in_main_chain = 1 AND height = ?",
                            (height,)).fetchone()
    if row is None:
        return {}
    _, spends = block_spends(node_conn, row[0], ref_cache)
    return {bytes(spend.coin.name()): spend for spend in spends}


def saved_spend_bundle(bundle_hash):
    """(SpendBundle, WDB.BundleState) of a bundle saved in the spend bundle DB, None when it is not
    there. A trimmed bundle is rebuilt from its block in the node DB (its coins in the saved order and
    the saved signature)"""
    import sqlite3
    conn = sqlite3.connect(CONF.DB_SB, timeout=CONF.SQL_TIMEOUT)
    try:
        states = WDB.load_spend_bundle(conn, bundle_hash)
        if not states:
            return None
        state = states[0]
        if not state.trimmed:
            return WDB.spend_bundle_from_db(conn, state.id), state
        coin_ids = [bytes(r[0]) for r in conn.execute("SELECT coin_id FROM coin_spends WHERE spend_bundle_id = ? "
                                                      "ORDER BY spend_index;", (state.id,))]
    finally:
        conn.close()
    node_conn = node_connection()
    try:
        by_coin = spends_at_height(node_conn, state.block_height, {})
    finally:
        node_conn.close()
    chain = [by_coin.get(c) for c in coin_ids]
    if any(c is None for c in chain):
        return None
    bundle = SpendBundle([CoinSpend(c.coin, c.puzzle_reveal, c.solution) for c in chain],
                         G2Element.from_bytes(bytes(state.aggregated_signature)))
    return bundle, state


def chain_tip(node_conn=None) -> int:
    """The height of the peak of the node DB; without node_conn, on a connection opened for it"""
    if node_conn is None:
        node_conn = node_connection()
        try:
            return chain_tip(node_conn)
        finally:
            node_conn.close()
    return node_conn.execute("SELECT MAX(height) FROM full_blocks WHERE in_main_chain = 1").fetchone()[0]


def block_spends(node_conn, blob: bytes, ref_cache: dict):
    """(timestamp, spends) of a block of the node DB: spends is the list of the coin spends
    (chia_rs), run from the block generator here (no RPC). (None, []) for a block without
    transactions. ref_cache: height -> generator of the blocks referenced, kept small."""
    block = FullBlock.from_bytes(zstd.decompress(blob))
    generator = block.transactions_generator
    if generator is None:
        return None, []
    refs = []
    for ref_height in block.transactions_generator_ref_list:
        ref = ref_cache.get(ref_height)
        if ref is None:
            row = node_conn.execute("SELECT block FROM full_blocks WHERE in_main_chain = 1 AND height = ?",
                                    (ref_height,)).fetchone()
            ref = bytes(FullBlock.from_bytes(zstd.decompress(row[0])).transactions_generator)
            if len(ref_cache) > 64:
                ref_cache.clear()
            ref_cache[ref_height] = ref
        refs.append(ref)
    spends = get_spends_for_trusted_block(DEFAULT_CONSTANTS, generator, refs, 0)['block_spends']
    return block.foliage_transaction_block.timestamp, spends


class ScanResult:
    """The puzzles spent in a range of heights, ready for write_scan_result:
    found: fingerprint -> [sub hashes, spends, first height, last height, first ts, last ts,
    example coin id, example height, example reveal]; blocks: (fingerprint, height) -> spends;
    reveals: (fingerprint, height, what the solution says) -> spends, of the puzzles split by it (splits_puzzle);
    split_stamps: fingerprint -> the split_stamp they were read with;
    block_times: height -> ts; header_hashes: height -> header hash of every block read"""

    def __init__(self):
        self.found = {}
        self.blocks = {}
        self.reveals = {}
        self.split_stamps = {}
        self.block_times = {}
        self.header_hashes = {}
        self.tx_blocks = self.spends = self.errors = 0

    def add_block(self, height: int, timestamp: int, spends: list, cache: dict):
        self.tx_blocks += 1
        self.block_times[height] = timestamp
        for spend in spends:
            self.spends += 1
            puzzle_hash = bytes(spend.coin.puzzle_hash)
            hit = cache.get(puzzle_hash)
            if hit is None:
                hit = classify_puzzle(PUZ.hashed_program(bytes(spend.puzzle_reveal)))
                if len(cache) > PUZZLE_HASH_CACHE_SIZE:
                    cache.clear()
                cache[puzzle_hash] = hit
            fingerprint, sub_hashes = hit
            f = self.found.get(fingerprint)
            if f is None:
                self.found[fingerprint] = [sub_hashes, 1, height, height, timestamp, timestamp,
                                           spend.coin.name().hex(), height, bytes(spend.puzzle_reveal)]
            else:
                f[1] += 1
                f[2], f[3] = min(f[2], height), max(f[3], height)
                f[4], f[5] = min(f[4], timestamp), max(f[5], timestamp)
            key = (fingerprint, height)
            self.blocks[key] = self.blocks.get(key, 0) + 1
            if splits_puzzle(fingerprint):
                stamp = self.split_stamps.setdefault(fingerprint, split_stamp(fingerprint))
                if stamp == split_stamp(fingerprint):  # the rules changed in the middle: read again later
                    key = (fingerprint, height, spend_split_key(fingerprint, spend))
                    self.reveals[key] = self.reveals.get(key, 0) + 1


SPLIT_VERSION = '2'  # 2: composable reveals + solution_actions + (auto) fallback; every split puzzle is read again
ACTIONS_KEY = '>'  # the start of a spend_actions_key; a revealed puzzle starts with a hash
AUTO_PUZZLE_PREFIX = '~'  # in a spend_actions_key: a catalog puzzle found automatically in the solution
NO_ACTION_LABEL = 'no known action'
_split_rules = (None, {})  # ((catalog generation, overrides id), fingerprint -> (rules, stamp, reveals) or None)
_solution_catalog_hashes = (None, {})  # ((catalog generation, overrides id), {bytes_hash: hex_hash})


def ignored_solution_puzzles() -> set:
    """Hex hashes of helper/auth mods excluded from automatic (auto) solution detection"""
    return set(CONF.SOLUTION_ACTION_OVERRIDES.get('ignored_solution_puzzles', {}).get('hashes', ()))


def _catalog_solution_hashes() -> dict:
    """bytes tree hash -> hex hash for every catalog puzzle >= SOLUTION_PUZZLE_MIN bytes,
    excluding ignored_solution_puzzles()"""
    global _solution_catalog_hashes
    key = (PUZ.catalog_generation(), id(CONF.SOLUTION_ACTION_OVERRIDES))
    if _solution_catalog_hashes[0] != key:
        ignored = ignored_solution_puzzles()
        mapping = {}
        for h in CONF.KNOWN_PUZZLES:
            if h in ignored:
                continue
            code = CONF.catalog_bytecode(h)
            if code and len(code) >= SOLUTION_PUZZLE_MIN:
                mapping[bytes.fromhex(h)] = h
        _solution_catalog_hashes = (key, mapping)
    return _solution_catalog_hashes[1]


def auto_solution_puzzles(solution) -> list:
    """Hex hashes of catalog puzzles (>= SOLUTION_PUZZLE_MIN, not ignored) found in a solution"""
    if solution is None:
        return []
    catalog_hashes = _catalog_solution_hashes()
    if not catalog_hashes:
        return []
    nodes = program_node_hashes(bytes(solution))
    return sorted(catalog_hashes[h] for h in nodes if h in catalog_hashes)


def _split(fingerprint: str):
    """(the solution action rules whose layers match, the stamp, the reveals layers) of a puzzle split
    by its solution, None for the others. Kept until the catalog files are reloaded"""
    global _split_rules
    key = (PUZ.catalog_generation(), id(CONF.SOLUTION_ACTION_OVERRIDES))
    if _split_rules[0] != key:
        _split_rules = (key, {})
    kept = _split_rules[1]
    if fingerprint not in kept:
        layers = fingerprint.split('|')
        layer_set = set(layers)
        reveals = tuple(sorted({(h, k) for h in layers if (k := PUZ.reveals_kind(h)) in PUZ.REVEAL_EXTRACTORS}))
        rules = [r for r in solution_action_rules() if r[1] and all(layer_set & group for group in r[1])]
        ignored = sorted(ignored_solution_puzzles()) if rules else []
        text = json.dumps([SPLIT_VERSION, reveals,
                           [(a, [sorted(g) for g in lg], [sorted(h.hex() for h in g) for g in sg])
                            for a, lg, sg in rules],
                           ignored])
        kept[fingerprint] = (rules, hashlib.sha256(text.encode()).hexdigest()[:16], reveals) \
            if rules or reveals else None
    return kept[fingerprint]


def splits_puzzle(fingerprint: str) -> bool:
    """Whether the spends of a puzzle are split by what their solution says: it hides what it runs
    (PUZ.hides_puzzle), or it has solution actions"""
    return _split(fingerprint) is not None


def split_stamp(fingerprint: str) -> str:
    """Changes when the rules of this puzzle change; '' for a puzzle not split"""
    split = _split(fingerprint)
    return split[1] if split else ''


def _revealed_mod_hash(key: str) -> str:
    """The core mod hash of a revealed-puzzle key (stripping revoked|/normal| and augmented:op|)"""
    prefix, sep, rest = key.partition('|')
    if sep and prefix in ('revoked', 'normal'):
        key = rest
    first, _, inner = key.partition('|')
    mod_hash, _, _ = first.partition(':')
    return inner or mod_hash


def spend_split_key(fingerprint: str, spend) -> str:
    """What the solution of a spend says was done, as saved: revealed puzzles (from any 'reveals'
    layers) composed with solution actions (and (auto) catalog puzzles when a puzzle has action rules
    and no explicit rule matches)."""
    split = _split(fingerprint)
    rules = split[0] if split else []
    has_reveals = bool(split[2]) if split else PUZ.hides_puzzle(fingerprint)
    solution_bytes = bytes(spend.solution) if spend.solution is not None else None
    revealed = []
    if has_reveals:
        try:
            revealed = PUZ.revealed_puzzles(fingerprint, bytes(spend.puzzle_reveal), solution_bytes)
        except Exception as e:
            logging(debug_logger, "DEBUG", f"PUZZLE SCAN revealed puzzle of {spend.coin.name().hex()} not read: {e}")
            revealed = [PUZ.REVEALED_NOT_READ]
    actions = []
    if rules:
        try:
            actions = spend_solution_actions(fingerprint, solution_bytes, rules)
        except Exception as e:
            logging(debug_logger, "DEBUG", f"PUZZLE SCAN solution actions of {spend.coin.name().hex()} not read: {e}")
            if not revealed:
                return PUZ.REVEALED_NOT_READ
    # Drop solution actions whose solution_groups are already covered by an extracted revealed puzzle
    # (e.g. clawback_return / partial_offer_fill on p2_1_of_n), so the spend is not labelled twice.
    if revealed and actions:
        rev_hashes = {bytes.fromhex(h) for k in revealed
                      if len(h := _revealed_mod_hash(k)) == 64 and all(c in '0123456789abcdef' for c in h)}
        rule_map = {a: sg for a, _, sg in rules}
        actions = [a for a in actions
                   if not (rule_map.get(a) and all(g & rev_hashes for g in rule_map[a]))]
    if rules and not actions and not has_reveals:
        try:
            auto = auto_solution_puzzles(solution_bytes)
            if auto:
                actions = [AUTO_PUZZLE_PREFIX + h for h in auto]
        except Exception as e:
            logging(debug_logger, "DEBUG", f"PUZZLE SCAN auto solution puzzles of {spend.coin.name().hex()} not read: {e}")
    rev_part = '+'.join(sorted(set(revealed)))
    if not rules:
        return rev_part
    act_part = '+'.join(sorted(set(actions)))
    if rev_part and act_part:
        return f"{rev_part}+{ACTIONS_KEY}{act_part}"
    if rev_part:
        return rev_part
    return ACTIONS_KEY + act_part


def spend_actions_key(fingerprint: str, spend) -> str:
    """The solution actions of a spend together, so a spend is counted once: `>forge_collect_fees+forge_swap`,
    each once however many times it runs; `>` alone when no rule matches"""
    try:
        return ACTIONS_KEY + '+'.join(sorted(spend_solution_actions(fingerprint, bytes(spend.solution), _split(fingerprint)[0])))
    except Exception as e:
        logging(debug_logger, "DEBUG", f"PUZZLE SCAN solution actions of {spend.coin.name().hex()} not read: {e}")
        return PUZ.REVEALED_NOT_READ


def _action_label_parts(action_id: str, parts: dict) -> tuple:
    if action_id.startswith(AUTO_PUZZLE_PREFIX):
        h = action_id[len(AUTO_PUZZLE_PREFIX):]
        short_name = CONF.KNOWN_PUZZLES.get(h, {}).get('short_name')
        return ('', f"{short_name} (auto)" if short_name else f"?{h[:8]} (auto)")
    return parts.get(action_id, ('', action_id))


def split_label(key: str) -> str:
    """The name of a spend_split_key: revealed puzzle labels and/or solution actions (and (auto)
    catalog puzzles); with action roots when the actions do not all share one"""
    rev_part, sep, act_part = key.partition(ACTIONS_KEY)
    labels = []
    if rev_part:
        for rev in rev_part.rstrip('+').split('+'):
            if rev:
                labels.append(PUZ.revealed_label(rev))
    if sep:
        ids = [i for i in act_part.split('+') if i]
        parts = solution_action_parts()
        known = [_action_label_parts(i, parts) for i in ids]
        explicit_roots = {root for (i, (root, _)) in zip(ids, known) if not i.startswith(AUTO_PUZZLE_PREFIX)}
        one_root = len(explicit_roots) == 1
        for i, (root, name) in zip(ids, known):
            labels.append(name if i.startswith(AUTO_PUZZLE_PREFIX) or one_root else solution_action_full_name(root, name))
    return ' + '.join(sorted(labels)) or NO_ACTION_LABEL


# EXPLORING: spend bundles: the unknown actions (docs/glossary.md), for the actions tab of name the unknown

UNKNOWN_ACTION_BLOCKS = 40  # blocks read for each puzzle and saved key: half the newest, half over its whole history
UNKNOWN_ACTION_WORKERS = 2
UNKNOWN_ACTION_GREW = 1.2  # this many times the spends of its last reading: a saved key is read again
# checks of the coin itself and notes: they do not say what a spend does
UNKNOWN_ACTION_SKIP = {'REMARK', 'ASSERT_MY_COIN_ID', 'ASSERT_MY_PARENT_ID', 'ASSERT_MY_PUZZLEHASH', 'ASSERT_MY_AMOUNT'}


def unknown_action_key(key: str) -> bool:
    """Whether a spend_split_key has no name for something the spend did: no known action, a revealed puzzle
    that is not in the catalog (?<hash8>) or not read"""
    label = split_label(key)
    return label == NO_ACTION_LABEL or '?' in label or PUZ.revealed_label(PUZ.REVEALED_NOT_READ) in label


def unknown_action_spends(conn) -> tuple:
    """([(fingerprint, key, spends, last height)], the most spends first; the spends split so far; all the
    spends of the puzzles split by their solutions)"""
    rows, read = [], 0
    for fingerprint, key, n, last in conn.execute(
            "SELECT p.layered_puzzle_fingerprint, r.revealed, SUM(r.spends), MAX(r.height) FROM puzzle_reveals_blocks r "
            "JOIN puzzles p ON p.id = r.puzzle_id GROUP BY r.puzzle_id, r.revealed"):
        read += n
        if unknown_action_key(key):
            rows.append((fingerprint, key, n, last))
    total = sum(n for fingerprint, n in conn.execute("SELECT layered_puzzle_fingerprint, seen_count FROM puzzles")
                if splits_puzzle(fingerprint))
    return sorted(rows, key=lambda r: -r[2]), read, total


def unknown_action_heights(conn, fingerprint: str, key: str) -> list:
    """The blocks to read for a saved key: the newest ones, and as many over all its history"""
    heights = [h for h, in conn.execute(
        "SELECT r.height FROM puzzle_reveals_blocks r JOIN puzzles p ON p.id = r.puzzle_id "
        "WHERE p.layered_puzzle_fingerprint = ? AND r.revealed = ? ORDER BY r.height DESC", (fingerprint, key))]
    half = UNKNOWN_ACTION_BLOCKS // 2
    newest, older = heights[:half], heights[half:]
    return newest + older[::max(-(-len(older) // half), 1)]


def output_conditions(spend) -> tuple:
    """The kinds of conditions a spend outputs, sorted, without UNKNOWN_ACTION_SKIP"""
    from chia.types.condition_opcodes import ConditionOpcode
    names = {bytes(o.value): o.name for o in ConditionOpcode}
    try:
        _, out = PyProgram.from_bytes(bytes(spend.puzzle_reveal)).run_with_cost(
            DEFAULT_CONSTANTS.MAX_BLOCK_COST_CLVM, PyProgram.from_bytes(bytes(spend.solution)))
        opcodes = {condition.first().atom for condition in out.as_iter()}
    except Exception:  # any program can be on chain
        return ('it does not run',)
    return tuple(sorted({names.get(o, f"opcode {o.hex() if o else '-'}") for o in opcodes} - UNKNOWN_ACTION_SKIP))


def group_unknown_actions(fingerprint: str, key: str, heights: list) -> list:
    """The spends of a saved key in these blocks, grouped by the conditions they output:
    [{conditions, spends, last, coin}], the most spends first. It classifies and runs puzzles: in a process of
    its own (UnknownActions)"""
    node_conn, refs, groups = node_connection(), {}, {}
    code = max((bytes(c) for c in map(CONF.catalog_bytecode, fingerprint.split('|')) if c), key=len, default=b'')
    try:
        for height in sorted(heights, reverse=True):
            for coin_id, spend in spends_at_height(node_conn, height, refs).items():
                reveal = bytes(spend.puzzle_reveal)
                if code in reveal and classify_puzzle(PUZ.hashed_program(reveal))[0] == fingerprint \
                        and spend_split_key(fingerprint, spend) == key:
                    conditions = output_conditions(spend)
                    group = groups.setdefault(conditions, dict(conditions=conditions, spends=0, last=height,
                                                               coin=coin_id.hex()))
                    group['spends'] += 1
    finally:
        node_conn.close()
    return sorted(groups.values(), key=lambda g: (-g['spends'], g['conditions']))


class UnknownActions:
    """The unknown actions, for the screen, read a saved key at a time in worker processes (the rows are there as
    they come), once: again with again=True, or when its spends grew (UNKNOWN_ACTION_GREW)"""

    def __init__(self):
        self.lock = threading.Lock()
        self.groups = {}  # (fingerprint, key) -> group_unknown_actions
        self.read_at = {}  # (fingerprint, key) -> its spends when it was read
        self.version = 0  # changes with the groups
        self.spends, self.read, self.total = [], 0, 0  # unknown_action_spends
        self.left = 0  # saved keys still to read

    def load(self, again: bool = False):
        """In a thread of the screen"""
        from concurrent.futures import ProcessPoolExecutor, as_completed
        if not self.lock.acquire(blocking=False):
            return  # one runs
        try:
            if again:
                self.groups, self.read_at = {}, {}
            conn = CATALOG.connection()
            try:
                self.spends, self.read, self.total = unknown_action_spends(conn)
                todo = {(f, key): unknown_action_heights(conn, f, key) for f, key, n, _ in self.spends
                        if n > self.read_at.get((f, key), 0) * UNKNOWN_ACTION_GREW}
                counts = {(f, key): n for f, key, n, _ in self.spends}
            finally:
                conn.close()
            self.left = len(todo)
            if not todo:
                return
            with ProcessPoolExecutor(min(UNKNOWN_ACTION_WORKERS, len(todo)), mp_context=mp.get_context('spawn'),
                                     initializer=UTILS.end_with_parent, initargs=(os.getpid(),)) as pool:
                jobs = {pool.submit(group_unknown_actions, *item, heights): item for item, heights in todo.items()}
                for job in as_completed(jobs):
                    try:
                        self.groups[jobs[job]] = job.result()
                        self.read_at[jobs[job]] = counts[jobs[job]]
                        self.version += 1
                    except Exception as e:
                        logging(debug_logger, "ERROR", f"UNKNOWN ACTIONS {jobs[job][0]} not read: {e}")
                    self.left -= 1
        finally:
            self.left = 0
            self.lock.release()


UNKNOWN_ACTIONS = UnknownActions()


def spend_revealed_puzzle(spend) -> str:
    """PUZ.revealed_puzzle of a coin spend; any program can be in a solution, so an error is `unreadable`"""
    try:
        return PUZ.revealed_puzzle(bytes(spend.puzzle_reveal), bytes(spend.solution))
    except Exception as e:
        logging(debug_logger, "DEBUG", f"PUZZLE SCAN revealed puzzle of {spend.coin.name().hex()} not read: {e}")
        return PUZ.REVEALED_NOT_READ


def scan_heights(start: int, end: int, node_conn=None, cache: dict = None) -> ScanResult:
    """Scan the blocks of heights [start, end) of the node DB"""
    own_conn = node_conn is None
    node_conn = node_conn or node_connection()
    cache = {} if cache is None else cache
    ref_cache = {}
    result = ScanResult()
    try:
        rows = node_conn.execute("SELECT height, header_hash, block FROM full_blocks WHERE in_main_chain = 1 "
                                 "AND height >= ? AND height < ? ORDER BY height", (start, end))
        for height, header_hash, blob in rows:
            result.header_hashes[height] = bytes(header_hash)
            try:
                timestamp, spends = block_spends(node_conn, blob, ref_cache)
            except Exception as e:
                result.errors += 1
                logging(debug_logger, "DEBUG", f"PUZZLE SCAN block {height} not read: {e}")
                continue
            if timestamp is not None:
                result.add_block(height, timestamp, spends, cache)
    finally:
        if own_conn:
            node_conn.close()
    return result


def scan_chunk(args):
    """A chunk of the full scan, in a worker process: (start, end) -> (start, end, ScanResult,
    seconds)"""
    start, end = args
    t0 = time.time()
    return start, end, scan_heights(start, end), time.time() - t0


# --- the trees and the code index, in the puzzles DB (PUZ, "Trees") ------------------------------
# EXPLORING: tree system (internal/tree-system.md)


def create_tree_index_tables(conn):
    """The tables of the code index, made again from scratch by build_tree_index: the unknown
    mods, their best catalog matches, each tree folded (tree_folds), the nearest known tree of each folded tree with an unknown layer (unknown_tree_matches), the size of
    each mod's code (its subtrees are not stored: built in memory, PUZ.CodeIndex)"""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS unknown_mods (
            mod_hash TEXT PRIMARY KEY,           -- a puzzle mod met in a tree that is not in the catalog
            code BLOB,                           -- its code: the catalog has the code of the known ones
            first_height INTEGER
        )""")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS unknown_mod_matches (
            mod_hash TEXT,                       -- a mod that is not in the catalog
            rank INTEGER,                        -- 0 the best
            other_hash TEXT,                     -- a catalog puzzle
            share REAL,                          -- how much of the mod's code is in it (weighted, shapes)
            jaccard REAL,
            PRIMARY KEY (mod_hash, rank)
        ) WITHOUT ROWID""")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS tree_folds (
            tree_fingerprint TEXT PRIMARY KEY,   -- every tree
            collapsed_fingerprint TEXT,          -- folded (PUZ.collapse_curried_mods): an unknown mod curried twice, a
                                                 -- compiled mod cut in body and table, the builds of one body: one node
            known INTEGER                        -- 1: every layer is known
        )""")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS unknown_tree_matches (
            collapsed_fingerprint TEXT PRIMARY KEY,  -- a folded tree with an unknown layer
            nearest_fingerprint TEXT,            -- the nearest folded tree whose layers are all known,
            edits INTEGER                        -- 1 or 2 edits away, sharing a layer
        ) WITHOUT ROWID""")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS mod_sizes (
            mod_hash TEXT PRIMARY KEY,           -- a mod of the index: of the catalog, or met by the scan
            subtrees INTEGER                     -- its shape subtrees (PUZ.code_match_kind: few is too small)
        ) WITHOUT ROWID""")


def tree_is_known(tree) -> bool:
    return all(label in CONF.KNOWN_PUZZLES or label in (PUZ.CURRIED_AGAIN, QUOTED_CONDITIONS_FINGERPRINT)
               for label in PUZ.flat(tree))


def fill_trees(conn, log=print) -> set:
    """The tree of every puzzle of the puzzles DB that has none, from its example reveal (one
    tree per fingerprint). Returns the unknown mods met in them that are not in unknown_mods yet
    (the index needs to be made again)"""
    rows = conn.execute("SELECT id, sub_puzzle_hashes, example_puzzle_reveal FROM puzzles "
                        "WHERE tree_fingerprint IS NULL AND example_puzzle_reveal IS NOT NULL").fetchall()
    out, met = [], set()
    for pid, subs, reveal in rows:
        mods = {}
        tree = PUZ.tree_of_puzzle(PyProgram.from_bytes(bytes(reveal)), mods)
        met |= set(mods)
        out.append((PUZ.tree_fingerprint(tree), int(PUZ.flat(tree) == json.loads(subs or '[]')), pid))
    with conn:
        conn.executemany("UPDATE puzzles SET tree_fingerprint = ?, tree_flat_matches = ? WHERE id = ?", out)
    if out:
        log(f"{len(out):,} puzzles got their tree, {sum(1 for t in out if not t[1]):,} not their fingerprint in pre-order")
    known = {h for (h,) in conn.execute("SELECT mod_hash FROM unknown_mods")}
    return {h for h in met if h not in known and h not in CONF.KNOWN_PUZZLES}


# EXPLORING: tree system (internal/tree-system.md, T3): the service makes the index again when needed
TREE_INDEX_JOB = 'tree_index'  # its row of scan_state: info {catalog, started_at, done_at, pending_at}


def catalog_stamp() -> str:
    """What the code index depends on in the catalog: the files of catalog/puzzles/ (their names,
    sizes and times of change). A change of the puzzle overrides does not change the index"""
    files = sorted(Path(CONF.KNOWN_PUZZLES_DIR).glob('*.json'))
    return hashlib.sha256(json.dumps([(f.name, f.stat().st_size, f.stat().st_mtime_ns) for f in files]).encode()).hexdigest()[:16]


def tree_index_state(conn) -> dict:
    row = conn.execute("SELECT info FROM scan_state WHERE job = ?", (TREE_INDEX_JOB,)).fetchone()
    return json.loads(row[0]) if row and row[0] else {}


def set_tree_index_state(conn, **values):
    info = dict(tree_index_state(conn), **values)
    with conn:
        conn.execute("INSERT INTO scan_state (job, updated_at, info) VALUES (?,?,?) ON CONFLICT (job) DO UPDATE "
                     "SET updated_at = excluded.updated_at, info = excluded.info", (TREE_INDEX_JOB, time.time(), json.dumps(info)))


def tree_index_reason(conn, log=print):
    """Why the index must be made again, or None: it never was, the new puzzles have unknown mods
    not in it (their trees are filled here, a quick step), the catalog changed since. The service
    asks it from time to time and runs the tree_index job (its own process: 1.9 GB)"""
    create_puzzles_db(conn)
    if fill_trees(conn, log):
        set_tree_index_state(conn, pending_at=time.time())
    state = tree_index_state(conn)
    if not state.get('done_at'):
        return 'never made'
    if state.get('pending_at', 0) > state.get('started_at', 0):  # met after the last run started
        return 'new unknown mods'
    if state.get('catalog') != catalog_stamp():
        return 'the catalog changed'
    return None


# The fingerprints of the puzzles DB computed again (refingerprint) when what they depend on
# changed: the puzzles of the catalog, their inner_arg, the unroll. Before tree_index, by the same
# job; one at a time (OwnerLock). Only when no scanner writes old fingerprints back: no full scan
# runs, and the live scanner (when one runs) fingerprints with the catalog of now.
REFINGERPRINT_JOB = 'refingerprint'  # its OwnerLock and its row of scan_state: info {stamp, done_at, changed, merged}


def fingerprint_stamp(known: dict = None) -> str:
    """What the fingerprints depend on: the puzzle hashes of the catalog, the inner_arg of each
    (the walk goes in there) and PUZ.UNROLL_VERSION. known: the catalog loaded in memory; None:
    the catalog on disk now (0.2 s). A change of a name or of another puzzle override changes nothing"""
    known = CONF.load_known_puzzles() if known is None else known
    content = [PUZ.UNROLL_VERSION, sorted((h, e.get('inner_arg')) for h, e in known.items())]
    return hashlib.sha256(json.dumps(content).encode()).hexdigest()[:16]


LOADED_FINGERPRINT_STAMP = fingerprint_stamp(CONF.KNOWN_PUZZLES)  # the one this process fingerprints with


def refingerprint_reason(conn, stamp: str = None) -> str:
    """Why the fingerprints are to compute again, or None. stamp: fingerprint_stamp() of now"""
    row = conn.execute("SELECT info FROM scan_state WHERE job = ?", (REFINGERPRINT_JOB,)).fetchone()
    info = json.loads(row[0]) if row and row[0] else {}
    if info.get('stamp') == (stamp or fingerprint_stamp()):
        return None
    return 'never made' if not info else 'the catalog or the unroll changed'


def refingerprint_blocker(conn, stamp: str = None) -> str:
    """Why refingerprint must wait, or None: a scanner would write the old fingerprints back"""
    stamp = stamp or fingerprint_stamp()
    rows = dict(conn.execute("SELECT job, info FROM scan_state WHERE job IN (?, ?)", (FULL_SCAN_JOB, LIVE_SCAN_JOB)))
    full = json.loads(rows.get(FULL_SCAN_JOB) or '{}')
    if process_alive(full.get('pid')):
        return 'a full scan runs'
    if UTILS.OwnerLock(LIVE_SCAN_LOCK).held():
        live = json.loads(rows.get(LIVE_SCAN_JOB) or '{}')
        if live.get('stamp') != stamp:
            return 'the live scanner has an older catalog (restart roto or the service)'
    return None


def refingerprint(conn, write: bool, log=print) -> dict:
    """Compute the fingerprint of every puzzle again from its example reveal, with the catalog and
    unroll of this process; the rows that get the same fingerprint are merged (counts, first and
    last seen, spends per block). Written in one transaction (the live scanner waits for it);
    a changed row loses its tree, fill_trees gives it again. The processes that keep the puzzles
    in memory load them again (follow_refingerprint). Returns {rows, changed, merged}"""
    create_puzzles_db(conn)
    rows = conn.execute("SELECT id, layered_puzzle_fingerprint, seen_count, example_puzzle_reveal FROM puzzles").fetchall()
    groups, no_reveal = {}, 0  # new fingerprint -> [(id, old fingerprint, seen_count, sub_puzzle_hashes)]
    for pid, old_fp, seen, reveal in rows:
        if not reveal:
            no_reveal += 1
            continue
        fp, subs = classify_puzzle(PyProgram.from_bytes(bytes(reveal)))
        groups.setdefault(fp, []).append((pid, old_fp, seen or 0, subs))
    moves = [(fp, members) for fp, members in sorted(groups.items())
             if len(members) > 1 or members[0][1] != fp]
    out = dict(rows=len(rows), changed=sum(1 for fp, ms in moves for m in ms if m[1] != fp),
               merged=sum(len(ms) - 1 for _, ms in moves))
    log(f"{len(rows):,} rows ({no_reveal} without a reveal, kept), {out['changed']:,} with a new fingerprint, "
        f"{out['merged']:,} merged into another row")
    for fp, members in moves:
        log(f"  {fp[:52]}… <- " + ', '.join(f"{m[1][:20]}… ({m[2]:,})" for m in members))
    if not write:
        return out
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        targets = []
        for fp, members in moves:
            # the target row: the one that already has this fingerprint, else the one seen most
            target = next((m for m in members if m[1] == fp), max(members, key=lambda m: m[2]))
            targets.append((fp, target))
            for pid, _, _, _ in members:
                if pid == target[0]:
                    continue
                # as UPSERT_PUZZLE: NULL only when both are (a puzzle seen only in the mempool)
                conn.execute("""UPDATE puzzles SET
                    seen_count = coalesce(puzzles.seen_count, 0) + coalesce(old.seen_count, 0),
                    first_seen = min(coalesce(puzzles.first_seen, old.first_seen),
                                     coalesce(old.first_seen, puzzles.first_seen)),
                    last_seen = max(coalesce(puzzles.last_seen, old.last_seen),
                                    coalesce(old.last_seen, puzzles.last_seen)),
                    first_height = min(coalesce(puzzles.first_height, old.first_height),
                                       coalesce(old.first_height, puzzles.first_height)),
                    last_height = max(coalesce(puzzles.last_height, old.last_height),
                                      coalesce(old.last_height, puzzles.last_height))
                    FROM (SELECT * FROM puzzles WHERE id = :old) AS old
                    WHERE puzzles.id = :new""", {'old': pid, 'new': target[0]})
                conn.execute("""INSERT INTO puzzle_spends_blocks (puzzle_id, height, spends)
                    SELECT ?, height, spends FROM puzzle_spends_blocks WHERE puzzle_id = ?
                    ON CONFLICT (puzzle_id, height) DO UPDATE SET spends = spends + excluded.spends""", (target[0], pid))
                conn.execute("DELETE FROM puzzle_spends_blocks WHERE puzzle_id = ?", (pid,))
                conn.execute("""INSERT INTO puzzle_reveals_blocks (puzzle_id, height, revealed, spends)
                    SELECT ?, height, revealed, spends FROM puzzle_reveals_blocks WHERE puzzle_id = ?
                    ON CONFLICT (puzzle_id, height, revealed) DO UPDATE SET spends = spends + excluded.spends""",
                             (target[0], pid))
                conn.execute("DELETE FROM puzzle_reveals_blocks WHERE puzzle_id = ?", (pid,))
                # read with other rules: without a stamp they are all read again (missing_reveals)
                conn.execute("DELETE FROM puzzle_reveals_stamps WHERE puzzle_id = ? AND stamp IS NOT "
                             "(SELECT stamp FROM puzzle_reveals_stamps WHERE puzzle_id = ?)", (target[0], pid))
                conn.execute("DELETE FROM puzzle_reveals_stamps WHERE puzzle_id = ?", (pid,))
                conn.execute("DELETE FROM puzzles WHERE id = ?", (pid,))
        # in two steps: a new fingerprint can be the old one of another row that changes too
        changing = [(fp, t) for fp, t in targets if t[1] != fp]
        conn.executemany("UPDATE puzzles SET layered_puzzle_fingerprint = ? WHERE id = ?",
                         [(f"~{t[0]}", t[0]) for _, t in changing])
        conn.executemany("UPDATE puzzles SET layered_puzzle_fingerprint = ?, sub_puzzle_hashes = ?, "
                         "tree_fingerprint = NULL, tree_flat_matches = NULL WHERE id = ?",
                         [(fp, json.dumps(t[3]), t[0]) for fp, t in changing])
        info = dict(stamp=LOADED_FINGERPRINT_STAMP, done_at=time.time(), changed=out['changed'], merged=out['merged'])
        conn.execute("INSERT INTO scan_state (job, updated_at, info) VALUES (?,?,?) ON CONFLICT (job) DO UPDATE "
                     "SET updated_at = excluded.updated_at, info = excluded.info",
                     (REFINGERPRINT_JOB, time.time(), json.dumps(info)))
    return out


_jobs_seen = {}  # (db path, job) -> updated_at of its row of scan_state, when this process last looked


def follow_refingerprint(catalog: 'PuzzleCatalog'):
    """Called by the live scanner loop: load the puzzles again when a refingerprint (another
    process) merged rows, the ones in memory have the old fingerprints; the code guesses of the
    labels when tree_index made the index again"""
    conn = catalog.connection()
    try:
        done = dict(conn.execute("SELECT job, updated_at FROM scan_state WHERE job IN (?, ?)",
                                 (REFINGERPRINT_JOB, TREE_INDEX_JOB)))
        for job in (REFINGERPRINT_JOB, TREE_INDEX_JOB):
            key = (str(catalog.db_path), job)
            if key in _jobs_seen and _jobs_seen[key] != done.get(job):
                if job == REFINGERPRINT_JOB:
                    catalog.load()  # the guesses too
                else:
                    load_code_guesses(conn)
            _jobs_seen[key] = done.get(job)
    finally:
        conn.close()


def build_tree_index(conn, log=print):
    """Fill unknown_mods, unknown_mod_matches, tree_folds, unknown_tree_matches and mod_sizes from the trees and the code of the
    catalog (the code index is built in memory, its subtrees are not stored). Made again from
    scratch: run it when the puzzles have new unknown mods, or after the catalog changed. In the
    puzzles DB the puzzles without a tree get it first (fill_trees). The mods are made again from
    the example reveals of the trees: the same mods as the scan, with today's catalog and walk"""
    stamp, started_at = catalog_stamp(), time.time()  # the catalog this process loaded
    create_puzzles_db(conn)
    fill_trees(conn, log)
    first = {}  # mod hash -> (code, the first height of a tree that has it)
    for reveal, height in conn.execute("SELECT example_puzzle_reveal, first_height FROM trees ORDER BY tree_fingerprint").fetchall():
        mods = {}
        PUZ.tree_of_puzzle(PyProgram.from_bytes(bytes(reveal)), mods)
        for mod_hash, mod in mods.items():
            if mod_hash not in first or height < first[mod_hash][1]:
                first[mod_hash] = (bytes(mod), height)
    with conn:
        conn.execute("DELETE FROM unknown_mods")
        conn.executemany("INSERT INTO unknown_mods (mod_hash, code, first_height) VALUES (?,?,?)",
                         [(h, code, height) for h, (code, height) in first.items()])
    index, catalog = PUZ.CodeIndex(), set()
    for puzzle_hash in CONF.KNOWN_PUZZLES:
        program = PUZ.catalog_program(puzzle_hash)
        if program is not None:
            index.add(puzzle_hash, program, CONF.KNOWN_PUZZLES[puzzle_hash]['name'])  # its builds: one lineage
            catalog.add(puzzle_hash)
    scanned = []
    for mod_hash, code in conn.execute("SELECT mod_hash, code FROM unknown_mods ORDER BY mod_hash").fetchall():
        if mod_hash not in catalog:
            index.add(mod_hash, PyProgram.from_bytes(bytes(code)))
            scanned.append(mod_hash)
    matches = []
    for mod_hash in scanned:
        for rank, (other, jaccard, share) in enumerate(index.similar(mod_hash, 1, among=catalog)):
            matches.append((mod_hash, rank, other, share, jaccard))
    log(f"{len(catalog):,} catalog puzzles, {len(scanned):,} mods met by the scan, {len(matches):,} matches")

    rows = conn.execute("SELECT tree_fingerprint, seen_count FROM trees ORDER BY tree_fingerprint").fetchall()
    compiled, _ = compiled_mods_of(conn)
    collapsed = {tfp: PUZ.collapse_curried_mods(PUZ.parse_tree_fingerprint(tfp), compiled) for tfp, _ in rows}
    log(f"{len(compiled):,} unknown mods are compiled mods: one node in the collapsed trees")
    seen = {}
    for tfp, count in rows:
        key = PUZ.tree_fingerprint(collapsed[tfp])
        seen[key] = seen.get(key, 0) + count
    by_key = {PUZ.tree_fingerprint(tree): tree for tree in collapsed.values()}
    known = {key: tree for key, tree in by_key.items() if tree_is_known(tree)}
    known_sizes = {key: sum(1 for _ in PUZ.nodes(tree)) for key, tree in known.items()}
    nearest = {}
    for key, tree in by_key.items():
        if key in known or len(PUZ.flat(tree)) < 2:
            continue
        size, best = sum(1 for _ in PUZ.nodes(tree)), None
        for other, other_tree in known.items():
            if abs(known_sizes[other] - size) > 2:
                continue  # more than 2 edits for sure
            edits = PUZ.tree_distance(tree, other_tree)
            # at least a layer in common: fewer edits than the nodes of the smaller tree
            if edits <= 2 and edits < min(size, known_sizes[other]) and (
                    best is None or (edits, -seen[other]) < (best[1], -seen[best[0]])):
                best = (other, edits)
        if best:
            nearest[key] = best
    tree_rows = []
    for tfp, _ in rows:
        key = PUZ.tree_fingerprint(collapsed[tfp])
        tree_rows.append((tfp, key, int(key in known)))
    log(f"{len(rows):,} trees, {len(by_key):,} collapsed, {len(known):,} known, {len(nearest):,} near a known one")
    with conn:
        for table in ('unknown_mod_matches', 'tree_folds', 'unknown_tree_matches', 'mod_sizes'):
            conn.execute(f"DELETE FROM {table}")
        conn.executemany("INSERT INTO mod_sizes VALUES (?,?)",
                         ((mod_hash, len(sets[1])) for mod_hash, sets in index.mods.items()))
        conn.executemany("INSERT INTO unknown_mod_matches VALUES (?,?,?,?,?)", matches)
        conn.executemany("INSERT INTO tree_folds VALUES (?,?,?)", tree_rows)
        conn.executemany("INSERT INTO unknown_tree_matches VALUES (?,?,?)",
                         sorted((key, other, edits) for key, (other, edits) in nearest.items()))
    set_tree_index_state(conn, catalog=stamp, started_at=started_at, done_at=time.time())


def mod_subtree_counts(conn) -> dict:
    """mod hash -> how many shape subtrees its code has (PUZ.code_match_kind: few is too small)"""
    return dict(conn.execute("SELECT mod_hash, subtrees FROM mod_sizes"))


def load_code_guesses(conn) -> bool:
    """The catalog puzzle each unknown mod is guessed to be (PUZ.code_guess), from the code index
    of the puzzles DB, into PUZ.CODE_GUESSES: the labels name those layers (~slot). True when
    they changed"""
    sizes, matches = mod_subtree_counts(conn), {}
    for mod_hash, other, share, jaccard in conn.execute(
            "SELECT mod_hash, other_hash, share, jaccard FROM unknown_mod_matches ORDER BY mod_hash, rank"):
        matches.setdefault(mod_hash, []).append((other, share, jaccard))
    guesses = {h: g for h, g in ((h, PUZ.code_guess(ms, sizes.get(h, 0))) for h, ms in matches.items()) if g}
    # a compiled mod is two layers in the fingerprint, the mod and its body (the walk cuts it):
    # a body with no guess of its own takes its mod's, when every guessed mod of that body agrees
    # (a body can be compiled again: followed down); only next to its guessed mod (the label)
    code = dict(conn.execute("SELECT mod_hash, code FROM unknown_mods"))
    inherited, todo = {}, list(guesses)
    while todo:
        bodies = {}
        for h in todo:
            if h in code:
                mod = PUZ.hashed_program(code[h])
                body = mod.uncurry()[0]
                if body is not mod:  # uncurry gives the program itself when it is not curried
                    bodies.setdefault(PUZ.program_hash(body).hex(), set()).add(guesses.get(h) or inherited[h])
        todo = [b for b, gs in bodies.items() if len(gs) == 1 and b not in guesses and b not in inherited]
        inherited.update({b: next(iter(bodies[b])) for b in todo})
    return PUZ.set_code_guesses(guesses, inherited)


def compiled_mods_of(conn) -> tuple:
    """PUZ.compiled_mod_notes of the unknown mods of the puzzles DB: (compiled, notes)"""
    spends = {}
    for tree_fp, seen in conn.execute("SELECT tree_fingerprint, seen_count FROM trees"):
        for label in set(PUZ.flat(PUZ.parse_tree_fingerprint(tree_fp))):
            spends[label] = spends.get(label, 0) + (seen or 0)
    return PUZ.compiled_mod_notes({h: PyProgram.from_bytes(bytes(code))
                                   for h, code in conn.execute("SELECT mod_hash, code FROM unknown_mods")}, spends)


_compiled_mods_cache = {}  # (puzzles DB, its time of change) -> (compiled, notes)


def compiled_mods(db=CONF.DB_PUZZLES) -> tuple:
    """compiled_mods_of the puzzles DB, read again only when the DB changed; (empty, empty) when
    it can not be read"""
    try:
        key = (str(db), os.path.getmtime(db))
    except OSError:
        return {}, {}
    if key not in _compiled_mods_cache:
        try:
            conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
            try:
                value = compiled_mods_of(conn)
            finally:
                conn.close()
        except sqlite3.Error:
            return {}, {}
        _compiled_mods_cache.clear()
        _compiled_mods_cache[key] = value
    return _compiled_mods_cache[key]


def tree_node_role(position, parent, compiled=None, notes=None) -> str:
    """Where a node of a layer tree is in its parent: position None is the root.
    compiled, notes: compiled_mods; a body cut from a compiled mod is 'its mod, compiled', and
    the short note replaces it when that answer, or 'curried', may be wrong (tree_view gives the
    whole note)"""
    if position is None:
        return 'the puzzle'
    if position == PUZ.MOD_POSITION:
        note = (notes or {}).get(parent)
        if note:
            return note[0]
        return 'its mod, compiled' if parent in (compiled or {}) else 'its mod, curried'
    if parent in CONF.KNOWN_PUZZLES and CONF.KNOWN_PUZZLES[parent].get('inner_arg') == position:
        return f"argument {position}: the inner puzzle"
    return f"argument {position}"


NEAREST_TREES = 10


def nearest_known_trees(conn, collapsed, limit: int = NEAREST_TREES) -> list:
    """The known trees nearest to a folded tree with an unknown layer, the fewest edits first, then the
    most spent: [{edits, spends, fingerprint (layered, of its most spent puzzle), label, missing and
    added (the layers of the tree that are not in this one, and the other way round)}]. They have at
    least a layer in common: fewer edits than the nodes of the smaller tree"""
    size, found = sum(1 for _ in PUZ.nodes(collapsed)), []
    for key, spends in conn.execute(
            "SELECT m.collapsed_fingerprint, sum(t.seen_count) FROM tree_folds m JOIN trees t "
            "ON t.tree_fingerprint = m.tree_fingerprint WHERE m.known = 1 GROUP BY 1").fetchall():
        other = PUZ.parse_tree_fingerprint(key)
        smaller = min(size, sum(1 for _ in PUZ.nodes(other)))
        if smaller < 2 or set(PUZ.flat(other)).isdisjoint(PUZ.flat(collapsed)):
            continue
        edits = PUZ.tree_distance(collapsed, other)
        if edits < smaller:
            found.append((edits, -spends, key, other))
    out = []
    for edits, spends, key, other in sorted(found, key=lambda f: f[:3])[:limit]:
        fingerprint, reveal = conn.execute(
            "SELECT t.layered_puzzle_fingerprint, t.example_puzzle_reveal FROM tree_folds m JOIN trees t "
            "ON t.tree_fingerprint = m.tree_fingerprint WHERE m.collapsed_fingerprint = ? "
            "ORDER BY t.seen_count DESC LIMIT 1", (key,)).fetchone()
        here, there = Counter(PUZ.flat(collapsed)), Counter(PUZ.flat(other))
        out.append(dict(edits=edits, spends=-spends, fingerprint=fingerprint,
                        label=catalog_classification(fingerprint, reveal, example=True)['label'] or 'no name',
                        missing=[PUZ.label_name(h) for h in (here - there).elements()],
                        added=[PUZ.label_name(h) for h in (there - here).elements()]))
    return out


def tree_view(puzzle_reveal: bytes) -> dict:
    """The layer tree of a puzzle, for the screens (reads the puzzles DB: run it in a thread): rows (a
    row per node: depth, role, label, name, known, code matches), nearest (nearest_known_trees when a
    layer is unknown, else None), error (the index was not read)"""
    tree = PUZ.tree_of_puzzle(PyProgram.from_bytes(bytes(puzzle_reveal)))
    compiled, notes = compiled_mods()
    collapsed = PUZ.collapse_curried_mods(tree, compiled)
    out = dict(rows=None, nearest=None, error=None)
    matches, subtrees = {}, {}
    try:
        conn = sqlite3.connect(f"file:{CONF.DB_PUZZLES}?mode=ro", uri=True, timeout=5)
        try:
            for mod_hash, rank, other, share, jaccard in conn.execute(
                    "SELECT mod_hash, rank, other_hash, share, jaccard FROM unknown_mod_matches ORDER BY mod_hash, rank"):
                matches.setdefault(mod_hash, []).append((other, share, jaccard))
            subtrees = mod_subtree_counts(conn)
            if not tree_is_known(collapsed):
                out['nearest'] = nearest_known_trees(conn, collapsed)
        finally:
            conn.close()
    except sqlite3.Error as e:
        out['error'] = f"the trees were not read ({e}): run the tree_index job"

    rows = []

    def walk(node, depth, position, parent):
        label, children = node
        role = tree_node_role(position, parent, compiled, notes)
        known = label in CONF.KNOWN_PUZZLES or label in (PUZ.CURRIED_AGAIN, QUOTED_CONDITIONS_FINGERPRINT)
        n = subtrees.get(label, 0)
        texts = (PUZ.code_match_text(other, share, jaccard, n)
                 for other, share, jaccard in PUZ.code_matches_ordered(matches.get(label, []), n)[:2])
        code = ', '.join(dict.fromkeys(t for t in texts if t))  # 'too small' once
        rows.append(dict(depth=depth, role=role, label=label, name=PUZ.label_project_name(label), known=known, code=code))
        for child_position, child in children:
            walk(child, depth + 1, child_position, label)
    walk(tree, 0, None, None)
    out['rows'] = rows
    return out


def unknown_mod_uses(conn, db=CONF.DB_PUZZLES) -> dict:
    """mod hash -> [(tree fingerprint, layered puzzle fingerprint, spends, last height, roles)] for
    every puzzle mod of the puzzles DB not in the catalog (roles: where it is in that tree,
    tree_node_role; a mod can be in a tree more than once). db: the file of conn"""
    mods = {h for (h,) in conn.execute("SELECT mod_hash FROM unknown_mods") if h not in CONF.KNOWN_PUZZLES}
    uses = {h: [] for h in mods}
    compiled, notes = compiled_mods(db)

    def walk(node, position, parent, found):
        label, children = node
        if label in mods:
            found.setdefault(label, []).append(tree_node_role(position, parent, compiled, notes))
        for child_position, child in children:
            walk(child, child_position, label, found)
    for tree_fp, layered_fp, seen, last_height in conn.execute(
            "SELECT tree_fingerprint, layered_puzzle_fingerprint, seen_count, last_height FROM trees"):
        found = {}
        walk(PUZ.parse_tree_fingerprint(tree_fp), None, None, found)
        for mod_hash, roles in found.items():
            uses[mod_hash].append((tree_fp, layered_fp, seen, last_height, roles))
    return uses


def unknown_mod_curried(code: bytes) -> str:
    """What an unknown mod uncurries to: 'no' (it does not), 'one tree' (a single
    argument that is a tree: values curried in, or the table of a mod compiled with functions or
    constants, the same form; the walk can not tell them apart) or 'values' (two or more
    arguments: values curried in, the compiler puts its table in one; or one atom: most likely
    values, a compiled table is an atom only for a mod with a single constant)"""
    program = PyProgram.from_bytes(code)
    mod, args = program.uncurry()
    if mod is program:  # uncurry gives the program itself when it is not curried
        return 'no'
    args = list(args.as_iter())
    return 'one tree' if len(args) == 1 and args[0].pair else 'values'


def unknown_mods(db=CONF.DB_PUZZLES) -> dict:
    """The puzzle mods of the puzzles DB's trees that are not in the catalog, for the unknown
    puzzle mods view (reads the trees of the whole puzzles DB: run it in a thread). Returns
    error and mods: [dict of mod_hash, size (bytes of code), first_height,
    matches [(catalog puzzle, share, jaccard)] best first, subtrees (PUZ.code_match_kind),
    layered (layered puzzles it is in),
    trees, spends (of those trees), last_height, curried (unknown_mod_curried)], the most spent first"""
    out = dict(error=None, mods=[])
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        try:
            matches = {}
            for mod_hash, other, share, jaccard in conn.execute(
                    "SELECT mod_hash, other_hash, share, jaccard FROM unknown_mod_matches ORDER BY mod_hash, rank"):
                matches.setdefault(mod_hash, []).append((other, share, jaccard))
            subtrees = mod_subtree_counts(conn)
            uses = unknown_mod_uses(conn, db)
            for mod_hash, code, first_height in conn.execute("SELECT mod_hash, code, first_height FROM unknown_mods"):
                if mod_hash not in uses:
                    continue  # in the catalog since the scan
                used = uses[mod_hash]
                out['mods'].append(dict(mod_hash=mod_hash, size=len(code), first_height=first_height,
                                        curried=unknown_mod_curried(bytes(code)),
                                        matches=matches.get(mod_hash, []), subtrees=subtrees.get(mod_hash, 0),
                                        layered=len({u[1] for u in used}), trees=len(used),
                                        spends=sum(u[2] for u in used),
                                        last_height=max((u[3] for u in used if u[3] is not None), default=None)))
        finally:
            conn.close()
    except sqlite3.Error as e:
        out['error'] = f"the trees were not read ({e}): run the tree_index job"
    out['mods'].sort(key=lambda m: -m['spends'])
    return out


# EXPLORING: classification (internal/classification.md, "Guesses"): what each way of recognizing an
# unknown puzzle mod says about it, to compare them in the unknown puzzle mods view
def height_since(seconds: int, db=CONF.DB_PUZZLES):
    """The first transaction block of the last seconds, by the times of the blocks scanned
    (block_times, before the last one scanned), or None when there is none. The heights grow with
    the times: a binary search on the primary key"""
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        last = conn.execute("SELECT height, timestamp FROM block_times ORDER BY height DESC LIMIT 1").fetchone()
        if last is None:
            return None
        since = last[1] - seconds
        lo, hi = conn.execute("SELECT MIN(height) FROM block_times").fetchone()[0], last[0]
        while lo < hi:
            mid = (lo + hi) // 2
            row = conn.execute("SELECT timestamp FROM block_times WHERE height >= ? ORDER BY height LIMIT 1",
                               (mid,)).fetchone()
            if row[0] >= since:
                hi = mid
            else:
                lo = mid + 1
        return lo
    finally:
        conn.close()


GUESS_KINDS = {'mods': 'puzzles', 'tails': 'tails'}  # a kind of guess -> its word in a pack's name
GUESS_MAIN_FIELDS = {'mods': 'custody', 'tails': 'issuance'}  # null in a guess: not answered yet


def guess_files() -> list:
    """The guess files of CONF.GUESSES_DIR, a dict per file and kind of guess: file, analyst (its
    id), model, params, kind ('mods': unknown puzzle mods, 'tails': unknown TAIL mods), guesses
    {mod hash or TAIL mod key -> guess}, pack (the pack it answers, None for an older file). The
    file an analyst writes for a pack (<analyst id>_<pack>.json, a copy of the pack's answers.json:
    pack, analyst, model, params, kind, date, guesses) has one kind; its guesses take the pack
    (review) and the day (date) of the file, and those still null (their custody, their issuance)
    are left out: not answered yet. A file of the import before it (<model>_<puzzles|tails>_<day>.json)
    has the same fields but pack, its guesses their own review and date; an older file, one per
    analyst (reader, model, params, guesses, tails), gives one per kind it has"""
    out = []
    for path in sorted(CONF.GUESSES_DIR.glob('*.json')):
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError) as e:
            logging(debug_logger, "DEBUG", f"GUESSES {path} not read: {e}")
            continue
        if not isinstance(data, dict):
            continue
        base = dict(file=path, analyst=data.get('analyst') or data.get('reader') or path.stem,
                    model=data.get('model'), params=data.get('params'))
        if data.get('kind') in GUESS_KINDS:
            main = GUESS_MAIN_FIELDS[data['kind']]
            guesses = {key: {'review': data.get('pack'), 'date': data.get('date'), 'by': None, **g}
                       for key, g in (data.get('guesses') or {}).items()
                       if isinstance(g, dict) and g.get(main) is not None}
            out.append(dict(base, kind=data['kind'], guesses=guesses, pack=data.get('pack')))
            continue
        for kind, key in (('mods', 'guesses'), ('tails', 'tails')):
            if data.get(key):
                out.append(dict(base, kind=kind, guesses=data[key], pack=None))
    return out


def read_guesses(kind: str = 'mods') -> dict:
    """analyst -> {key -> guess} of a kind of guess ('mods': mod hash -> custody, sure, note,
    branches, effective, secret, review, date; 'tails': TAIL mod key -> issuance, name, project,
    sure, note, review, date), from every guess file (guess_files); of two guesses of one
    analyst, the newer. {} without them"""
    out = {}
    for f in guess_files():
        if f['kind'] != kind:
            continue
        mine = out.setdefault(f['analyst'], {})
        for key, g in f['guesses'].items():
            if key not in mine or (g.get('date') or '') >= (mine[key].get('date') or ''):
                mine[key] = g
    return out


def guessed_tails() -> dict:
    """TAIL mod key -> the analysts' guesses of it [(analyst, guess)], the newest first"""
    out = {}
    for analyst, guesses in read_guesses('tails').items():
        for key, g in guesses.items():
            out.setdefault(key, []).append((analyst, g))
    for gs in out.values():
        gs.sort(key=lambda ag: ag[1].get('date') or '', reverse=True)
    return out


def analyst_files() -> list:
    """The guess files for the name the unknown screen, a row per file and kind (guess_files):
    analyst, model, file, kind, guesses (how many), sure (the guesses it was sure of), values
    (custody, or issuance -> guesses), reviews (the packs imported), last (the date of its newest
    guess)"""
    out = []
    for f in guess_files():
        guesses = list(f['guesses'].values())
        field = 'issuance' if f['kind'] == 'tails' else 'custody'
        values = {}
        for g in guesses:
            values[g.get(field) or '-'] = values.get(g.get(field) or '-', 0) + 1
        models = {g.get('by') for g in guesses if g.get('by')}
        out.append(dict(analyst=f['analyst'], model=f['model'] or ', '.join(sorted(models)) or None, file=f['file'],
                        kind=f['kind'], guesses=len(guesses), sure=sum(bool(g.get('sure')) for g in guesses),
                        values=values, reviews=sorted({g.get('review') for g in guesses if g.get('review')}),
                        last=max((g.get('date') or '' for g in guesses), default='') or None))
    return out


# EXPLORING: classification (internal/classification.md, "Guesses"): the name the unknown screen
# makes packs with resources/puzzles/guess.py, in its own process; the analysts write their guess
# files themselves
GUESS_SCRIPT = Path('./resources/puzzles/guess.py')


def analyst_packs() -> list:
    """The packs of CONF.GUESS_PACKS_DIR, the newest first: name, kind ('mods', or 'tails' for a
    pack of TAIL mods), made, mods (its mods or TAIL mods), sheets (their keys per sheet), folder,
    instructions (its INSTRUCTIONS.md, None for a pack made before it), answers: a dict per
    analyst that answered some of it, the most first [{file (its guess file), analyst, answered
    (how many of its mods)}], from the guesses whose review is the pack (guess_files)"""
    if not CONF.GUESS_PACKS_DIR.is_dir():
        return []
    files = guess_files()
    out = []
    for folder in sorted(CONF.GUESS_PACKS_DIR.iterdir()):
        manifest_path = folder / 'pack.json'
        if not manifest_path.exists():
            continue
        try:
            manifest = json.loads(manifest_path.read_text())
        except (OSError, ValueError) as e:
            logging(debug_logger, "DEBUG", f"READER PACK {folder} not read: {e}")
            continue
        kind = manifest.get('kind') or 'mods'
        sheets = manifest.get('sheets', {})
        keys = {k for v in sheets.values() for k in v}
        answers = []
        for f in files:
            if f['kind'] != kind:
                continue
            n = sum(1 for k, g in f['guesses'].items() if k in keys and g.get('review') == folder.name)
            if n:
                answers.append(dict(file=f['file'], analyst=f['analyst'], answered=n))
        answers.sort(key=lambda a: -a['answered'])
        instructions = folder / (manifest.get('instructions') or 'INSTRUCTIONS.md')
        out.append(dict(name=folder.name, kind=kind, made=manifest.get('made', '-'), sheets=sheets, folder=folder,
                        since=manifest.get('since_height'),
                        instructions=instructions if instructions.exists() else None,
                        mods=sum(len(v) for v in sheets.values()), answers=answers))
    return sorted(out, key=lambda p: (p['made'], p['name']), reverse=True)


def next_pack_name(day: str, kind: str) -> str:
    """A free pack name for the day, kind 'mods' or 'tails' (what it holds): <puzzles|tails>_<day>,
    a number only for another one of that kind and day: _2, _3..."""
    name = f"{'tails' if kind == 'tails' else 'puzzles'}_{day}"
    n = 1
    while (CONF.GUESS_PACKS_DIR / (name if n == 1 else f"{name}_{n}")).exists():
        n += 1
    return name if n == 1 else f"{name}_{n}"


def run_guess_script(args: list, lines: list) -> int:
    """Run resources/puzzles/guess.py with args (pack) in its own process, its output
    appended to lines while it runs. Returns its exit code"""
    proc = subprocess.Popen([sys.executable, str(GUESS_SCRIPT), *args], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)
    for line in proc.stdout:
        lines.append(line.rstrip())
    return proc.wait()


def compute_mod_views(mods: list, db=CONF.DB_PUZZLES) -> dict:
    """mod hash -> what each way of recognizing it says, without the analysts (unknown_mod_views):
    code_guess (PUZ.code_guess: the catalog puzzle the labels name it after, None), recognizer
    (RECOGNIZEtiller.infer_custody as the walk runs it, static, on the mod as curried in its most
    spent tree: custody, summary and reasons, None when it can not be read), behaviour (the
    behaviour hint of that tree's layered puzzle: custody_hint, runs; None). A few seconds for
    all the mods (the code of each is read): the service keeps them in the puzzle cache"""
    import src.RECOGNIZEtiller as RECOGNIZE  # here: RECOGNIZEtiller imports PUZZLEtiller
    out = {}
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
    try:
        codes = {h: bytes(c) for h, c in conn.execute("SELECT mod_hash, code FROM unknown_mods")}
        for m in mods:
            h = m['mod_hash']
            view = dict(code_guess=PUZ.code_guess(m['matches'], m['subtrees']), recognizer=None, behaviour=None)
            row = conn.execute("SELECT layered_puzzle_fingerprint, example_puzzle_reveal FROM trees "
                               "WHERE tree_fingerprint LIKE ? ORDER BY seen_count DESC LIMIT 1", (f"%{h}%",)).fetchone()
            try:
                instance = None
                if row is not None and row[1]:
                    instance = RECOGNIZE.find_mod_instance_in_reveal(PUZ.hashed_program(row[1]), h)
                if instance is None and h in codes:
                    instance = PUZ.hashed_program(codes[h])
                if instance is not None:
                    layers = [CONF.KNOWN_PUZZLES[x]['name'] for x in PUZ.layer_hashes(row[0])
                              if x in CONF.KNOWN_PUZZLES] if row is not None else []
                    rec = RECOGNIZE.infer_custody(instance, layers)
                    view['recognizer'] = dict(custody=rec['custody'], summary=rec['summary'],
                                                  reasons=rec.get('reasons', []))
            except Exception as e:  # a program the recognizer does not expect
                logging(debug_logger, "DEBUG", f"UNKNOWN MOD VIEWS {h}: {e!r}")
            hint = BEHAVIOUR_HINTS.get(row[0]) if row is not None else None
            if hint:
                view['behaviour'] = dict(custody_hint=hint['custody_hint'], runs=hint['runs'])
            out[h] = view
    finally:
        conn.close()
    return out


def unknown_mod_views(mods: list, db=CONF.DB_PUZZLES) -> dict:
    """mod hash -> what each way of recognizing it says, for the mods of unknown_mods (run it in a
    thread): compute_mod_views, from the puzzle cache when it has them (the service keeps it), the
    others computed here and saved there; then the analysts (analyst -> guess, read_guesses: read
    each time, a new guess file shows at once)"""
    views = {}
    try:
        stamp = mod_views_stamp(db)
        views = {h: v for h, v in cached_mod_views(stamp, [m['mod_hash'] for m in mods]).items() if v}
    except Exception as e:  # no cache: all computed here
        stamp = None
        logging(debug_logger, "DEBUG", f"PUZZLE CACHE views not read: {e!r}")
    missing = [m for m in mods if m['mod_hash'] not in views]
    if missing:
        computed = compute_mod_views(missing, db)
        views.update(computed)
        if stamp is not None:
            try:
                save_mod_views(computed, stamp)
            except Exception as e:
                logging(debug_logger, "DEBUG", f"PUZZLE CACHE views not saved: {e!r}")
    guesses = read_guesses('mods')
    for h, view in views.items():
        view['readers'] = {r: g[h] for r, g in guesses.items() if h in g}
    return views


# --- the puzzle cache (CONF.DB_PUZZLE_CACHE) ------------------------------------------------------
# The classifications of the puzzles seen (catalog_classification, all puzzles and the screens that
# label them) and the views of the unknown puzzle mods (compute_mod_views) take seconds of Python:
# they are saved with a stamp of what they depend on, and computed again only when it changes.
# The service keeps the cache full (the puzzle_cache job, its own process, at a low priority);
# roto reads it, and saves what it computes itself. A row with another stamp is not used: the
# file can be deleted at any time, it only costs the time to fill it again.
PUZZLE_CACHE_VERSION = 1  # of the rows: a change of what they hold empties the cache
PUZZLE_CACHE_READ_EVERY = 5  # s between two reads of the cache by roto while classifications are missing
PUZZLE_CACHE_JOB = 'puzzle_cache'  # its OwnerLock
# the code the results come from: any change of these files computes them again
PUZZLE_CACHE_CODE = ('PUZZLEtiller.py', 'RECOGNIZEtiller.py', 'SCANtiller.py', 'CONFtiller.py', 'TYPEStiller.py')


def puzzle_cache_stamp() -> str:
    """What the classifications depend on, on disk now: the catalog (its puzzles and its
    overrides), the names of the unknown layered puzzles, the behaviour hints and the code that
    computes them (PUZZLE_CACHE_CODE). From the size and the time of change of each file (a few
    ms): any change, even a comment in the code, computes them again"""
    paths = sorted(Path(CONF.PUZZLE_CATALOG_DIR).rglob('*.json'))
    paths += [Path(CONF.UNKNOWN_LAYERED_PUZZLES_PATH), Path(CONF.BEHAVIOUR_HINTS_PATH)]
    paths += [Path(__file__).parent / name for name in PUZZLE_CACHE_CODE]
    content = [PUZZLE_CACHE_VERSION]
    for path in paths:
        try:
            stat = path.stat()
            content.append((str(path), stat.st_mtime_ns, stat.st_size))
        except FileNotFoundError:
            content.append((str(path), None))
    return hashlib.sha256(json.dumps(content).encode()).hexdigest()[:16]


def mod_views_stamp(db=CONF.DB_PUZZLES, stamp: str = None) -> str:
    """What the views of the unknown mods depend on: puzzle_cache_stamp and the last run of the
    tree_index job (the matches, the trees the mods are curried in)"""
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
    try:
        done_at = tree_index_state(conn).get('done_at')
    finally:
        conn.close()
    return f"{stamp or puzzle_cache_stamp()}-{done_at}"


def reveal_key(puzzle_reveal) -> str:
    """The example a classification was computed from: a puzzle seen again can get another one"""
    return hashlib.sha256(bytes(puzzle_reveal)).hexdigest()[:16] if puzzle_reveal else ''


def puzzle_cache_connect():
    CONF.DB_FOLDER.mkdir(exist_ok=True)
    conn = sqlite3.connect(CONF.DB_PUZZLE_CACHE, timeout=CONF.SQL_TIMEOUT)
    conn.execute("PRAGMA journal_mode=WAL")  # roto reads while the service writes
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS classifications (
            layered_puzzle_fingerprint TEXT PRIMARY KEY, stamp TEXT NOT NULL, reveal TEXT NOT NULL, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS mod_views (
            mod_hash TEXT PRIMARY KEY, stamp TEXT NOT NULL, data TEXT NOT NULL);
        DROP TABLE IF EXISTS spend_hours;
        DROP TABLE IF EXISTS spend_hours_meta;
        CREATE TABLE IF NOT EXISTS spend_series (
            layered_puzzle_fingerprint TEXT PRIMARY KEY,
            up_to_height INTEGER NOT NULL,
            times BLOB NOT NULL,
            sums BLOB NOT NULL
        );
    """)
    return conn


SPEND_SERIES_MIN_SPENDS = 10_000  # puzzles with fewer spends load per-block in milliseconds
SPEND_SERIES_REFRESH_BLOCKS = 5_000  # ~1 day of blocks before the service refreshes the exact blob
SPEND_SERIES_REORG_MARGIN = 64  # keep recent blocks outside the cached blob for reorg safety


def spend_series_meta() -> dict:
    """fingerprint -> up_to_height saved in spend_series; {} without the cache DB"""
    if not CONF.DB_PUZZLE_CACHE.exists():
        return {}
    conn = puzzle_cache_connect()
    try:
        return dict(conn.execute("SELECT layered_puzzle_fingerprint, up_to_height FROM spend_series").fetchall())
    finally:
        conn.close()


def spend_series_todo(entries: list) -> list:
    """Entries whose exact spend_series blob is missing, older than SPEND_SERIES_REFRESH_BLOCKS, or past last_height"""
    meta = spend_series_meta()
    return [e for e in entries if e.seen_count >= SPEND_SERIES_MIN_SPENDS and e.last_height and (
        e.layered_puzzle_fingerprint not in meta
        or e.last_height < meta[e.layered_puzzle_fingerprint]
        or e.last_height - meta[e.layered_puzzle_fingerprint] >= SPEND_SERIES_REFRESH_BLOCKS)]


def cached_spend_series(fingerprint: str):
    """(times: array('d'), sums: array('q'), up_to_height) from the puzzle cache, or None when not cached"""
    if not CONF.DB_PUZZLE_CACHE.exists():
        return None
    conn = puzzle_cache_connect()
    try:
        row = conn.execute("SELECT up_to_height, times, sums FROM spend_series WHERE layered_puzzle_fingerprint = ?",
                           (fingerprint,)).fetchone()
        if row is None:
            return None
        up_to_height, times_blob, sums_blob = row
    finally:
        conn.close()
    times = array('d')
    times.frombytes(zstd.decompress(times_blob))
    sums = array('q')
    sums.frombytes(zstd.decompress(sums_blob))
    return times, sums, up_to_height


def fill_spend_series(entries: list, db=CONF.DB_PUZZLES, log=print):
    """Build or incrementally refresh exact zstd-compressed per-block (times, sums) arrays for busy puzzles"""
    todo = spend_series_todo(entries)
    if not todo:
        return
    started = time.time()
    puzz_conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
    cache_conn = puzzle_cache_connect()
    try:
        for e in todo:
            fp = e.layered_puzzle_fingerprint
            row = puzz_conn.execute("SELECT id FROM puzzles WHERE layered_puzzle_fingerprint = ?", (fp,)).fetchone()
            if row is None:
                continue
            pid = row[0]
            max_height = puzz_conn.execute("SELECT MAX(height) FROM puzzle_spends_blocks WHERE puzzle_id = ?",
                                           (pid,)).fetchone()[0]
            if max_height is None:
                continue
            new_up_to = max(0, max_height - SPEND_SERIES_REORG_MARGIN)
            cached = cached_spend_series(fp)
            if cached is not None and 0 < cached[2] < new_up_to:
                times, sums, old_up_to = cached
                pairs = puzz_conn.execute(
                    "SELECT t.timestamp, b.spends FROM puzzle_spends_blocks b "
                    "JOIN block_times t ON t.height = b.height "
                    "WHERE b.puzzle_id = ? AND b.height > ? AND b.height <= ?",
                    (pid, old_up_to, new_up_to)).fetchall()
                if pairs:
                    pairs.sort()
                    if times and pairs[0][0] < times[-1]:
                        pairs = [(times[i], sums[i + 1] - sums[i]) for i in range(len(times))] + pairs
                        pairs.sort()
                        times = array('d', (t for t, _ in pairs))
                        sums = array('q', [0])
                        sums.extend(itertools.accumulate(n for _, n in pairs))
                    else:
                        total = sums[-1] if sums else 0
                        for t, n in pairs:
                            times.append(t)
                            total += n
                            sums.append(total)
            else:
                pairs = puzz_conn.execute(
                    "SELECT t.timestamp, b.spends FROM puzzle_spends_blocks b "
                    "JOIN block_times t ON t.height = b.height "
                    "WHERE b.puzzle_id = ? AND b.height <= ?",
                    (pid, new_up_to)).fetchall() if new_up_to > 0 else []
                pairs.sort()
                times = array('d', (t for t, _ in pairs))
                sums = array('q', [0])
                sums.extend(itertools.accumulate(n for _, n in pairs))
            with cache_conn:
                cache_conn.execute("INSERT OR REPLACE INTO spend_series VALUES (?, ?, ?, ?)",
                                   (fp, new_up_to, zstd.compress(times.tobytes(), 1),
                                    zstd.compress(sums.tobytes(), 1)))
    finally:
        cache_conn.close()
        puzz_conn.close()
    log(f"puzzle_cache: {len(todo):,} spend series updated in {time.time() - started:.1f} s")


def encode_classification(c: dict) -> str:
    """A classification as json: its (value, origin) tuples named, so they come back as tuples"""
    return json.dumps(dict(c, _tuples=[k for k, v in c.items() if isinstance(v, tuple)]))


def decode_classification(text: str) -> dict:
    c = json.loads(text)
    for key in c.pop('_tuples', []):
        c[key] = tuple(c[key])
    if c.get('status') is not None:
        c['status'] = TYPES.PuzzleStatus(c['status'])
    return c


def cached_classifications(entries: list, stamp: str) -> dict:
    """fingerprint -> classification of the entries the cache has with this stamp and their
    example (reveal_key); {} without the file"""
    if not CONF.DB_PUZZLE_CACHE.exists():
        return {}
    wanted = {e.layered_puzzle_fingerprint: reveal_key(e.example_puzzle_reveal) for e in entries}
    conn = puzzle_cache_connect()
    try:
        rows = conn.execute("SELECT layered_puzzle_fingerprint, reveal, data FROM classifications WHERE stamp = ?",
                            (stamp,)).fetchall()
    finally:
        conn.close()
    return {fp: decode_classification(data) for fp, reveal, data in rows if wanted.get(fp) == reveal}


def save_classifications(items: list, stamp: str):
    """items: [(entry, classification)]"""
    conn = puzzle_cache_connect()
    try:
        with conn:
            conn.executemany("INSERT OR REPLACE INTO classifications VALUES (?, ?, ?, ?)",
                             [(e.layered_puzzle_fingerprint, stamp, reveal_key(e.example_puzzle_reveal),
                               encode_classification(c)) for e, c in items])
    finally:
        conn.close()


def cached_mod_views(stamp: str, mod_hashes: list) -> dict:
    """mod hash -> its view (compute_mod_views) the cache has with this stamp, an empty one for a mod
    that is in the catalog by now (fill_puzzle_cache); {} without the file"""
    if not CONF.DB_PUZZLE_CACHE.exists():
        return {}
    wanted = set(mod_hashes)
    conn = puzzle_cache_connect()
    try:
        rows = conn.execute("SELECT mod_hash, data FROM mod_views WHERE stamp = ?", (stamp,)).fetchall()
    finally:
        conn.close()
    return {h: json.loads(data) for h, data in rows if h in wanted}


def save_mod_views(views: dict, stamp: str):
    conn = puzzle_cache_connect()
    try:
        with conn:
            conn.executemany("INSERT OR REPLACE INTO mod_views VALUES (?, ?, ?)",
                             [(h, stamp, json.dumps({k: v for k, v in view.items() if k != 'readers'}))
                              for h, view in views.items()])
    finally:
        conn.close()


def long_codes(entries: list, db=CONF.DB_PUZZLES) -> tuple:
    """The codes that take long to disassemble (PUZ.DISASSEMBLE_APART) and that the puzzle cache has not:
    (the reveals of the puzzles, the unknown mods and the catalog puzzles they are compared with)"""
    reveals = [bytes(e.example_puzzle_reveal) for e in entries
               if e.example_puzzle_reveal and len(e.example_puzzle_reveal) >= PUZ.DISASSEMBLE_APART]
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
    try:
        mods = [bytes(c) for (c,) in conn.execute("SELECT code FROM unknown_mods WHERE length(code) >= ?",
                                                  (PUZ.DISASSEMBLE_APART,))]
        for (h,) in conn.execute("SELECT DISTINCT other_hash FROM unknown_mod_matches").fetchall():
            code = CONF.catalog_bytecode(h) if h in CONF.KNOWN_PUZZLES else None
            if code and len(code) >= PUZ.DISASSEMBLE_APART:
                mods.append(bytes(code))
    except sqlite3.OperationalError:  # no such tables yet
        mods = []
    finally:
        conn.close()
    return tuple([code for code in codes if PUZ.saved_disassembly(code) is None] for codes in (reveals, mods))


def puzzle_cache_reason(entries: list, db=CONF.DB_PUZZLES) -> str:
    """Why the puzzle cache is to fill, or None: puzzles (entries: the catalog in memory) or
    unknown mods it has not with the stamps of now. Quick (a few queries): the service asks it
    from time to time and runs the puzzle_cache job"""
    stamp = puzzle_cache_stamp()
    missing = len(entries) - len(cached_classifications(entries, stamp))
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
    try:
        mod_hashes = [h for (h,) in conn.execute("SELECT mod_hash FROM unknown_mods")]
    except sqlite3.OperationalError:  # no unknown_mods table yet
        mod_hashes = []
    finally:
        conn.close()
    missing_views = len(mod_hashes) - len(cached_mod_views(mod_views_stamp(db, stamp), mod_hashes))
    codes = sum(map(len, long_codes(entries, db)))
    rollups = len(spend_series_todo(entries))
    parts = ([f"{missing:,} puzzles"] if missing else []) + ([f"{missing_views:,} unknown mods"] if missing_views else []) \
        + ([f"{codes:,} long codes"] if codes else []) + ([f"{rollups:,} spend series"] if rollups else [])
    return f"{' and '.join(parts)} not in it" if parts else None


def unknown_mods_in_catalog(db=CONF.DB_PUZZLES) -> list:
    """The mods of the unknown_mods table that the catalog has by now (tree_index did not run since)"""
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
    try:
        return [h for (h,) in conn.execute("SELECT mod_hash FROM unknown_mods") if h in CONF.KNOWN_PUZZLES]
    except sqlite3.OperationalError:  # no unknown_mods table yet
        return []
    finally:
        conn.close()


def fill_puzzle_cache(log=print, batch: int = 50):
    """The puzzle_cache job: the classifications of every puzzle of the puzzles DB and the views of
    every unknown mod that the cache has not with the stamps of now, computed and saved (by batch:
    a run stopped keeps what it did); the rows of other stamps deleted. A mod of unknown_mods that is
    in the catalog by now gets an empty view: else puzzle_cache_reason would miss it at every check,
    until tree_index takes it out"""
    CATALOG.load()
    entries, _ = CATALOG.snapshot()
    stamp = puzzle_cache_stamp()
    have = cached_classifications(entries, stamp)
    todo = [e for e in entries if e.layered_puzzle_fingerprint not in have]
    log(f"puzzle_cache: {len(todo):,} of {len(entries):,} puzzles to classify")
    started = time.time()
    for i in range(0, len(todo), batch):
        part = todo[i:i + batch]
        save_classifications([(e, e.classification()) for e in part], stamp)
    log(f"puzzle_cache: classified in {time.time() - started:.1f} s")
    mods = unknown_mods().get('mods') or []
    views_stamp = mod_views_stamp(stamp=stamp)
    have_views = cached_mod_views(views_stamp, [m['mod_hash'] for m in mods])
    todo_mods = [m for m in mods if m['mod_hash'] not in have_views]
    log(f"puzzle_cache: {len(todo_mods):,} of {len(mods):,} unknown mods to read")
    started = time.time()
    for i in range(0, len(todo_mods), batch):
        save_mod_views(compute_mod_views(todo_mods[i:i + batch]), views_stamp)
    log(f"puzzle_cache: unknown mods read in {time.time() - started:.1f} s")
    save_mod_views({h: {} for h in unknown_mods_in_catalog()}, views_stamp)
    # the text of the long codes, as the puzzle detail and the unknown mod show it: disassemble_puzzle
    # saves each. The whole reveal last: it says that its layers are done
    started, (reveals, codes) = time.time(), long_codes(entries)
    log(f"puzzle_cache: {len(reveals) + len(codes):,} long codes to disassemble")
    for code in reveals:
        PUZ.unroll_puzzle_to_nodes(PyProgram.from_bytes(code))
        PUZ.disassemble_puzzle(code)
    for code in codes:
        PUZ.disassemble_puzzle(code)
    log(f"puzzle_cache: disassembled in {time.time() - started:.1f} s")
    fill_spend_series(entries, log=log)
    conn = puzzle_cache_connect()
    try:
        with conn:
            gone = conn.execute("DELETE FROM classifications WHERE stamp != ?", (stamp,)).rowcount
            gone += conn.execute("DELETE FROM mod_views WHERE stamp != ?", (views_stamp,)).rowcount
    finally:
        conn.close()
    log(f"puzzle_cache: done, {gone:,} old rows deleted")


def unknown_mod_detail(mod_hash: str, db=CONF.DB_PUZZLES) -> dict:
    """One puzzle mod of the unknown puzzle mods view (run it in a thread): code (its CLVM as
    PUZ.clvm_tokens, to lay out at any width), size, first_height, matches, subtrees, catalog_code (catalog
    puzzle -> its clvm_tokens, for the matches), uses: [dict of
    layered_puzzle_fingerprint, tree_fingerprint, collapsed (the collapsed tree as text), label
    and status (catalog_classification of the example), spends, last_height, roles], the most
    spent first, error"""
    out = dict(code=None, size=None, first_height=None, matches=[], subtrees=0, catalog_code={}, uses=[], error=None)
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        try:
            row = conn.execute("SELECT code, first_height FROM unknown_mods WHERE mod_hash = ?", (mod_hash,)).fetchone()
            if row is None:
                out['error'] = "this puzzle mod is not in the index any more: go back (esc)"
                return out
            out['size'], out['first_height'] = len(row[0]), row[1]
            out['code'] = PUZ.clvm_tokens(PyProgram.from_bytes(bytes(row[0])))
            out['matches'] = conn.execute("SELECT other_hash, share, jaccard FROM unknown_mod_matches WHERE mod_hash = ? "
                                          "ORDER BY rank", (mod_hash,)).fetchall()
            out['subtrees'] = mod_subtree_counts(conn).get(mod_hash, 0)
            # the code of the catalog puzzles it is compared with, to show under its own
            for other, _, _ in out['matches']:
                program = PUZ.catalog_program(other)
                if program is not None:
                    out['catalog_code'][other] = PUZ.clvm_tokens(program)
            compiled = compiled_mods(db)[0]
            for tree_fp, layered_fp, seen, last_height, roles in unknown_mod_uses(conn, db).get(mod_hash, []):
                reveal = conn.execute("SELECT example_puzzle_reveal FROM trees WHERE tree_fingerprint = ?",
                                      (tree_fp,)).fetchone()[0]
                c = catalog_classification(layered_fp, reveal, example=True)
                out['uses'].append(dict(layered_puzzle_fingerprint=layered_fp, tree_fingerprint=tree_fp,
                                        collapsed=PUZ.tree_text(PUZ.collapse_curried_mods(
                                            PUZ.parse_tree_fingerprint(tree_fp), compiled)),
                                        label=c['label'], status=str(c['status']), spends=seen,
                                        last_height=last_height, roles=roles))
        finally:
            conn.close()
    except sqlite3.Error as e:
        out['error'] = f"the trees were not read ({e}): run the tree_index job"
    out['uses'].sort(key=lambda u: -u['spends'])
    return out


UPSERT_PUZZLE = """
    INSERT INTO puzzles (layered_puzzle_fingerprint, sub_puzzle_hashes, source, first_seen, last_seen,
                         seen_count, first_height, last_height, example_coin_id, example_height,
                         example_puzzle_reveal)
    VALUES (?,?,?,?,?,?,?,?,?,?,?)
    ON CONFLICT (layered_puzzle_fingerprint) DO UPDATE SET
        seen_count = seen_count + excluded.seen_count,
        first_seen = min(coalesce(first_seen, excluded.first_seen), coalesce(excluded.first_seen, first_seen)),
        last_seen = max(coalesce(last_seen, excluded.last_seen), coalesce(excluded.last_seen, last_seen)),
        first_height = min(coalesce(first_height, excluded.first_height), coalesce(excluded.first_height, first_height)),
        last_height = max(coalesce(last_height, excluded.last_height), coalesce(excluded.last_height, last_height)),
        -- an example spent on chain replaces one seen in the mempool
        example_coin_id = CASE WHEN example_height IS NULL AND excluded.example_height IS NOT NULL
                               THEN excluded.example_coin_id ELSE example_coin_id END,
        example_puzzle_reveal = CASE WHEN example_height IS NULL AND excluded.example_height IS NOT NULL
                                     THEN excluded.example_puzzle_reveal ELSE example_puzzle_reveal END,
        example_height = coalesce(example_height, excluded.example_height)
"""


def write_scan_result(conn, result: ScanResult, source: str = None):
    """Add a scan result to the DB (in the caller's transaction): counts are added, so the
    full scan and the live scanner can write the same puzzles"""
    source = source or SOURCE_CHAIN
    conn.executemany(UPSERT_PUZZLE, [
        (fp, json.dumps(f[0]), source, f[4], f[5], f[1], f[2], f[3], f[6], f[7], f[8])
        for fp, f in result.found.items()])
    conn.executemany(
        "INSERT INTO puzzle_spends_blocks (puzzle_id, height, spends) "
        "SELECT id, ?, ? FROM puzzles WHERE layered_puzzle_fingerprint = ? "
        "ON CONFLICT (puzzle_id, height) DO UPDATE SET spends = spends + excluded.spends",
        [(h, n, fp) for (fp, h), n in result.blocks.items()])
    conn.executemany("INSERT OR IGNORE INTO puzzle_reveals_stamps (puzzle_id, stamp) "
                     "SELECT id, ? FROM puzzles WHERE layered_puzzle_fingerprint = ?",
                     [(stamp, fp) for fp, stamp in result.split_stamps.items()])
    # not beside rows read with other rules: missing_reveals finds these blocks
    conn.executemany(
        "INSERT INTO puzzle_reveals_blocks (puzzle_id, height, revealed, spends) "
        "SELECT p.id, ?, ?, ? FROM puzzles p JOIN puzzle_reveals_stamps s ON s.puzzle_id = p.id "
        "WHERE p.layered_puzzle_fingerprint = ? AND s.stamp = ? "
        "ON CONFLICT (puzzle_id, height, revealed) DO UPDATE SET spends = spends + excluded.spends",
        [(h, revealed, n, fp, result.split_stamps[fp]) for (fp, h, revealed), n in result.reveals.items()])
    conn.executemany("INSERT OR REPLACE INTO block_times (height, timestamp) VALUES (?,?)",
                     result.block_times.items())


def write_live_hashes(conn, result: ScanResult, last_height: int):
    """Keep the header hashes of the live scanner's last LIVE_REORG_DEPTH heights (in the
    caller's transaction), to see a reorg"""
    keep = last_height - LIVE_REORG_DEPTH
    conn.executemany("INSERT OR REPLACE INTO live_blocks (height, header_hash) VALUES (?,?)",
                     [(h, hh) for h, hh in result.header_hashes.items() if h > keep])
    conn.execute("DELETE FROM live_blocks WHERE height <= ?", (keep,))


def missing_reveals(conn) -> dict:
    """height -> ids of the puzzles split by their solutions (splits_puzzle) whose spends there are not split:
    the blocks counted before it was done. The rows read with other rules are deleted first, so they are
    among them"""
    out = {}
    puzzles = conn.execute("SELECT p.id, p.layered_puzzle_fingerprint, s.stamp FROM puzzles p "
                           "LEFT JOIN puzzle_reveals_stamps s ON s.puzzle_id = p.id").fetchall()
    with conn:
        for pid, fingerprint, stamp in puzzles:
            if (stamp or '') != split_stamp(fingerprint):
                conn.execute("DELETE FROM puzzle_reveals_blocks WHERE puzzle_id = ?", (pid,))
                conn.execute("DELETE FROM puzzle_reveals_stamps WHERE puzzle_id = ?", (pid,))
                if splits_puzzle(fingerprint):
                    conn.execute("INSERT INTO puzzle_reveals_stamps VALUES (?, ?)", (pid, split_stamp(fingerprint)))
    for pid, fingerprint, _ in puzzles:
        if splits_puzzle(fingerprint):
            for height, in conn.execute(
                    "SELECT height FROM puzzle_spends_blocks b WHERE puzzle_id = ? AND NOT EXISTS (SELECT 1 FROM "
                    "puzzle_reveals_blocks r WHERE r.puzzle_id = b.puzzle_id AND r.height = b.height)", (pid,)):
                out.setdefault(height, []).append(pid)
    return out


def fill_reveals(conn, node_conn, todo: dict, seconds: float) -> int:
    """Split the spends of the blocks of missing_reveals by their solutions, the newest first, for this many seconds
    (taken out of todo), and save them. For the process that has the live scan lock: nobody else
    rolls heights back. A block that can not be read is left out. Returns how many blocks were read"""
    end, results, refs = time.time() + seconds, [], {}
    fingerprints = dict(conn.execute("SELECT id, layered_puzzle_fingerprint FROM puzzles"))
    stamps = {}  # id -> the split_stamp its spends are read with
    codes = {}  # id -> the code of one of its layers, to classify only the spends that have it
    for height in sorted(todo, reverse=True):
        if time.time() > end:
            break
        ids = {fingerprints[pid]: pid for pid in todo.pop(height) if pid in fingerprints}
        for fingerprint, pid in ids.items():
            stamps.setdefault(pid, split_stamp(fingerprint))
            if pid not in codes:
                known = [bytes(code) for code in map(CONF.catalog_bytecode, fingerprint.split('|')) if code]
                codes[pid] = max(known, key=len, default=b'')  # the longest: the least common
        these = {codes[pid] for pid in ids.values()}
        try:
            counts = {}
            for spend in spends_at_height(node_conn, height, refs).values():
                reveal = bytes(spend.puzzle_reveal)
                if any(code in reveal for code in these):
                    fingerprint = classify_puzzle(PUZ.hashed_program(reveal))[0]
                    pid = ids.get(fingerprint)
                    if pid is not None and stamps[pid] == split_stamp(fingerprint):
                        key = (pid, height, spend_split_key(fingerprint, spend))
                        counts[key] = counts.get(key, 0) + 1
        except Exception as e:
            logging(debug_logger, "DEBUG", f"PUZZLE SCAN revealed puzzles of block {height} not read: {e}")
            continue
        results.append(counts)
    with conn:
        # only where the spends are still counted: a scan of everything started meanwhile counts both again
        conn.executemany("INSERT OR IGNORE INTO puzzle_reveals_blocks (puzzle_id, height, revealed, spends) "
                         "SELECT b.puzzle_id, b.height, ?, ? FROM puzzle_spends_blocks b JOIN puzzle_reveals_stamps s "
                         "ON s.puzzle_id = b.puzzle_id WHERE b.puzzle_id = ? AND b.height = ? AND s.stamp = ?",
                         [(revealed, n, pid, height, stamps[pid]) for counts in results for (pid, height, revealed), n in counts.items()])
    return len(results)


def remove_heights(conn, start: int, end: int) -> int:
    """Take the counts of the heights [start, end) out of the DB (in the caller's transaction):
    their rows of puzzle_spends_blocks and their spends from seen_count, their block times and
    header hashes. A puzzle whose last height was in the range gets the last block it has left.
    first_height, first_seen and the example stay. Returns the spends removed"""
    # a puzzle spent in the range has its last height in it or after: few rows, then the primary key
    rows = conn.execute("""SELECT p.id, p.last_height, SUM(b.spends) FROM puzzles p
        JOIN puzzle_spends_blocks b ON b.puzzle_id = p.id AND b.height >= ? AND b.height < ?
        WHERE p.last_height >= ? GROUP BY p.id""", (start, end, start)).fetchall()
    for pid, last_height, spends in rows:
        conn.execute("UPDATE puzzles SET seen_count = seen_count - ? WHERE id = ?", (spends, pid))
        for table in ('puzzle_spends_blocks', 'puzzle_reveals_blocks'):
            conn.execute(f"DELETE FROM {table} WHERE puzzle_id = ? AND height >= ? AND height < ?", (pid, start, end))
        if last_height < end:
            last = conn.execute("SELECT MAX(height) FROM puzzle_spends_blocks WHERE puzzle_id = ?", (pid,)).fetchone()[0]
            if last is not None:
                ts = conn.execute("SELECT timestamp FROM block_times WHERE height = ?", (last,)).fetchone()
                conn.execute("UPDATE puzzles SET last_height = ?, last_seen = coalesce(?, last_seen) WHERE id = ?",
                             (last, ts[0] if ts else None, pid))
    conn.execute("DELETE FROM block_times WHERE height >= ? AND height < ?", (start, end))
    conn.execute("DELETE FROM live_blocks WHERE height >= ? AND height < ?", (start, end))
    return sum(r[2] for r in rows)



OVERRIDE_FIELDS = ('family', 'puzzle_type', 'custody', 'project')


def save_known_puzzle(layered_puzzle_fingerprint: str, sub_puzzle_hashes: list, sub_puzzle_names: list,
                      name: str, family: str = None, example_coin_id: str = None, tags: list = None,
                      overrides: dict = None, puzzle: PyProgram = None, by: str = CONF.OVERRIDE_BY_PERSON):
    """Save a name in catalog/overrides/layered_puzzle_overrides.json, and the overrides: family, puzzle_type,
    custody, project, each kept only when it is not the value the layers give (None removes
    it). Without overrides, family is the only one. An entry left with no name and no override
    is removed. Saving moves the entry out of puzzle_harvesting/layered_puzzles.json.
    tags: labels added by hand. puzzle: a puzzle reveal of the fingerprint, for the derived custody.
    by: who wrote it (CONF.OVERRIDE_BY_PERSON, the default: roto's screens; or an AI's model id): a
    person's save is also "checked" today, an AI's removes "checked" (nobody confirmed the change).
    The file is read from disk and only this entry changes, the edits made by hand stay.
    Raise ValueError if the file is not valid json."""
    changes = overrides if overrides is not None else {'family': family}
    derived = PUZ.classify_fingerprint(layered_puzzle_fingerprint, puzzle, overrides=False, example=True)

    def edit(layered: dict):
        entry = dict(layered.get(layered_puzzle_fingerprint, {}))
        if name:
            entry['name'] = name
        else:
            entry.pop('name', None)
        for field, value in changes.items():
            value = (value or '').strip() or None
            if value and value != derived[field][0]:
                entry[field] = value
            else:
                entry.pop(field, None)
        if tags:
            entry['tags'] = list(tags)
        overrides = {'name', 'family', 'puzzle_type', 'custody', 'project', 'tags'} & set(entry)
        if not overrides:
            return layered.pop(layered_puzzle_fingerprint, None) is not None
        entry['by'] = by
        if by == CONF.OVERRIDE_BY_PERSON:
            entry['checked'] = time.strftime('%Y-%m-%d')
        else:
            entry.pop('checked', None)
        entry['sub_puzzle_hashes'] = sub_puzzle_hashes
        entry['sub_puzzle_names'] = sub_puzzle_names
        if example_coin_id:
            entry['example_coin_id'] = example_coin_id
        layered[layered_puzzle_fingerprint] = entry

    with CONF.LAYERED_PUZZLES_LOCK:
        PUZ.update_catalog_file(CONF.LAYERED_PUZZLE_OVERRIDES_PATH, CONF.KNOWN_LAYERED_PUZZLES, edit)
    with CONF.UNKNOWN_LAYERED_PUZZLES_LOCK:
        if CONF.UNKNOWN_LAYERED_PUZZLES.pop(layered_puzzle_fingerprint, None) is not None:
            with open(CONF.UNKNOWN_LAYERED_PUZZLES_PATH, 'w') as f:
                json.dump(CONF.UNKNOWN_LAYERED_PUZZLES, f, indent=4)


@dataclass
class PuzzleEntry:
    layered_puzzle_fingerprint: str
    sub_puzzle_hashes: list
    source: str
    first_seen: float
    last_seen: float
    seen_count: int
    first_height: int
    last_height: int
    example_coin_id: str
    example_height: int
    example_puzzle_reveal: bytes

    def label(self):
        """Return (label, family, status)"""
        return catalog_label(self.layered_puzzle_fingerprint, self.example_puzzle_reveal, example=True)

    def classification(self):
        return catalog_classification(self.layered_puzzle_fingerprint, self.example_puzzle_reveal, example=True)

    def sub_puzzle_names(self):
        return [sub_puzzle_name(h) for h in self.sub_puzzle_hashes]

    @staticmethod
    def from_row(row):
        return PuzzleEntry(row[0], json.loads(row[1]), *row[2:])


class PuzzleCatalog:
    """All the puzzles seen. The DB is the source of truth (the full scan process writes it
    too); memory is a copy, updated by the live scanner and reloaded while the full scan runs."""

    COLUMNS = ("layered_puzzle_fingerprint, sub_puzzle_hashes, source, first_seen, last_seen, "
               "seen_count, first_height, last_height, example_coin_id, example_height, example_puzzle_reveal")

    def __init__(self, db_path):
        self.db_path = db_path
        self.lock = threading.Lock()  # memory
        self.db_lock = threading.Lock()  # the writes of this process, one at a time
        self.entries: dict[str, PuzzleEntry] = {}
        self.version = 0  # incremented on every change, the UI can use it to rebuild its tables
        self.reset_count = 0  # incremented by reset: a live scan in progress stops
        self._classes = {}  # fingerprint -> classification, see classifications()
        self._classes_generation = None
        self._classes_thread = None  # see classifications_ready()
        self._cache_read_at = 0  # the last read of the puzzle cache, see classifications_ready()

    def connection(self):
        conn = WDB.get_connection(self.db_path)
        conn.execute("PRAGMA busy_timeout = 60000")  # the full scan writes the same DB
        return conn

    def load(self):
        """Read every puzzle from the DB; harvest the new unknown combinations"""
        conn = self.connection()
        try:
            create_puzzles_db(conn)
            rows = conn.execute(f"SELECT {self.COLUMNS} FROM puzzles").fetchall()
            load_code_guesses(conn)
        finally:
            conn.close()
        entries = {row[0]: PuzzleEntry.from_row(row) for row in rows}
        with self.lock:
            new = [e for fp, e in entries.items() if fp not in self.entries]
            self.entries = entries
            self.version += 1
        with PUZ.harvest_batch():
            for entry in new:
                self.harvest(entry)

    @staticmethod
    def harvest(entry: 'PuzzleEntry'):
        """Put an unknown combination in puzzle_harvesting/ (PUZ.harvest_unknown)"""
        if not entry.example_puzzle_reveal:
            return
        try:
            PUZ.harvest_unknown(entry.layered_puzzle_fingerprint, entry.sub_puzzle_hashes,
                                PyProgram.from_bytes(bytes(entry.example_puzzle_reveal)))
        except Exception as e:
            logging(debug_logger, "DEBUG", f"PUZZLE HARVEST {entry.layered_puzzle_fingerprint[:40]} failed: {e}")

    def add_scan_result(self, result: ScanResult, live_range: tuple, after: int, reset_count: int = None):
        """Write the spends of the live scanner and update memory. live_range: (start, last)
        heights scanned by the live scanner; after: the live last height the scan went on from.
        Nothing is written (False) if the catalog was reset after the scan started (reset_count)
        or if the live last height in the DB is no longer after: another writer counted these
        heights, or rolled them back. The check and the write are one transaction that other
        processes wait for (BEGIN IMMEDIATE), so a height is counted once"""
        with self.db_lock:
            if reset_count is not None and reset_count != self.reset_count:
                return False
            conn = self.connection()
            try:
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    if self.live_last_height(conn) != after:
                        return False
                    write_scan_result(conn, result)
                    write_live_hashes(conn, result, live_range[1])
                    # stamp: the catalog it fingerprints with (refingerprint_blocker)
                    conn.execute("INSERT OR REPLACE INTO scan_state (job, start_height, last_height, updated_at, info) "
                                 "VALUES (?,?,?,?,?)", (LIVE_SCAN_JOB, live_range[0], live_range[1], time.time(),
                                                        json.dumps(dict(stamp=LOADED_FINGERPRINT_STAMP))))
            finally:
                conn.close()
            new = []
            with self.lock:
                for fp, f in result.found.items():
                    e = self.entries.get(fp)
                    if e is None:
                        e = PuzzleEntry(fp, f[0], SOURCE_CHAIN, f[4], f[5], 0, f[2], f[3], f[6], f[7], f[8])
                        self.entries[fp] = e
                        new.append(e)
                    e.seen_count += f[1]
                    e.first_seen = min(x for x in (e.first_seen, f[4]) if x is not None)
                    e.last_seen = max(x for x in (e.last_seen, f[5]) if x is not None)
                    e.first_height = min(x for x in (e.first_height, f[2]) if x is not None)
                    e.last_height = max(x for x in (e.last_height, f[3]) if x is not None)
                    if e.example_height is None:
                        e.example_coin_id, e.example_height, e.example_puzzle_reveal = f[6], f[7], f[8]
                self.version += 1
        for entry in new:
            self.harvest(entry)
        return True

    @staticmethod
    def live_last_height(conn):
        row = conn.execute("SELECT last_height FROM scan_state WHERE job = ?", (LIVE_SCAN_JOB,)).fetchone()
        return row[0] if row else None

    def start_live(self, height: int):
        """The first start of the live scanner: it counts from height on, the full scan takes
        what is before. Kept if another roto has just started it"""
        with self.db_lock:
            conn = self.connection()
            try:
                with conn:
                    conn.execute("INSERT OR IGNORE INTO scan_state (job, start_height, last_height, updated_at) "
                                 "VALUES (?,?,?,?)", (LIVE_SCAN_JOB, height, height - 1, time.time()))
            finally:
                conn.close()

    def live_block_hashes(self, since: int) -> dict:
        """height -> header hash of the blocks the live scanner counted, from since"""
        conn = self.connection()
        try:
            return dict(conn.execute("SELECT height, header_hash FROM live_blocks WHERE height >= ?", (since,)))
        finally:
            conn.close()

    def rollback_live(self, fork: int, after: int, reset_count: int) -> bool:
        """A reorg: take the counts of the heights from fork out (remove_heights), the live
        scanner counts them again from the node's main chain. Same check as add_scan_result"""
        with self.db_lock:
            if reset_count != self.reset_count:
                return False
            conn = self.connection()
            try:
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    if self.live_last_height(conn) != after:
                        return False
                    removed = remove_heights(conn, fork, after + 1)
                    conn.execute("UPDATE scan_state SET last_height = ?, updated_at = ? WHERE job = ?",
                                 (fork - 1, time.time(), LIVE_SCAN_JOB))
            finally:
                conn.close()
        logging(debug_logger, "DEBUG", f"PUZZLE CHAIN SCAN reorg: heights {fork:,}-{after:,} rolled back, "
                                       f"{removed:,} spends removed")
        self.load()  # the counts in memory
        return True

    def record_mempool(self, layered_puzzle_fingerprint: str, sub_puzzle_hashes: list, coin_id: str,
                       puzzle_reveal_hex: str):
        """A puzzle seen in the mempool: added if it is new, not counted (its spend is counted
        when it is in a block)"""
        with self.lock:
            if layered_puzzle_fingerprint in self.entries:
                return False
        now = time.time()
        reveal = bytes.fromhex(strip_0x(puzzle_reveal_hex))
        with self.db_lock:
            conn = self.connection()
            try:
                with conn:
                    conn.execute(UPSERT_PUZZLE, (layered_puzzle_fingerprint, json.dumps(sub_puzzle_hashes),
                                                 SOURCE_MEMPOOL, now, now, 0, None, None, coin_id, None, reveal))
            finally:
                conn.close()
        entry = PuzzleEntry(layered_puzzle_fingerprint, sub_puzzle_hashes, SOURCE_MEMPOOL, now, now, 0, None, None,
                            coin_id, None, reveal)
        with self.lock:
            self.entries.setdefault(layered_puzzle_fingerprint, entry)
            self.version += 1
        self.harvest(entry)
        return True

    def reset(self, live_start: int):
        """Delete every sighting and count (scan everything): the live scanner goes on from
        live_start, the full scan takes the heights before it"""
        with self.db_lock:
            conn = self.connection()
            try:
                with conn:
                    for table in ('puzzles', 'scan_chunks', 'scan_state', 'puzzle_spends_blocks', 'block_times',
                                  'live_blocks', 'puzzle_reveals_blocks', 'puzzle_reveals_stamps'):
                        conn.execute(f"DELETE FROM {table}")
                    conn.execute("INSERT INTO scan_state (job, start_height, last_height, updated_at) VALUES (?,?,?,?)",
                                 (LIVE_SCAN_JOB, live_start, live_start - 1, time.time()))
            finally:
                conn.close()
            with self.lock:
                self.entries = {}
                self.version += 1
                self.reset_count += 1

    def set_name(self, layered_puzzle_fingerprint: str, name: str, family: str):
        """Save the name and family in layered_puzzle_overrides.json, an empty name removes the puzzle"""
        self.set_classification(layered_puzzle_fingerprint, name, {'family': family})

    def set_classification(self, layered_puzzle_fingerprint: str, name: str, overrides: dict):
        """Save the name and the overrides (family, puzzle_type, custody, project; None: the
        value the layers give) in layered_puzzle_overrides.json"""
        with self.lock:
            entry = self.entries[layered_puzzle_fingerprint]
            sub_puzzle_hashes = list(entry.sub_puzzle_hashes)
            example_coin_id = entry.example_coin_id
        # names from the shared catalogs only: unknown_puzz_NN names exist only in the local puzzle_harvesting/puzzles.json
        sub_puzzle_names = [CONF.KNOWN_PUZZLES[h]['name'] if h in CONF.KNOWN_PUZZLES else sub_puzzle_name(h)
                            for h in sub_puzzle_hashes]
        sub_puzzle_names = [name if not name.startswith('unknown_puzz_') else CONF.UNKNOWN_PUZZLE
                            for name in sub_puzzle_names]
        reveal = self.entries[layered_puzzle_fingerprint].example_puzzle_reveal
        save_known_puzzle(layered_puzzle_fingerprint, sub_puzzle_hashes, sub_puzzle_names, name, example_coin_id=example_coin_id,
                          overrides=overrides, puzzle=PyProgram.from_bytes(bytes(reveal)) if reveal else None)
        with self.lock:
            self.version += 1
        PUZ.bump_catalog_generation()

    def scan_state(self) -> dict:
        """job -> row of scan_state (start_height, last_height, end_height, updated_at, info dict)"""
        conn = self.connection()
        try:
            rows = conn.execute("SELECT job, start_height, last_height, end_height, updated_at, info "
                                "FROM scan_state").fetchall()
        finally:
            conn.close()
        return {r[0]: dict(start_height=r[1], last_height=r[2], end_height=r[3], updated_at=r[4],
                           info=json.loads(r[5]) if r[5] else {}) for r in rows}

    def get(self, layered_puzzle_fingerprint: str):
        with self.lock:
            entry = self.entries.get(layered_puzzle_fingerprint)
            return replace(entry) if entry else None

    def snapshot(self):
        with self.lock:
            return [replace(entry) for entry in self.entries.values()], self.version

    def classifications(self, entries: list) -> dict:
        """fingerprint -> classification (catalog_classification) of the entries, cached: it
        changes only with the catalog files (PUZ.catalog_generation)"""
        generation = PUZ.catalog_generation()
        if generation != self._classes_generation:
            self._classes, self._classes_generation = {}, generation
        out = {}
        for e in entries:
            c = self._classes.get(e.layered_puzzle_fingerprint)
            if c is None:
                c = self._classes[e.layered_puzzle_fingerprint] = e.classification()
            out[e.layered_puzzle_fingerprint] = c
        return out

    # a few new puzzles (e.g. from the live scan) are classified right away, more in a thread
    CLASSIFY_NOW = 20

    def classifications_ready(self, entries: list, threads: list = None, threads_lock=None):
        """classifications() without waiting: the classifications of the entries if they are
        all known, None otherwise, and a daemon thread computes them (added to threads, e.g.
        screenState.running_threads): call it again in the next frames. Classifying the
        catalog takes seconds (PUZ.walk_custody): they come from the puzzle cache when it has them
        (read again every PUZZLE_CACHE_READ_EVERY while some are missing: the service fills it),
        the others are computed in the thread and saved there"""
        generation = PUZ.catalog_generation()
        if generation != self._classes_generation:
            self._classes, self._classes_generation = {}, generation
            self._cache_read_at = 0
        classes = self._classes
        missing = [e for e in entries if e.layered_puzzle_fingerprint not in classes]
        if len(missing) > self.CLASSIFY_NOW and time.time() - self._cache_read_at > PUZZLE_CACHE_READ_EVERY:
            self._cache_read_at = time.time()
            try:
                classes.update(cached_classifications(missing, puzzle_cache_stamp()))
            except Exception as e:  # no cache: computed here
                logging(debug_logger, "DEBUG", f"PUZZLE CACHE classifications not read: {e!r}")
            missing = [e for e in missing if e.layered_puzzle_fingerprint not in classes]
        if len(missing) <= self.CLASSIFY_NOW:
            for e in missing:
                classes[e.layered_puzzle_fingerprint] = e.classification()
            return {e.layered_puzzle_fingerprint: classes[e.layered_puzzle_fingerprint] for e in entries}
        if self._classes_thread is None or not self._classes_thread.is_alive():
            def classify():
                stamp, done = puzzle_cache_stamp(), []
                for e in missing:
                    if e.layered_puzzle_fingerprint not in classes:
                        # classes is the dict of this generation: a newer one starts again
                        c = classes[e.layered_puzzle_fingerprint] = e.classification()
                        done.append((e, c))
                # saved for the next start, unless the catalog changed meanwhile (some would come
                # from the old files) or what they depend on changed on disk
                if done and generation == PUZ.catalog_generation() and stamp == puzzle_cache_stamp():
                    try:
                        save_classifications(done, stamp)
                    except Exception as e:
                        logging(debug_logger, "DEBUG", f"PUZZLE CACHE classifications not saved: {e!r}")
            self._classes_thread = threading.Thread(target=classify, daemon=True, name='classify puzzles')
            self._classes_thread.start()
            if threads is not None:
                with threads_lock or contextlib.nullcontext():
                    threads.append(self._classes_thread)
        return None

    def classifications_progress(self) -> int:
        """How many entries are classified (in this catalog generation)"""
        return len(self._classes)

    def example_reveal(self, layered_puzzle_fingerprint: str):
        """The example puzzle reveal of an entry, None when it has none. Without the lock: it is
        called while the lock is held (label -> catalog_classification), a dict read is safe"""
        entry = self.entries.get(layered_puzzle_fingerprint)
        return entry.example_puzzle_reveal if entry is not None else None

    def label(self, layered_puzzle_fingerprint: str):
        with self.lock:
            entry = self.entries.get(layered_puzzle_fingerprint)
            if entry is not None:
                return entry.label()
        return catalog_label(layered_puzzle_fingerprint)

    def families(self):
        """The families of taxonomy_overrides.json"""
        with CONF.LAYERED_PUZZLES_LOCK:
            return list(CONF.TAXONOMY.get('families', {}))


def scan_coin_spend(catalog: PuzzleCatalog, coin_spend: dict, puzzle_hash_cache: dict):
    """Classify the puzzle of a mempool coin spend (rpc json) and add it to the catalog if it
    is new. Return the layered puzzle fingerprint."""
    coin = coin_spend['coin']
    puzzle_hash = strip_0x(coin['puzzle_hash'])

    cached = puzzle_hash_cache.get(puzzle_hash)
    if cached is not None:
        layered_puzzle_fingerprint, sub_puzzle_hashes = cached
    else:
        puzzle = PyProgram.fromhex(strip_0x(coin_spend['puzzle_reveal']))
        hit = classify_puzzle(puzzle)  # one object per fingerprint (shared_classification)
        layered_puzzle_fingerprint, sub_puzzle_hashes = hit
        if len(puzzle_hash_cache) > PUZZLE_HASH_CACHE_SIZE:
            puzzle_hash_cache.clear()
        puzzle_hash_cache[puzzle_hash] = hit

    coin_id = UTILS.calc_coin_id(coin['parent_coin_info'], coin['puzzle_hash'], coin['amount']).hex()
    catalog.record_mempool(layered_puzzle_fingerprint, sub_puzzle_hashes, coin_id, coin_spend['puzzle_reveal'])
    return layered_puzzle_fingerprint


class ChainPuzzleScanner:
    """Count the puzzles spent in every new block, from the node DB. The first time it starts
    at the tip: the heights before are the full scan's. It goes on from the last height it
    scanned, also after a stop (a gap is filled when roto starts again)."""

    BATCH_BLOCKS = 50  # blocks written to the DB together
    REVEALS_SECONDS = 5  # s a round reads the revealed puzzles of old blocks, the newest first: half an hour of them in all, once

    def __init__(self, catalog: PuzzleCatalog, delay: float):
        self.catalog = catalog
        self.delay = delay
        self.status = 'waiting'
        self.start_height = None
        self.last_height = None
        self.tip = None
        self.puzzle_hash_cache = {}
        self.thread = None
        self.wake = threading.Event()
        self.owner_lock = UTILS.OwnerLock(LIVE_SCAN_LOCK)  # held while this process is the one that scans
        self.followed_height = None  # the live last height of the DB, while another process scans
        self.reveals_todo = None  # missing_reveals, read at the first round and when the rules change
        self.reveals_generation = None  # the PUZ.catalog_generation it was read with

    def start(self):
        self.thread = threading.Thread(target=self.run, daemon=True, name='puzzle chain scanner')
        self.thread.start()

    def run(self):
        while True:
            try:
                self.scan()
            except Exception as e:
                self.status = f'error: {e}'
                logging(debug_logger, "DEBUG", f"PUZZLE CHAIN SCAN error: {e}")
                UTILS.logging_traceback('PUZZLE CHAIN SCAN')
            try:
                FULL_SCAN.follow(self.catalog)
            except Exception as e:
                logging(debug_logger, "DEBUG", f"PUZZLE FULL SCAN follow error: {e}")
                UTILS.logging_traceback('PUZZLE FULL SCAN')
            try:
                follow_refingerprint(self.catalog)
            except Exception as e:
                logging(debug_logger, "DEBUG", f"PUZZLE REFINGERPRINT follow error: {e}")
            self.wake.wait(self.delay)
            self.wake.clear()

    def take_lock(self) -> bool:
        """One live scanner per DB: a second process would scan the same blocks for nothing (its
        writes are refused anyway, see add_scan_result)"""
        return self.owner_lock.take()

    def follow_owner(self):
        """While another process scans (the service): reload the catalog when it counted new
        blocks, so the puzzle views follow the chain (a load takes some 10 ms for 1,300 puzzles)"""
        # EXPLORING: services (internal/services.md)
        conn = self.catalog.connection()
        try:
            last = self.catalog.live_last_height(conn)
        finally:
            conn.close()
        if last != self.followed_height:
            if self.followed_height is not None:
                self.catalog.load()
            self.followed_height = self.last_height = last

    def find_fork(self, node_conn):
        """The first height counted whose block is no longer in the node's main chain (a
        reorg), None if they all are"""
        counted = self.catalog.live_block_hashes(self.last_height - LIVE_REORG_DEPTH + 1)
        if not counted:
            return None
        main = dict(node_conn.execute("SELECT height, header_hash FROM full_blocks WHERE in_main_chain = 1 "
                                      "AND height >= ? AND height <= ?", (min(counted), self.last_height)))
        return next((h for h in sorted(counted) if main.get(h) != counted[h]), None)

    def scan(self):
        if not self.take_lock():
            self.status = f'scanned by {self.owner_lock.owner_status()}'
            self.follow_owner()
            return
        self.followed_height = None
        reset_count = self.catalog.reset_count
        node_conn = node_connection()
        try:
            self.tip = chain_tip(node_conn)
            state = self.catalog.scan_state().get(LIVE_SCAN_JOB)
            if state is None:
                # first start: from the tip, the full scan takes what is before
                self.catalog.start_live(self.tip)
                state = self.catalog.scan_state()[LIVE_SCAN_JOB]
            self.start_height, self.last_height = state['start_height'], state['last_height']
            fork = self.find_fork(node_conn)
            if fork is not None:
                self.status = f'reorg: counting blocks {fork:,}-{self.last_height:,} again'
                old_hash = self.catalog.live_block_hashes(fork).get(fork)
                row = node_conn.execute("SELECT header_hash FROM full_blocks WHERE in_main_chain = 1 AND height = ?",
                                        (fork,)).fetchone()
                if not self.catalog.rollback_live(fork, self.last_height, reset_count):
                    return
                WDB.add_events([reorg_event(fork, self.last_height, self.tip, old_hash, row[0] if row else None)])
                self.last_height = fork - 1
            height = self.last_height + 1
            while height <= self.tip:
                end = min(height + self.BATCH_BLOCKS, self.tip + 1)
                self.status = f'scanning blocks {height:,}-{end - 1:,} of {self.tip:,}'
                result = scan_heights(height, end, node_conn, self.puzzle_hash_cache)
                if not self.catalog.add_scan_result(result, (self.start_height, end - 1), self.last_height,
                                                    reset_count):
                    return  # reset, or another writer: start again from the new state
                self.last_height = end - 1
                height = end
            self.fill_reveals(node_conn)
        finally:
            node_conn.close()
        left = f' | what the solutions say: {len(self.reveals_todo):,} old blocks to read' if self.reveals_todo else ''
        self.status = f'up to date at {self.last_height:,}{left}'

    def fill_reveals(self, node_conn):
        """The split of the blocks counted before it was done, or with other rules, a few seconds a round"""
        generation = PUZ.catalog_generation()
        if generation != self.reveals_generation:
            self.reveals_todo, self.reveals_generation = None, generation
        if self.reveals_todo == {}:
            return
        conn = self.catalog.connection()  # without db_lock: it reads for seconds, its write is one transaction
        try:
            if self.reveals_todo is None:
                self.reveals_todo = missing_reveals(conn)
            fill_reveals(conn, node_conn, self.reveals_todo, self.REVEALS_SECONDS)
        finally:
            conn.close()


class FullScanJob:
    """The full scan of the chain: a separate process (the full_scan job of LAUNCHtiller) that scans the heights
    [0, end) in chunks with several workers and writes DB_PUZZLES. It survives a restart of
    roto and can be resumed: the chunks done are in scan_chunks."""

    def __init__(self):
        self.chunks_seen = None  # chunks done at the last follow: reload the catalog when it changes
        self.message = None

    def state(self, catalog: PuzzleCatalog) -> dict:
        """end, pid, running, chunks done and total, spends, started_at, finished_at"""
        full = catalog.scan_state().get(FULL_SCAN_JOB)
        conn = catalog.connection()
        try:
            done, spends, last_done = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(spends), 0), MAX(done_at) FROM scan_chunks").fetchone()
            ranges = conn.execute("SELECT start, end FROM scan_chunks ORDER BY start").fetchall()
        finally:
            conn.close()
        out = dict(end=None, pid=None, running=False, chunks_done=done, chunks_total=0, spends=spends,
                   ranges=ranges, last_done=last_done, info={}, eta=None)
        if full is not None:
            info = full['info']
            out.update(end=full['end_height'], pid=info.get('pid'), info=info,
                       chunks_total=-(-full['end_height'] // info.get('chunk', FULL_SCAN_CHUNK)))
            out['running'] = process_alive(info.get('pid'))
            # the time left, from the chunks done since this run started
            started = info.get('started_at') or 0
            conn = catalog.connection()
            try:
                since = conn.execute("SELECT COUNT(*) FROM scan_chunks WHERE done_at >= ?", (started,)).fetchone()[0]
            finally:
                conn.close()
            if out['running'] and since:
                out['eta'] = (time.time() - started) / since * (out['chunks_total'] - done)
        return out

    def start(self, catalog: PuzzleCatalog, fresh: bool, workers: int):
        """Start the full scan process; fresh: delete everything and scan from height 0 to the tip"""
        if UTILS.OwnerLock(REFINGERPRINT_JOB).held():  # it would write the fingerprints being changed
            self.message = "full scan not started: the fingerprints are being computed again, try in a minute"
            return
        tip = chain_tip()
        if fresh:
            catalog.reset(tip + 1)
            end = tip + 1
        else:
            end = (catalog.scan_state().get(FULL_SCAN_JOB) or {}).get('end_height') or tip + 1
        FULL_SCAN_LOG.parent.mkdir(parents=True, exist_ok=True)
        log = open(FULL_SCAN_LOG, 'a')
        process = subprocess.Popen([sys.executable, '-m', 'src.LAUNCHtiller', 'full_scan', str(catalog.db_path),
                                    '--to', str(end), '--workers', str(workers), '--chunk', str(FULL_SCAN_CHUNK)],
                                   stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                                   cwd=os.getcwd())
        info = dict(pid=process.pid, workers=workers, chunk=FULL_SCAN_CHUNK, started_at=time.time())
        with catalog.db_lock:
            conn = catalog.connection()
            try:
                with conn:
                    conn.execute("INSERT OR REPLACE INTO scan_state (job, start_height, end_height, updated_at, info) "
                                 "VALUES (?,?,?,?,?)", (FULL_SCAN_JOB, 0, end, time.time(), json.dumps(info)))
            finally:
                conn.close()
        self.message = f"full scan started: heights 0-{end - 1:,}, {workers} workers"

    def stop(self, catalog: PuzzleCatalog):
        pid = self.state(catalog)['pid']
        if process_alive(pid):
            os.killpg(pid, signal.SIGTERM)  # the workers are in its process group
            self.message = "full scan stopped: resume it to scan the chunks left"

    def follow(self, catalog: PuzzleCatalog):
        """Called by the live scanner loop: reload the catalog when the full scan wrote new chunks"""
        conn = catalog.connection()
        try:
            done = conn.execute("SELECT COUNT(*) FROM scan_chunks").fetchone()[0]
        finally:
            conn.close()
        if done != self.chunks_seen:
            if self.chunks_seen is not None:
                catalog.load()
            self.chunks_seen = done


def process_alive(pid) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    # a finished child of this process stays a zombie until it is waited for
    try:
        done, _ = os.waitpid(pid, os.WNOHANG)
        return done == 0
    except ChildProcessError:
        return True  # not our child (started by an earlier roto): alive


def coverage(catalog: PuzzleCatalog, tip: int) -> dict:
    """The heights [0, tip] counted by the full scan and the live scanner: covered heights,
    the gaps (the first ones), the spends counted"""
    full = FULL_SCAN.state(catalog)
    live = catalog.scan_state().get(LIVE_SCAN_JOB)
    ranges = [(s, e) for s, e in full['ranges']]
    if live is not None and live['last_height'] >= live['start_height']:
        ranges.append((live['start_height'], live['last_height'] + 1))
    ranges.sort()
    covered, gaps, at = 0, [], 0
    for s, e in ranges:
        s, e = max(s, at), min(e, tip + 1)
        if s > at:
            gaps.append((at, s))
        if e > s:
            covered += e - s
            at = e
    if at <= tip:
        gaps.append((at, tip + 1))
    entries, _ = catalog.snapshot()
    return dict(tip=tip, covered=covered, gaps=gaps, spends=sum(e.seen_count for e in entries),
                puzzles=len(entries), full=full, live=live)


def first_height_since(conn, since: float):
    """The first height of block_times with a time from since (the times grow with the
    height): a binary search on the primary key. None if no block is that recent"""
    lo, hi = conn.execute("SELECT MIN(height), MAX(height) FROM block_times").fetchone()
    if hi is None or conn.execute("SELECT timestamp FROM block_times WHERE height = ?", (hi,)).fetchone()[0] < since:
        return None
    while lo < hi:
        mid = (lo + hi) // 2
        # the first block at mid or after (not every height is a transaction block)
        h, t = conn.execute("SELECT height, timestamp FROM block_times WHERE height >= ? ORDER BY height LIMIT 1",
                            (mid,)).fetchone()
        if t >= since:
            hi = mid  # no block in [mid, h): every height from mid is in
        else:
            lo = h + 1
    return lo


class WindowCounts:
    """Spends per puzzle in a time window, counted in a thread (a month of spends takes a few
    hundred ms) and kept until the catalog changes"""

    MAX_AGE = 15  # s, a result is reused for this long after the catalog changed

    def __init__(self, catalog: PuzzleCatalog):
        self.catalog = catalog
        self.lock = threading.Lock()
        self.results = {}  # window -> (version, computed_at, counts)
        self.running = set()

    def get(self, window: str):
        """fingerprint -> spends in the window, or None while it is counted the first time"""
        version = self.catalog.version
        with self.lock:
            cached = self.results.get(window)
            fresh = cached is not None and (cached[0] == version or time.time() - cached[1] < self.MAX_AGE)
            if not fresh and window not in self.running:
                self.running.add(window)
                threading.Thread(target=self._count, args=(window, version), daemon=True,
                                 name=f'puzzle window {window}').start()
        return cached[2] if cached else None

    def _count(self, window: str, version: int):
        try:
            counts = self.count(window)
            with self.lock:
                self.results[window] = (version, time.time(), counts)
        except Exception as e:
            logging(debug_logger, "DEBUG", f"PUZZLE WINDOW {window} error: {e}")
        finally:
            with self.lock:
                self.running.discard(window)

    def count(self, window: str) -> dict:
        seconds = TIME_WINDOWS[window]
        if seconds is None:
            entries, _ = self.catalog.snapshot()
            return {e.layered_puzzle_fingerprint: e.seen_count for e in entries}
        since = time.time() - seconds
        conn = self.catalog.connection()
        try:
            first = first_height_since(conn, since)
            if first is None:
                return {}
            # one range of the primary key (puzzle_id, height) a puzzle
            rows = conn.execute(
                "SELECT p.layered_puzzle_fingerprint, (SELECT SUM(b.spends) FROM puzzle_spends_blocks b "
                "WHERE b.puzzle_id = p.id AND b.height >= ?) AS n FROM puzzles p", (first,)).fetchall()
        finally:
            conn.close()
        return {fp: n for fp, n in rows if n}


class RevealCounts(WindowCounts):
    """The spends in a time window of the puzzles split by their solutions (splits_puzzle), by what they say:
    fingerprint -> [(label, spends)], the most first"""

    def count(self, window: str) -> dict:
        seconds = TIME_WINDOWS[window]
        conn = self.catalog.connection()
        try:
            first = 0 if seconds is None else first_height_since(conn, time.time() - seconds)
            return {} if first is None else revealed_counts(conn, first)
        finally:
            conn.close()


def revealed_counts(conn, first_height: int = 0) -> dict:
    """See RevealCounts; the builds of a puzzle have one label, so they are summed"""
    out = {}
    for fingerprint, revealed, n in conn.execute(
            "SELECT p.layered_puzzle_fingerprint, r.revealed, SUM(r.spends) FROM puzzle_reveals_blocks r "
            "JOIN puzzles p ON p.id = r.puzzle_id WHERE r.height >= ? GROUP BY r.puzzle_id, r.revealed", (first_height,)):
        labels, label = out.setdefault(fingerprint, {}), split_label(revealed)
        labels[label] = labels.get(label, 0) + n
    # nothing recognized: no split to show
    return {fp: sorted(labels.items(), key=lambda i: (-i[1], i[0])) for fp, labels in out.items() if set(labels) != {NO_ACTION_LABEL}}


def revealed_rows(conn, layered_puzzle_fingerprint: str) -> list:
    """What the spends of one puzzle revealed: (label, spends, first height, last height, the revealed puzzles as
    saved), the most first"""
    out = {}
    for revealed, n, first, last in conn.execute(
            "SELECT r.revealed, SUM(r.spends), MIN(r.height), MAX(r.height) FROM puzzle_reveals_blocks r "
            "JOIN puzzles p ON p.id = r.puzzle_id WHERE p.layered_puzzle_fingerprint = ? GROUP BY r.revealed",
            (layered_puzzle_fingerprint,)):
        label = split_label(revealed)
        o = out.get(label, (label, 0, first, last, []))
        out[label] = (label, o[1] + n, min(o[2], first), max(o[3], last), o[4] + [revealed])
    return sorted(out.values(), key=lambda o: (-o[1], o[0]))


@dataclass
class MempoolTx:
    tx_id: str
    cost: int
    fee: int
    coins_in: int
    coins_out: int
    layered_puzzle_fingerprints: list  # layered puzzle fingerprint of each coin spend
    removal_coin_ids: list
    spend_bundle: dict  # the whole bundle (RPC json), to explore it
    added_at: float
    gone_at: float = None  # when it left the mempool
    validated_at: float = None  # when it was found in a block

    @property
    def fee_per_cost(self):
        return self.fee / self.cost if self.cost else 0


# EXPLORING: spend bundles (internal/spend-bundles.md)
class MempoolPuzzleScanner:
    """Keep the list of the mempool transactions and add their puzzles to the catalog.
    It scans every `delay` seconds, every `fast_delay` while a view asks for it (want_fast)."""

    # with more new transactions than this, load the whole mempool in one call
    MAX_SINGLE_CALLS = 50
    # a view calls want_fast every frame: fast scans stop this long after the view is closed
    FAST_HOLD = 2  # s
    # a transaction that left the mempool is checked on chain for this long, then dropped
    GONE_HOLD = 10  # s
    # validated transactions kept in memory after the views stop showing them: a block does not
    # say which bundles it contains, these are the ones the block view can recognize
    VALIDATED_KEEP = 100
    # how often the spend bundle DB is maintained (trim the deep confirmed bundles, resolve the
    # pending ones not in the mempool anymore, e.g. after a restart)
    SB_MAINTENANCE_DELAY = 60  # s
    SB_MAINTENANCE_ROWS = 300  # bundles per pass, so a long backlog does not stop the scans

    def __init__(self, catalog: PuzzleCatalog, delay: float, fast_delay: float, validated_delay: float):
        self.catalog = catalog
        self.delay = delay
        self.fast_delay = fast_delay
        self.validated_delay = validated_delay
        self.status = 'waiting'
        self.lock = threading.Lock()
        self.txs: dict[str, MempoolTx] = {}
        self.puzzle_hash_cache = {}
        self.thread = None
        self.fast_until = 0
        self.wake = threading.Event()  # ends the slow wait when a view asks for fast scans
        self.validated_txs = deque(maxlen=self.VALIDATED_KEEP)
        # the spend bundle DB (EXPLORING: spend bundles, internal/spend-bundles.md): opened in the scanner thread
        self.sb_conn = None
        self.sb_codec = None
        self.sb_maintained_at = 0
        self.sb_status = ''
        # EXPLORING: services (internal/services.md): one process records (the spend bundle DB);
        # in the others the scanner runs only while a view shows the mempool, and saves nothing
        self.owner_lock = UTILS.OwnerLock('mempool_record')
        self.recording = False

    def want_fast(self):
        """Called every frame by the views that show the mempool"""
        now = time.time()
        if now > self.fast_until:
            self.wake.set()
        self.fast_until = now + self.FAST_HOLD

    def start(self):
        self.thread = threading.Thread(target=self.run, daemon=True, name='puzzle mempool scanner')
        self.thread.start()

    def run(self):
        while True:
            self.recording = self.owner_lock.take()
            try:
                if self.recording or time.time() < self.fast_until:
                    self.scan()
                else:
                    self.status = f'recorded by {self.owner_lock.owner_status()}'
            except Exception as e:
                self.status = f'error: {e}'
                logging(debug_logger, "DEBUG", f"PUZZLE MEMPOOL SCAN error: {e}")
                UTILS.logging_traceback('PUZZLE MEMPOOL SCAN')
            if self.recording and time.time() - self.sb_maintained_at > self.SB_MAINTENANCE_DELAY:
                self.sb_maintained_at = time.time()
                try:
                    self.maintain_spend_bundle_db()
                except Exception as e:
                    logging(debug_logger, "DEBUG", f"SPEND BUNDLE DB maintenance error: {e}")
                    UTILS.logging_traceback('SPEND BUNDLE DB')
            delay = self.fast_delay if time.time() < self.fast_until else self.delay
            self.wake.wait(delay)
            self.wake.clear()

    def scan(self):
        tx_ids = {strip_0x(tx_id) for tx_id in RPC.call_rpc_node('get_all_mempool_tx_ids')}
        now = time.time()

        with self.lock:
            for tx_id, tx in list(self.txs.items()):
                if tx.validated_at is not None and now - tx.validated_at > self.validated_delay:
                    self.validated_txs.append(self.txs.pop(tx_id))
            gone_txs = [tx for tx_id, tx in self.txs.items() if tx_id not in tx_ids and tx.validated_at is None]
            new_tx_ids = tx_ids - set(self.txs)

        # a transaction that left the mempool is validated if its coins are spent on chain,
        # if not it was replaced or expired. Check it again for GONE_HOLD seconds, the block
        # could be not in the DB yet
        validated_tx_ids = self.validated_tx_ids(gone_txs)
        sb_updates = []  # for the spend bundle DB: (hash, status, height, last seen, replaced by)
        with self.lock:
            coin_owner = {}  # coin id -> a transaction still in the mempool that spends it
            for tx_id, tx in self.txs.items():
                if tx_id in tx_ids:
                    for coin_id in tx.removal_coin_ids:
                        coin_owner[coin_id] = tx_id
            for tx in gone_txs:
                if tx.tx_id in validated_tx_ids:
                    tx.validated_at = now
                    sb_updates.append((tx.tx_id, 'confirmed', validated_tx_ids[tx.tx_id], tx.gone_at or now, None))
                elif tx.gone_at is None:
                    tx.gone_at = now
                elif now - tx.gone_at > self.GONE_HOLD:
                    self.txs.pop(tx.tx_id, None)
                    # a bundle in the mempool spends one of its coins: a fee bump took its place
                    replaced_by = next((coin_owner[c] for c in tx.removal_coin_ids if c in coin_owner), None)
                    sb_updates.append((tx.tx_id, 'replaced' if replaced_by else 'expired', None, tx.gone_at,
                                       replaced_by))
        if sb_updates and self.recording and self.open_spend_bundle_db():
            WDB.mark_bundles(self.sb_conn, sb_updates)

        if len(new_tx_ids) > self.MAX_SINGLE_CALLS:
            items = RPC.call_rpc_node('get_all_mempool_items')
            items = {strip_0x(tx_id): item for tx_id, item in items.items() if strip_0x(tx_id) in new_tx_ids}
        else:
            items = {}
            for tx_id in new_tx_ids:
                items[tx_id] = RPC.call_rpc_node('get_mempool_item_by_tx_id', tx_id=f"0x{tx_id}")

        for tx_id, item in items.items():
            layered_puzzle_fingerprints = []
            for coin_spend in item['spend_bundle']['coin_spends']:
                layered_puzzle_fingerprints.append(scan_coin_spend(self.catalog, coin_spend, self.puzzle_hash_cache))
            removal_coin_ids = [UTILS.calc_coin_id(c['parent_coin_info'], c['puzzle_hash'], c['amount']).hex()
                                for c in item['removals']]
            tx = MempoolTx(tx_id, item['cost'], item['fee'], len(item['removals']),
                           len(item['additions']), layered_puzzle_fingerprints, removal_coin_ids, item['spend_bundle'],
                           time.time())
            with self.lock:
                self.txs[tx_id] = tx
            if self.recording:
                self.save_bundle(tx, item)
        if items and self.recording and self.sb_conn is not None:
            self.sb_conn.commit()

        self.status = (f'updated at {time.strftime("%H:%M:%S")}' if self.recording else
                       f'updated at {time.strftime("%H:%M:%S")}, recorded by {self.owner_lock.owner()}')

    # --- the spend bundle DB ---------------------------------------------------------------------

    def open_spend_bundle_db(self) -> bool:
        if self.sb_conn is None:
            try:
                import sqlite3
                self.sb_conn = sqlite3.connect(CONF.DB_SB, timeout=CONF.SQL_TIMEOUT)
                self.sb_codec = WDB.PuzzleModCodec(self.sb_conn)
                # the catalog its fingerprints come from: sb_refingerprint waits for a recorder with another
                try:
                    WDB.set_sb_meta(self.sb_conn, SB_RECORDER_STAMP, LOADED_FINGERPRINT_STAMP)
                    self.sb_conn.commit()
                except sqlite3.Error as e:  # a DB older than sb_meta: the recorder saves all the same
                    logging(debug_logger, "DEBUG", f"SPEND BUNDLE DB recorder stamp not written: {e}")
            except Exception as e:
                logging(debug_logger, "DEBUG", f"SPEND BUNDLE DB not opened: {e}")
                self.sb_conn = None
        return self.sb_conn is not None

    def save_bundle(self, tx: MempoolTx, item: dict):
        """Save a new mempool bundle (not committed: scan commits once for all)"""
        if not self.open_spend_bundle_db():
            return
        try:
            bundle = SpendBundle.from_json_dict(item['spend_bundle'])
            created = [Coin(bytes32.fromhex(strip_0x(c['parent_coin_info'])), bytes32.fromhex(strip_0x(c['puzzle_hash'])),
                            uint64(c['amount'])) for c in item['additions']]
            WDB.save_spend_bundle(self.sb_conn, self.sb_codec, bundle, first_seen=tx.added_at, fee=tx.fee,
                                  cost=tx.cost, fingerprints=tx.layered_puzzle_fingerprints, created_coins=created)
        except Exception as e:
            logging(debug_logger, "DEBUG", f"SPEND BUNDLE DB {tx.tx_id} not saved: {e}")
            UTILS.logging_traceback('SPEND BUNDLE DB')

    def maintain_spend_bundle_db(self):
        """Resolve the pending bundles that are not in the mempool anymore (e.g. after a restart),
        then trim the confirmed ones deeper than WDB.SB_TRIM_DEPTH, checked against their block"""
        if not self.open_spend_bundle_db():
            return
        conn = self.sb_conn
        with self.lock:
            in_memory = set(self.txs) | {tx.tx_id for tx in self.validated_txs}
        node_conn = node_connection()
        try:
            peak = chain_tip(node_conn)
            resolved = 0
            for bundle_id, bundle_hash in conn.execute(
                    "SELECT id, spend_bundle_hash FROM spend_bundles WHERE status = 'pending' AND first_seen < ? "
                    "LIMIT ?;", (time.time() - self.SB_MAINTENANCE_DELAY, self.SB_MAINTENANCE_ROWS)).fetchall():
                if bytes(bundle_hash).hex() in in_memory:
                    continue
                coin_ids = [r[0] for r in conn.execute("SELECT coin_id FROM coin_spends WHERE spend_bundle_id = ?;",
                                                       (bundle_id,))]
                heights = [r[0] for r in (node_conn.execute("SELECT spent_index FROM coin_record WHERE coin_name = ?;",
                                                            (bytes(c),)).fetchone() for c in coin_ids) if r and r[0] > 0]
                status, height = ('confirmed', max(heights)) if heights else ('expired', None)
                conn.execute("UPDATE spend_bundles SET status = ?, block_height = ?, last_seen = coalesce(last_seen, ?) "
                             "WHERE id = ?;", (status, height, time.time(), bundle_id))
                resolved += 1
            conn.commit()

            trimmed = conflicts = 0
            rows = conn.execute(
                "SELECT id, spend_bundle_hash, block_height, aggregated_signature FROM spend_bundles "
                "WHERE status = 'confirmed' AND trimmed = 0 AND keep = 0 AND block_height <= ? "
                "ORDER BY block_height LIMIT ?;", (peak - WDB.SB_TRIM_DEPTH, self.SB_MAINTENANCE_ROWS)).fetchall()
            by_height = {}
            for row in rows:
                by_height.setdefault(row[2], []).append(row)
            ref_cache = {}
            for height, bundles in by_height.items():
                block_spends_by_coin = spends_at_height(node_conn, height, ref_cache)
                for bundle_id, bundle_hash, _, signature in bundles:
                    saved = conn.execute("SELECT coin_id, solution FROM coin_spends WHERE spend_bundle_id = ? "
                                         "ORDER BY spend_index;", (bundle_id,)).fetchall()
                    chain = [block_spends_by_coin.get(bytes(coin_id)) for coin_id, _ in saved]
                    same = all(c is not None and bytes(c.solution) == bytes(sol) for c, (_, sol) in zip(chain, saved))
                    if same:
                        rebuilt = SpendBundle([CoinSpend(c.coin, c.puzzle_reveal, c.solution) for c in chain],
                                              G2Element.from_bytes(signature))
                        same = bytes(rebuilt.name()) == bytes(bundle_hash)
                    if same:
                        WDB.trim_spend_bundle(conn, bundle_id)
                        trimmed += 1
                    else:
                        # a coin spent with another solution, or the bundle does not rebuild: keep it whole
                        conn.execute("UPDATE spend_bundles SET status = 'conflict' WHERE id = ?;", (bundle_id,))
                        conflicts += 1
            conn.commit()
            stats = WDB.spend_bundle_db_stats(conn)
            self.sb_status = (f"bundles saved {stats['full'] + stats['trimmed']:,} ({stats['trimmed']:,} trimmed), "
                              f"last pass: {trimmed} trimmed, {conflicts} conflicts, {resolved} pending resolved")
            if trimmed or conflicts or resolved:
                logging(debug_logger, "DEBUG", f"SPEND BUNDLE DB {self.sb_status}")
        finally:
            node_conn.close()

    @staticmethod
    def validated_tx_ids(txs: list) -> dict:
        """Transactions with the first removed coin spent on chain: tx id -> spent height"""
        if not txs:
            return {}
        validated = {}
        db_conn = WDB.get_connection(CONF.DB_BLOCKCHAIN_RO)
        try:
            for tx in txs:
                if not tx.removal_coin_ids:
                    continue
                row = db_conn.execute("SELECT spent_index FROM coin_record WHERE coin_name = ?",
                                      (bytes.fromhex(tx.removal_coin_ids[0]),)).fetchone()
                if row is not None and row[0] > 0:
                    validated[tx.tx_id] = row[0]
        finally:
            db_conn.close()
        return validated

    def snapshot(self):
        """Transactions sorted by fee per cost, the first ones go in the next block"""
        with self.lock:
            txs = list(self.txs.values())
        return sorted(txs, key=lambda tx: tx.fee_per_cost, reverse=True)

    def get(self, tx_id: str):
        """The transaction, also if it just left the mempool; None if it is not known"""
        tx_id = strip_0x(tx_id)
        with self.lock:
            if tx_id in self.txs:
                return self.txs[tx_id]
            for tx in self.validated_txs:
                if tx.tx_id == tx_id:
                    return tx
        return None

    def known_txs(self):
        """All the transactions in memory: in the mempool, just left it, validated"""
        with self.lock:
            return list(self.txs.values()) + list(self.validated_txs)


# --- how this node makes a block from its mempool ---------------------------------------------
# The rules of the user's node, so the estimated blocks are the ones this farm would make: the
# constants of its code (asked to its own python, node_code_constants), the minimum fee of its
# config.yaml, the block cost of its RPC. Refreshed in the background (node_block_rules).

@dataclass
class BlockRules:
    minimum_fee_per_cost: int  # mojos per cost; 0: no minimum
    minimum_fee_expiration: int  # a timestamp: the minimum no longer applies (None: never)
    spend_penalty_cost: int  # the order: fee per virtual cost, the cost plus this per spend (0: fee per cost)
    max_skipped_items: int  # a block skips the transactions that do not fit, this many at most
    max_spends_per_block: int  # None: no limit
    block_max_cost: int
    source: str  # where they come from, for the help and the log


# chia-blockchain 2.7.6 (chia/full_node/mempool.py, create_block_generator2; chia/types/mempool_item.py),
# when the node can not be asked (a packaged node, another system)
BUILT_IN_BLOCK_RULES = BlockRules(4, 1_825_200_000, 500_000, 10, 6_000, CONF.BLOCK_MAX_COST,
                                  'built in (chia-blockchain 2.7.6)')
NODE_RULES_REFRESH = 600  # s between two refreshes of the node's rules
_node_rules = {'rules': None, 'at': 0, 'thread': None}

# run by the node's python: the constants its block building uses (a name missing: an older node
# without that rule)
_NODE_CONSTANTS_SCRIPT = """
import json
out = {}
try:
    import chia.full_node.mempool as m
    for k in ('MAX_SKIPPED_ITEMS', 'MAX_SPENDS_PER_BLOCK', 'DEFAULT_MINIMUM_BLOCK_FEE_PER_COST',
              'MINIMUM_BLOCK_FEE_EXPIRATION'):
        if hasattr(m, k):
            out[k] = int(getattr(m, k))
except Exception:
    pass
try:
    from chia.types.mempool_item import SPEND_PENALTY_COST
    out['SPEND_PENALTY_COST'] = int(SPEND_PENALTY_COST)
except Exception:
    pass
try:
    import importlib.metadata
    out['version'] = importlib.metadata.version('chia-blockchain')
except Exception:
    pass
print(json.dumps(out))
"""


def node_python():
    """(python, folder) of the running full node: the venv of the chia_rs it loaded, from /proc.
    None when there is none: no node, a packaged node (no python to ask), not Linux"""
    proc = Path('/proc')
    if not proc.is_dir():
        return None
    for d in proc.iterdir():
        if not d.name.isdigit():
            continue
        try:
            if (d / 'comm').read_text().strip() != 'chia_full_node':
                continue
            maps = (d / 'maps').read_text()
            cwd = os.readlink(d / 'cwd')
        except OSError:
            continue
        found = re.search(r'(/\S+/site-packages)/chia_rs/', maps)
        if found:
            python = Path(found.group(1)).parents[2] / 'bin' / 'python'  # venv/lib/pythonX.Y/site-packages
            if python.exists():
                return str(python), cwd
    return None


def node_code_constants() -> dict:
    """The constants of the running node's block building (_NODE_CONSTANTS_SCRIPT, run by its own
    python, read only), None when it can not be asked"""
    found = node_python()
    if found is None:
        return None
    try:
        out = subprocess.run([found[0], '-c', _NODE_CONSTANTS_SCRIPT], cwd=found[1], capture_output=True,
                             text=True, timeout=30)
        constants = json.loads(out.stdout.strip().splitlines()[-1])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as e:
        logging(debug_logger, "DEBUG", f"NODE RULES the node's python did not answer: {e}")
        return None
    return constants if 'MAX_SKIPPED_ITEMS' in constants else None


def block_rules_of(constants: dict, config_minimum, block_max_cost) -> BlockRules:
    """The rules from what the node said: its code constants (None: the built-in ones), the
    minimum_block_fee_per_cost of its config (None: not set) and the block cost of its RPC. A node
    without a minimum fee policy (no DEFAULT_MINIMUM_BLOCK_FEE_PER_COST) has no minimum, whatever
    the config says; without SPEND_PENALTY_COST it orders by fee per cost"""
    if constants is None:
        base = BUILT_IN_BLOCK_RULES
        default_minimum, expiration = base.minimum_fee_per_cost, base.minimum_fee_expiration
        penalty, skipped, spends = base.spend_penalty_cost, base.max_skipped_items, base.max_spends_per_block
        source = base.source
    else:
        default_minimum = constants.get('DEFAULT_MINIMUM_BLOCK_FEE_PER_COST')
        expiration = constants.get('MINIMUM_BLOCK_FEE_EXPIRATION')
        penalty = constants.get('SPEND_PENALTY_COST', 0)
        skipped = constants['MAX_SKIPPED_ITEMS']
        spends = constants.get('MAX_SPENDS_PER_BLOCK')
        source = f"the node (chia-blockchain {constants.get('version', '?')})"
    if default_minimum is None:
        minimum = 0
    else:
        minimum = default_minimum if config_minimum is None else int(config_minimum)
    return BlockRules(minimum, expiration, penalty, skipped, spends, int(block_max_cost or CONF.BLOCK_MAX_COST), source)


def refresh_node_block_rules():
    """Ask the node again (its code, its config, its RPC); in the background (node_block_rules)"""
    constants = node_code_constants()
    try:
        from chia.util.config import load_config
        config_minimum = load_config(CONF.DEFAULT_ROOT_PATH, 'config.yaml')['full_node'].get('minimum_block_fee_per_cost')
    except Exception:
        config_minimum = CONF.config['full_node'].get('minimum_block_fee_per_cost')
    try:
        block_max_cost = RPC.call_rpc_node('get_blockchain_state').get('block_max_cost')
    except Exception:
        block_max_cost = None
    rules = block_rules_of(constants, config_minimum, block_max_cost)
    if rules != _node_rules['rules']:
        logging(debug_logger, "DEBUG", f"NODE RULES {rules}")
    _node_rules['rules'] = rules


def node_block_rules() -> BlockRules:
    """The rules of this node, without waiting: the built-in ones until the node has answered; asked
    again every NODE_RULES_REFRESH seconds in a thread (a node updated, its config changed)"""
    thread = _node_rules['thread']
    if time.time() - _node_rules['at'] > NODE_RULES_REFRESH and not (thread and thread.is_alive()):
        _node_rules['at'] = time.time()
        _node_rules['thread'] = threading.Thread(target=refresh_node_block_rules, daemon=True, name='node block rules')
        _node_rules['thread'].start()
    return _node_rules['rules'] or BUILT_IN_BLOCK_RULES


def block_minimum_fee_per_cost(rules: BlockRules = None, now: float = None) -> int:
    """The minimum fee per cost of a transaction in a block of this node, 0 once the policy has
    expired"""
    rules = rules or node_block_rules()
    if rules.minimum_fee_expiration is not None and (now or time.time()) >= rules.minimum_fee_expiration:
        return 0
    return rules.minimum_fee_per_cost


def tx_priority(tx: MempoolTx, rules: BlockRules = None) -> float:
    """The node's order of the mempool: the fee per virtual cost (the cost and a penalty per spend)"""
    penalty = (rules or node_block_rules()).spend_penalty_cost
    return tx.fee / (tx.cost + len(tx.layered_puzzle_fingerprints) * penalty or 1)


def _pending(txs: list) -> list:
    return [tx for tx in txs if tx.validated_at is None and tx.gone_at is None]


def under_minimum_fee(txs: list, rules: BlockRules = None) -> list:
    """The transactions still in the mempool whose fee is under the node's minimum: in no block of
    this node"""
    minimum = block_minimum_fee_per_cost(rules)
    return [tx for tx in _pending(txs) if tx.fee < tx.cost * minimum]


def mempool_blocks(txs: list, rules: BlockRules = None) -> list:
    """The next blocks of this node, made from the transactions still in the mempool the way the
    node makes one (node_block_rules): the ones under the minimum fee left out (under_minimum_fee),
    the others by fee per virtual cost (tx_priority, the oldest first on a tie); a block skips a
    transaction that does not fit (cost, spends) and goes on, up to max_skipped_items; the next
    block starts from what is left. An estimate: the node also compresses the block and counts a
    duplicate spend once, so its blocks hold a little more. Always one block at least (empty)"""
    rules = rules or node_block_rules()
    minimum = block_minimum_fee_per_cost(rules)
    left = sorted((tx for tx in _pending(txs) if tx.fee >= tx.cost * minimum),
                  key=lambda tx: (-tx_priority(tx, rules), tx.added_at))
    blocks = []
    while left:
        block, skipped, rest = WDB.MempoolBlock(), 0, []
        for i, tx in enumerate(left):
            if skipped >= rules.max_skipped_items:
                rest.extend(left[i:])
                break
            spends = block.spends + len(tx.layered_puzzle_fingerprints)
            if (block.total_cost + tx.cost > rules.block_max_cost
                    or (rules.max_spends_per_block is not None and spends > rules.max_spends_per_block)):
                skipped += 1
                rest.append(tx)
                continue
            block.add_item(tx)
        if not block.transactions:  # nothing fits an empty block (a transaction is at most half a block)
            break
        blocks.append(block)
        left = rest
    return blocks or [WDB.MempoolBlock()]


BLOCK_SPENDS_MAX_COST = WDB.DEFAULT_CONSTANTS.MAX_BLOCK_COST_CLVM * 10  # the cap to run a block's spends again


def block_spends_by_puzzle(catalog: PuzzleCatalog, header_hash: str, height: int, block_cost: int):
    """The coins spent in a block by puzzle type, it does not change the catalog. Returns (types,
    coin_types, coin_solutions): types is a list of (name, coins, execution cost, condition
    cost, byte cost, coins by layered puzzle fingerprint) with the costs None if the spends can
    not be run, the last a dict fingerprint -> coin ids (None for a puzzle that has no
    fingerprint: a single unknown puzzle), coin_types is coin id
    -> name, coin_solutions is coin id -> solution in hex.
    Execution and condition costs are measured for each spend. The byte cost is an estimate:
    the block pays for its compressed generator, what is left of the block cost is split by
    the size of the spends."""
    spends = RPC.call_rpc_node('get_block_spends', header_hash=header_hash)

    costs = None
    try:
        bundle = SpendBundle([CoinSpend.from_json_dict(spend) for spend in spends], G2Element())
        # the bundle is uncompressed: its byte cost is higher than the block's, and a nearly full
        # block goes over the max (BLOCK_COST_EXCEEDS_MAX). The node checked the block already
        conditions = get_conditions_from_spendbundle(bundle, BLOCK_SPENDS_MAX_COST,
                                                      WDB.DEFAULT_CONSTANTS, height)
        costs = {bytes(spend.coin_id).hex(): (spend.execution_cost, spend.condition_cost)
                 for spend in conditions.spends}
    except Exception as e:
        logging(debug_logger, "DEBUG", f"BLOCK SPENDS costs of block {height} not available: {e}")

    def spend_size(spend):
        return len(spend['puzzle_reveal']) + len(spend['solution'])

    byte_cost_left = 0
    total_size = sum(spend_size(spend) for spend in spends)
    if costs is not None:
        byte_cost_left = max((block_cost or 0) - sum(a + b for a, b in costs.values()), 0)

    layered_puzzle_fingerprints = {}  # by puzzle hash, as the labels: the same puzzle is often spent many times in a block
    labels = {}
    kinds = {}
    coin_puzzles = {}
    coin_solutions = {}
    for spend in spends:
        coin = spend['coin']
        puzzle_hash = strip_0x(coin['puzzle_hash'])
        if puzzle_hash not in labels:
            puzzle = PyProgram.fromhex(strip_0x(spend['puzzle_reveal']))
            fingerprint = layered_puzzle_fingerprints[puzzle_hash] = classify_puzzle(puzzle)[0]
            labels[puzzle_hash] = spend_label(catalog, fingerprint, bytes(puzzle))
        name = labels[puzzle_hash]

        coin_id = UTILS.calc_coin_id(coin['parent_coin_info'], coin['puzzle_hash'], coin['amount']).hex()
        coin_puzzles[coin_id] = name
        coin_solutions[coin_id] = strip_0x(spend['solution'])

        kind = kinds.setdefault(name, [name, 0, 0, 0, 0, {}])
        kind[1] += 1
        kind[5].setdefault(layered_puzzle_fingerprints[puzzle_hash], []).append(coin_id)
        if costs is not None:
            execution, condition = costs.get(coin_id, (0, 0))
            kind[2] += execution
            kind[3] += condition
            kind[4] += byte_cost_left * spend_size(spend) // total_size

    if costs is None:
        return [(kind[0], kind[1], None, None, None, kind[5]) for kind in kinds.values()], coin_puzzles, coin_solutions
    return [tuple(kind) for kind in kinds.values()], coin_puzzles, coin_solutions


def block_spend_bundles(scanner: MempoolPuzzleScanner, coin_solutions: dict) -> list:
    """The bundles known to be in a block: a block keeps the spends but not their bundles, a
    bundle is in the block if the block spends all its coins with the same solutions. Known are
    the ones in memory (scanner) and the ones saved in the spend bundle DB. Returns a list of
    (bundle hash, coins, cost, fee, source, coin ids, pattern), cost and fee None when not known."""
    def in_block(solutions: dict):
        # a trimmed bundle can miss solutions (None): it was checked against its block when trimmed
        return solutions and all(coin_id in coin_solutions and (solution is None or coin_solutions[coin_id] == solution)
                                 for coin_id, solution in solutions.items())

    labels = {}
    bundles = {}
    for tx in scanner.known_txs():
        if not any(coin_id in coin_solutions for coin_id in tx.removal_coin_ids):
            continue
        solutions = {}
        for spend in tx.spend_bundle['coin_spends']:
            coin = spend['coin']
            coin_id = UTILS.calc_coin_id(coin['parent_coin_info'], coin['puzzle_hash'], coin['amount']).hex()
            solutions[coin_id] = strip_0x(spend['solution'])
        if in_block(solutions):
            name = (bundle_pattern(CATALOG, mark_fee_spend(tx.layered_puzzle_fingerprints, tx.fee),
                                   labels=labels, counts=True)
                    if tx.layered_puzzle_fingerprints else '')
            bundles[tx.tx_id] = (tx.tx_id, len(solutions), tx.cost, tx.fee, 'mempool', set(solutions), name)

    for bundle_hash, solutions, fee, cost, fingerprints in WDB.saved_bundles_spending_coins(
            CONF.DB_SB, list(coin_solutions)):
        if bundle_hash not in bundles and in_block(solutions):
            name = (bundle_pattern(CATALOG, mark_fee_spend(fingerprints, fee), labels=labels, counts=True)
                    if fingerprints else '')
            bundles[bundle_hash] = (bundle_hash, len(solutions), cost, fee, 'saved', set(solutions), name)
    return list(bundles.values())


# EXPLORING: spend bundles (internal/spend-bundles.md), point 2: the patterns of the bundles
PATTERN_SEPARATOR = ' & '  # not '+': a label holds ' + ' before its unknown layers
PATTERN_UNKNOWN = 'unknown'


PATTERN_MANY = 'xN'  # a puzzle spent more than once, in a pattern: the count varies (fee, change coins)
FEE_SPEND_MARK = '#fee'  # after the fingerprint of a fee spend (mark_fee_spend), in a pattern key
FEE_SPEND_NAME = ' / fee'  # after the name of a fee spend, in a pattern
PATTERN_NAME_FEE = ' + fee'  # after the name of a pattern, for the same pattern with a fee spend (pattern_name)


def mark_fee_spend(layered_puzzle_fingerprints: list, fee) -> list:
    """The fingerprints of a bundle with its fee spend marked (FEE_SPEND_MARK): the one standard
    transaction of a bundle that pays a fee and spends other puzzles too. The fee is what the bundle
    spends and does not create again, so it comes from the whole bundle, not from one coin: with one
    standard transaction beside other puzzles, that coin is nearly always the one paying it (97.8%
    of the bundles stored whole, 2026-12-23; most of the others send its change to a new address)"""
    plain = [i for i, fp in enumerate(layered_puzzle_fingerprints) if fp == WDB.SB_PLAIN_XCH_FINGERPRINT]
    if not fee or len(plain) != 1 or len(layered_puzzle_fingerprints) < 2:
        return list(layered_puzzle_fingerprints)
    out = list(layered_puzzle_fingerprints)
    out[plain[0]] += FEE_SPEND_MARK
    return out


def bundle_pattern(catalog: PuzzleCatalog, layered_puzzle_fingerprints: list, labels: dict = None,
                   counts: bool = False) -> str:
    """The pattern of a spend bundle: the names of the puzzles it spends (the catalog labels,
    'unknown' for a new one, without the (auto) trust tag), sorted, joined by ' & ', a name
    spent more than once followed by 'xN', e.g. 'CAT2 standard transaction & standard
    transaction xN': the count varies (fee and change coins), so bundles with one pattern spend
    the same puzzles; it groups them. A fee spend (mark_fee_spend) is named 'standard transaction /
    fee'. A pattern given a name (pattern_name: what the bundles do,
    'XKV8 miner') is shown by its name. counts: the real count in place of N, for one bundle
    ('standard transaction x12', 'pool reward claim x3': name_with_count), not to
    group. labels: a cache of the labels by fingerprint, for many bundles"""
    spent = {}
    for fingerprint in layered_puzzle_fingerprints:
        if labels is not None and fingerprint in labels:
            name = labels[fingerprint]
        else:
            base = fingerprint.removesuffix(FEE_SPEND_MARK) if fingerprint else fingerprint
            name = PUZ.without_auto_tag((catalog.label(base)[0] if base else None) or PATTERN_UNKNOWN)
            if fingerprint and fingerprint.endswith(FEE_SPEND_MARK):
                name += FEE_SPEND_NAME
            if labels is not None:
                labels[fingerprint] = name
        spent[name] = spent.get(name, 0) + 1
    name = pattern_name(layered_puzzle_fingerprints)
    if name:
        return name_with_count(name, layered_puzzle_fingerprints) if counts else name
    if not counts:
        return PATTERN_SEPARATOR.join(f"{name} {PATTERN_MANY}" if n > 1 else name for name, n in sorted(spent.items()))
    return PATTERN_SEPARATOR.join(name if n == 1 else f"{name} x{n}" for name, n in sorted(spent.items()))


def name_with_count(name: str, layered_puzzle_fingerprints: list) -> str:
    """A pattern name with the 'xN' (PATTERN_MANY) of its words as the real count of one bundle:
    'pool reward claim xN + fee' -> 'pool reward claim x3 + fee'. The count is that of the puzzles
    spent more than once (3 plot NFTs and 3 pool reward addresses: 3 claims); when they differ,
    no number is right and the name keeps its xN"""
    counts = {n for n in Counter(layered_puzzle_fingerprints).values() if n > 1}
    if len(counts) != 1:
        return name
    return ' '.join(f'x{min(counts)}' if word == PATTERN_MANY else word for word in name.split(' '))


def pattern_name(layered_puzzle_fingerprints: list) -> str:
    """The name given to the pattern of these fingerprints (pattern_names), '' when it has none. A
    name is given once, to the pattern without its fee spend: with one, the name is followed by
    PATTERN_NAME_FEE ('CAT transaction' -> 'CAT transaction + fee'). A name given to the pattern
    with its fee spend comes first, as it is (none today)"""
    names = pattern_names()
    name = names.get(pattern_key(layered_puzzle_fingerprints))
    if name:
        return name
    others = [fp for fp in layered_puzzle_fingerprints if not (fp and fp.endswith(FEE_SPEND_MARK))]
    if len(others) == len(layered_puzzle_fingerprints):
        return ''
    name = names.get(pattern_key(others))
    return name + PATTERN_NAME_FEE if name else ''


def pattern_names() -> dict:
    """pattern key (pattern_key) -> the name a person or an AI gave the pattern (the 'patterns' of
    catalog/overrides/spend_bundle_overrides.json, by their keys: a puzzle renamed keeps the name):
    the key of 'XKV8 mine' -> 'XKV8 miner'"""
    return {json.dumps(key): entry.get('name') or pattern_id
            for pattern_id, entry in CONF.SPEND_BUNDLE_OVERRIDES.get('patterns', {}).items() for key in entry.get('keys', [])}


def pattern_key(layered_puzzle_fingerprints: list, solution_actions=()) -> str:
    """What a pattern is made of, without the labels (they can be renamed): its fingerprints sorted,
    each once with 1 when it is spent more than once, as json; with the solution action ids of the
    bundle, {"spends": those, "solution_actions": the ids sorted}. Stored once per bundle
    (WDB.bundle_patterns). pattern_label gives the pattern"""
    counts = {}
    for fingerprint in layered_puzzle_fingerprints:
        counts[fingerprint or ''] = counts.get(fingerprint or '', 0) + 1
    spends = [[fingerprint, int(n > 1)] for fingerprint, n in sorted(counts.items())]
    if solution_actions:
        return json.dumps({'spends': spends, 'solution_actions': sorted(set(solution_actions))})
    return json.dumps(spends)


PATTERN_ACTIONS_SEPARATOR = ' · '  # between a pattern and the solution actions of its bundles


def pattern_label(catalog: PuzzleCatalog, key: str, labels: dict = None) -> str:
    """The pattern (bundle_pattern) of a pattern key, followed by the solution actions of its
    bundles: an action alone when the pattern holds its root ('Forge campaign + fee · post root'),
    else with its root ('… · Circuit oracle price update'). A fingerprint spent more than once
    counts as two"""
    data = json.loads(key)
    spends, solution_actions = (data['spends'], data['solution_actions']) if isinstance(data, dict) else (data, [])
    fingerprints = []
    for fingerprint, repeated in spends:
        fingerprints += [fingerprint or None] * (2 if repeated else 1)
    label = bundle_pattern(catalog, fingerprints, labels)
    if solution_actions:
        parts = solution_action_parts()
        label += PATTERN_ACTIONS_SEPARATOR + ', '.join(sorted(
            name if root and root in label else solution_action_full_name(root, name)
            for root, name in (parts.get(a, ('', a)) for a in solution_actions)))
    return label


PATTERN_LABELS_VERSION = '2'  # a change of how a pattern is named: the stored names are made again


def pattern_labels_stamp() -> str:
    """What the names of the patterns depend on: the catalog files (the puzzles, their names and
    puzzle overrides, the families, the pattern names) and PATTERN_LABELS_VERSION. A stored name with another stamp is
    made again. A few stat calls"""
    files = sorted(Path(CONF.KNOWN_PUZZLES_DIR).glob('*.json')) + [
        Path(CONF.PUZZLE_OVERRIDES_PATH), Path(CONF.LAYERED_PUZZLE_OVERRIDES_PATH), Path(CONF.TAXONOMY_OVERRIDES_PATH),
        Path(CONF.SPEND_BUNDLE_OVERRIDES_PATH), Path(CONF.SOLUTION_ACTION_OVERRIDES_PATH)]
    content = [PATTERN_LABELS_VERSION] + [(f.name, f.stat().st_size, f.stat().st_mtime_ns) for f in files if f.exists()]
    return hashlib.sha256(json.dumps(content).encode()).hexdigest()[:16]


def saved_bundle_groups(conn, catalog: PuzzleCatalog) -> dict:
    """The groups of the spend bundles view, from the statistics kept in the DB (WDB: one row per
    pattern and per solution action, whatever the number of bundles): 'patterns' and
    'solution_actions' (a dict each, the biggest first: the pattern or the solution action name, bundles,
    share, never_confirmed, median_fee, first_seen, last_seen; a solution action also its id),
    'pattern_of' (pattern id -> pattern), 'pattern_bundles' (pattern id -> bundles), the totals
    'bundles' and 'watched'. The names missing or made with another catalog are made and stored
    first (the first name of a puzzle runs its classification: about 1 s for 100 puzzles)"""
    rows = WDB.pattern_stats_rows(conn)
    stamp = pattern_labels_stamp()
    missing = [r[0] for r in rows if r[6] is None or r[7] != stamp]
    labels_of = {r[0]: r[6] for r in rows}
    if missing:
        keys, cache = WDB.bundle_pattern_keys(conn), {}
        made = [(pattern_id, pattern_label(catalog, keys[pattern_id], cache), stamp)
                for pattern_id in missing if pattern_id in keys]
        WDB.set_pattern_labels(conn, made)
        labels_of.update((pattern_id, label) for pattern_id, label, _ in made)
    total, watched = WDB.count_spend_bundles(conn)
    groups = {}  # the patterns with one label are one group
    for pattern_id, n, never_confirmed, first, last, with_fee, _, _ in rows:
        label = labels_of.get(pattern_id) or PATTERN_UNKNOWN
        g = groups.setdefault(label, {'bundles': 0, 'never_confirmed': 0, 'first_seen': first, 'last_seen': last,
                                      'ids': [], 'with_fee': 0})
        g['bundles'] += n
        g['never_confirmed'] += never_confirmed
        g['first_seen'], g['last_seen'] = min(g['first_seen'], first), max(g['last_seen'], last)
        g['ids'].append(pattern_id)
        g['with_fee'] += with_fee
    medians = WDB.pattern_group_medians(conn, {label: (g['ids'], g['with_fee']) for label, g in groups.items()})
    patterns = [{'pattern': label, 'bundles': g['bundles'], 'share': g['bundles'] / (total or 1),
                 'never_confirmed': g['never_confirmed'], 'median_fee': medians[label],
                 'first_seen': g['first_seen'], 'last_seen': g['last_seen']} for label, g in groups.items()]
    patterns.sort(key=lambda p: (-p['bundles'], p['pattern']))
    names = solution_action_names()
    solution_actions = [dict(stats, solution_action=names.get(action_id, action_id), solution_action_id=action_id,
                             share=stats['bundles'] / (total or 1))
                        for action_id, stats in WDB.solution_action_stats(conn).items()]
    solution_actions.sort(key=lambda p: (-p['bundles'], p['solution_action']))
    return {'patterns': patterns, 'solution_actions': solution_actions,
            'pattern_of': {pattern_id: labels_of.get(pattern_id) or PATTERN_UNKNOWN for pattern_id, *_ in rows},
            'pattern_bundles': {r[0]: r[1] for r in rows}, 'bundles': total, 'watched': watched}


# The groups of the spend bundles screens, one copy in memory for the three of them: a screen
# draws the last one at once, and asks a new one when it is SAVED_GROUPS_RELOAD old (or
# saved_groups_changed was called); a few seconds after the start it is read once
# (warm_saved_groups), so even the first open finds it. A read publishes the stored statistics
# first (a few ms), then classifies the new bundles and publishes again
SAVED_GROUPS_RELOAD = 60  # s
SAVED_GROUPS_WARM_DELAY = 5  # s after the start: the start's own work first (the scanners, the node state)
SAVED_GROUPS = {'groups': None, 'generation': 0, 'loaded_at': 0.0, 'loading': False, 'error': None, 'progress': None}
_saved_groups_lock = threading.Lock()


def saved_groups_due() -> bool:
    """Whether a read of the groups is to start now: then it is marked as running (the caller
    starts load_saved_groups in a thread)"""
    with _saved_groups_lock:
        if SAVED_GROUPS['loading'] or time.time() - SAVED_GROUPS['loaded_at'] < SAVED_GROUPS_RELOAD:
            return False
        SAVED_GROUPS['loading'] = True
        return True


def saved_groups_changed():
    """A change the groups show (a bundle in or out of watch later): read them again"""
    SAVED_GROUPS['loaded_at'] = 0.0


def load_saved_groups(create: bool = True):
    """Read the groups into SAVED_GROUPS (after saved_groups_due): the stored statistics first,
    then the new bundles classified, published again when there were any. create: make the DB
    when it is missing (a screen); the start does not"""
    def publish(groups):
        SAVED_GROUPS['generation'] += 1
        SAVED_GROUPS['groups'] = dict(groups, generation=SAVED_GROUPS['generation'])

    def progress(done, total):
        SAVED_GROUPS['progress'] = f"classifying the spend bundles: {done:,} of {total:,}..."

    try:
        if not create and not os.path.exists(CONF.DB_SB):
            return
        conn = sqlite3.connect(CONF.DB_SB, timeout=30)
        try:
            WDB.create_spend_bundle_db(conn)  # the tables of the classification, in a DB made before them
            publish(saved_bundle_groups(conn, CATALOG))
            if classify_saved_bundles(conn, progress=progress):
                publish(saved_bundle_groups(conn, CATALOG))
        finally:
            conn.close()
        SAVED_GROUPS['error'] = None
    except Exception as e:
        UTILS.logging_traceback("SCAN saved groups")
        SAVED_GROUPS['error'] = f"reading the spend bundles: error: {e}"
    finally:
        SAVED_GROUPS['progress'] = None
        with _saved_groups_lock:
            SAVED_GROUPS['loaded_at'] = time.time()
            SAVED_GROUPS['loading'] = False


def warm_saved_groups(delay: float = SAVED_GROUPS_WARM_DELAY):
    """Read the groups once a few seconds after the start, in the background"""
    time.sleep(delay)
    if saved_groups_due():
        load_saved_groups(create=False)


# EXPLORING: spend bundles, the solution actions (internal/recognized-bundles.md): what a spend does, from
# the hashes of its layers and of the programs its solution reveals, by the rules of
# catalog/overrides/spend_path_overrides.json (its format: resources/puzzles/README.md). The solution actions of a
# bundle are those of its spends, so a bundle that mixes two apps gets both.
# bytes: a smaller program (nil, identity, p2_conditions) is common code, a node of almost every
# solution, and would match by chance. Checked on the override file by tests/test_solution_actions.py,
# not here: the rules are what the override file says
SOLUTION_PUZZLE_MIN = 32
_solution_action_rules = (None, [])  # (catalog generation, rules)


def solution_action_rules() -> list:
    """The rules of CONF.SOLUTION_ACTION_OVERRIDES: (solution action id, layer groups, solution groups),
    a group a set of hashes (layers hex, solution puzzles bytes). Built again when the catalog files
    are reloaded (PUZ.catalog_generation)"""
    global _solution_action_rules
    generation = PUZ.catalog_generation()
    if _solution_action_rules[0] != generation:
        rules = []
        for action_id, entry in sorted(CONF.SOLUTION_ACTION_OVERRIDES.get('solution_actions', {}).items()):
            rules.append((action_id, [set(g) for g in entry.get('layers', [])],
                          [{bytes.fromhex(h) for h in g} for g in entry.get('solution_puzzles', [])]))
        _solution_action_rules = (generation, rules)
    return _solution_action_rules[1]


def solution_action_names() -> dict:
    """solution action id -> its name (the label of the screens)"""
    return {action_id: solution_action_full_name(root, name) for action_id, (root, name) in solution_action_parts().items()}


def solution_action_full_name(root: str, name: str) -> str:
    """A solution action named alone (the solution action filter): its root and its name, 'Circuit
    announcer price update'"""
    return f"{root} {name}" if root else name


def solution_action_parts() -> dict:
    """solution action id -> (root, name): the puzzle or the app whose spend path it is ('Circuit
    announcer', may be '') and what the path does ('price update')"""
    return {action_id: (entry.get('root') or '', entry.get('name') or action_id)
            for action_id, entry in CONF.SOLUTION_ACTION_OVERRIDES.get('solution_actions', {}).items()}


BUNDLE_CLASSIFY_VERSION = '4'  # a change of how a bundle is classified (2: the fee spend; 3: the solution
# actions in the pattern key; 4: the solution actions of each spend, with their times): all classified again


def solution_action_rules_stamp() -> str:
    """Changes when the rules (the override file) or BUNDLE_CLASSIFY_VERSION change: the bundles are
    then classified again (classify_saved_bundles)"""
    rules = json.dumps(CONF.SOLUTION_ACTION_OVERRIDES.get('solution_actions', {}), sort_keys=True) + BUNDLE_CLASSIFY_VERSION
    return hashlib.sha256(rules.encode()).hexdigest()


def program_node_hashes(serialized: bytes) -> set:
    """The tree hash of every node of a serialized program, each node hashed once. A program with
    back references is serialized again without them first"""
    try:
        return _node_hashes(serialized)
    except (ValueError, IndexError):
        return _node_hashes(bytes(PyProgram.from_bytes(serialized)))


def _node_hashes(buf: bytes) -> set:
    out, i, todo, values = set(), 0, [0], []
    while todo:
        if todo.pop() == 1:  # a pair: its two values are the last two
            right, left = values.pop(), values.pop()
            node = hashlib.sha256(b'\x02' + left + right).digest()
        else:
            b = buf[i]
            if b == 0xff:
                i += 1
                todo += [1, 0, 0]
                continue
            if b == 0xfe:
                raise ValueError('back reference')
            if b < 0x80:
                atom, i = buf[i:i + 1], i + 1
            else:
                n, mask = 0, 0x80
                while b & mask:  # the length of the size: the 1 bits on the left
                    n += 1
                    mask >>= 1
                size = b & (0xff >> (n + 1))
                for k in range(1, n):
                    size = (size << 8) | buf[i + k]
                i += n
                atom, i = buf[i:i + size], i + size
            node = hashlib.sha256(b'\x01' + atom).digest()
        values.append(node)
        out.add(node)
    return out


def spend_solution_actions(fingerprint, solution, rules: list = None) -> list:
    """The ids of the solution actions of one spend: its layered puzzle fingerprint and its serialized
    solution (None: the rules that need one do not match)"""
    rules = solution_action_rules() if rules is None else rules
    layers = set(fingerprint.split('|')) if fingerprint else set()
    out, nodes = [], None
    for action_id, layer_groups, solution_groups in rules:
        if not all(layers & group for group in layer_groups):
            continue
        if solution_groups:
            if solution is None:
                continue
            nodes = program_node_hashes(bytes(solution)) if nodes is None else nodes
            if not all(nodes & group for group in solution_groups):
                continue
        out.append(action_id)
    return out


_action_layers = (None, frozenset())  # (catalog generation, hashes)


def action_layers() -> frozenset:
    """The hashes of the versions of the action layer (action.clsp, action.rue of the slot machine and
    its copies): the only layer whose spend runs a list of actions, the same one more than once too"""
    global _action_layers
    generation = PUZ.catalog_generation()
    if _action_layers[0] != generation:
        _action_layers = (generation, frozenset(h for h, e in CONF.KNOWN_PUZZLES.items() if e.get('short_name') == 'action'))
    return _action_layers[1]


def _path_steps(selector: int) -> str:
    """A CLVM path (2, 5, 11...) as the steps of Program.at: from the lowest bit, 0 first, 1 rest"""
    return ''.join('r' if bit == '1' else 'f' for bit in reversed(bin(selector)[3:]))


def action_layer_runs(solution, rules: list) -> dict:
    """solution action id -> how many times the action layer under a singleton runs it. Its solution is
    (lineage_proof amount (puzzles selectors_and_proofs solutions . finalizer_solution)): each program is
    revealed once, and there is a selector, its path in puzzles, for every run. A list of one, nearly
    all of them, needs no hash: {} (each action runs once)"""
    inner = PyProgram.from_bytes(bytes(solution)).at('rrf')
    selectors = [int.from_bytes(s.first().as_atom(), 'big') for s in inner.at('rf').as_iter()]
    if len(selectors) == 1:
        return {}
    puzzles, runs, actions_at = inner.first(), {}, {}
    for selector in selectors:
        if selector not in actions_at:
            nodes = program_node_hashes(bytes(puzzles.at(_path_steps(selector))))
            actions_at[selector] = [action_id for action_id, _, solution_groups in rules
                                    if solution_groups and all(nodes & group for group in solution_groups)]
        for action_id in actions_at[selector]:
            runs[action_id] = runs.get(action_id, 0) + 1
    return runs


def spend_action_times(fingerprint, solution, rules: list = None) -> dict:
    """solution action id -> how many times one spend runs it: 1, except under an action layer, where
    its solution says it. When that solution does not read as expected: 1 for each"""
    rules = solution_action_rules() if rules is None else rules
    times = dict.fromkeys(spend_solution_actions(fingerprint, solution, rules), 1)
    if times and solution is not None and action_layers().intersection(fingerprint.split('|')):
        try:
            runs = action_layer_runs(solution, [r for r in rules if r[0] in times])
        except Exception as e:  # any program can be in a solution
            logging(debug_logger, "DEBUG", f"SCAN no list of actions in an action layer solution: {e}")
            return times
        times.update(runs)
    return times


def solution_actions_text(times: dict) -> str:
    """The solution actions of a spend beside its puzzle: their names without the root, x3 when it
    runs one 3 times ('add liquidity, swap x3'); '' for none"""
    parts = solution_action_parts()
    named = sorted((parts[a][1] if a in parts else a, n) for a, n in times.items())
    return ', '.join(name if n == 1 else f"{name} x{n}" for name, n in named)


def classify_saved_bundles(conn, chunk: int = 5_000, progress=None) -> int:
    """Store what each saved bundle is (WDB: its pattern key, its spends, its solution actions) for the
    bundles not classified yet: the new ones, the ones that got their solutions back, all of them
    when the rules changed (solution_action_rules_stamp). The solutions are read only for the spends a
    rule needs them for (its layers match). Committed chunk by chunk; progress(done, total).
    Returns how many bundles"""
    if WDB.sb_meta(conn, 'solution_action_rules') != solution_action_rules_stamp():
        WDB.reset_bundle_classification(conn)
        WDB.set_sb_meta(conn, 'solution_action_rules', solution_action_rules_stamp())
        conn.commit()
    rules = solution_action_rules()
    total, done = WDB.count_unclassified_bundles(conn), 0
    pattern_ids, candidates = {}, {}  # pattern key -> id; fingerprint -> the rules whose layers match
    while True:
        bundle_ids = WDB.unclassified_bundles(conn, chunk)
        if not bundle_ids:
            if done:  # the patterns no bundle has any more (e.g. after sb_refingerprint)
                WDB.delete_unused_bundle_patterns(conn)
                conn.commit()
            return done
        spends = WDB.bundle_spends(conn, bundle_ids)
        fees = WDB.bundle_fees(conn, bundle_ids)
        for fingerprint in {fp for rows in spends.values() for _, fp in rows} - set(candidates):
            layers = set(fingerprint.split('|')) if fingerprint else set()
            candidates[fingerprint] = [r for r in rules if all(layers & g for g in r[1])]
        solutions = WDB.spend_solutions(conn, [spend_id for rows in spends.values() for spend_id, fp in rows
                                               if any(r[2] for r in candidates[fp])])
        rows, spend_actions = [], {}
        for bundle_id in bundle_ids:
            these = spends.get(bundle_id, [])
            solution_actions = {}  # of the bundle: the sum of its spends
            for spend_id, fingerprint in these:
                if candidates[fingerprint]:
                    times = spend_action_times(fingerprint, solutions.get(spend_id), candidates[fingerprint])
                    if times:
                        spend_actions[spend_id] = times
                    for action_id, n in times.items():
                        solution_actions[action_id] = solution_actions.get(action_id, 0) + n
            pattern_id = WDB.bundle_pattern_id(conn, pattern_key(mark_fee_spend([fp for _, fp in these], fees.get(bundle_id)),
                                                                     solution_actions), pattern_ids)
            rows.append((bundle_id, pattern_id, len(these), solution_actions))
        WDB.save_bundle_classification(conn, rows, spend_actions)
        conn.commit()
        done += len(bundle_ids)
        if progress is not None:
            progress(done, total)


def backfill_trimmed_solutions(db_path: str = None, log=print, log_every: int = 200) -> dict:
    """The bundles trimmed without their solutions (WDB.SB_TRIMMED_ALL) get back the ones
    WDB.sb_keeps_solution keeps, read from their block in the node DB, one block at a time: it can
    be stopped and run again. Each block is committed on its own, the block read before the
    writes, so the write lock is held a moment and the service's mempool recorder does not wait.
    A bundle whose coins are not all in its block (a reorg) stays as it was and is counted as
    missing. Returns the counts"""
    conn = sqlite3.connect(db_path or CONF.DB_SB, timeout=CONF.SQL_TIMEOUT)
    node_conn = node_connection()
    counts = {'blocks': 0, 'bundles': 0, 'missing': 0}
    try:
        heights = [h for (h,) in conn.execute(
            "SELECT DISTINCT block_height FROM spend_bundles WHERE trimmed = ? AND block_height IS NOT NULL "
            "ORDER BY block_height;", (WDB.SB_TRIMMED_ALL,))]
        log(f"sb_solutions: {len(heights):,} blocks with bundles trimmed without their solutions")
        started, ref_cache = time.time(), {}
        for i, height in enumerate(heights):
            by_coin = spends_at_height(node_conn, height, ref_cache)
            filled = []
            for (bundle_id,) in conn.execute("SELECT id FROM spend_bundles WHERE trimmed = ? AND block_height = ?;",
                                             (WDB.SB_TRIMMED_ALL, height)).fetchall():
                chain = [by_coin.get(bytes(coin_id)) for (coin_id,) in conn.execute(
                    "SELECT coin_id FROM coin_spends WHERE spend_bundle_id = ? ORDER BY spend_index;", (bundle_id,))]
                if not chain or any(c is None for c in chain):
                    counts['missing'] += 1
                    continue
                filled.append((bundle_id, [bytes(c.solution) for c in chain]))
            for bundle_id, solutions in filled:  # the writes of one block, then its commit
                WDB.fill_trimmed_solutions(conn, bundle_id, solutions)
            conn.commit()
            counts['bundles'] += len(filled)
            counts['blocks'] += 1
            if counts['blocks'] % log_every == 0:
                log(f"sb_solutions: {counts['blocks']:,} of {len(heights):,} blocks, {counts['bundles']:,} bundles, "
                    f"{counts['missing']:,} missing, {time.time() - started:.0f}s")
        log(f"sb_solutions: done, {counts['blocks']:,} blocks, {counts['bundles']:,} bundles, "
            f"{counts['missing']:,} missing, {time.time() - started:.0f}s")
    finally:
        conn.close()
        node_conn.close()
    return counts


# EXPLORING: spend bundles (internal/spend-bundles.md): the fingerprints of the saved spends follow the
# catalog. coin_spends keeps the layered puzzle fingerprint of each spend, as the recorder had it;
# refingerprint changes only the puzzles DB, so after a new catalog or unroll the saved spends are
# fingerprinted again here. A puzzle hash is one puzzle, so one fingerprint: a full spend gives its
# puzzle, a trimmed one is read back from its block (one spend per puzzle hash, the others follow).
SB_REFINGERPRINT_JOB = 'sb_refingerprint'  # its OwnerLock
SB_FINGERPRINT_STAMP = 'fingerprint_stamp'  # sb_meta: the fingerprint_stamp the saved spends have
SB_RECORDER_STAMP = 'recorder_stamp'  # sb_meta: the fingerprint_stamp of the process that records


def sb_refingerprint_reason(conn, stamp: str = None) -> str:
    """Why the saved spends are to fingerprint again, or None"""
    done = WDB.sb_meta(conn, SB_FINGERPRINT_STAMP)
    if done == (stamp or LOADED_FINGERPRINT_STAMP):
        return None
    return 'never made' if done is None else 'the catalog or the unroll changed'


def sb_refingerprint_blocker(conn, stamp: str = None) -> str:
    """Why it must wait, or None: another process records with another catalog (it would save the
    old fingerprints again). A recorder of an older roto writes no stamp: it waits too"""
    lock = UTILS.OwnerLock('mempool_record')
    if not lock.held() or lock.owner_pid() == os.getpid():
        return None
    if WDB.sb_meta(conn, SB_RECORDER_STAMP) != (stamp or LOADED_FINGERPRINT_STAMP):
        return f"the mempool recorder ({lock.owner_status()}) has another catalog: restart it"
    return None


def sb_refingerprint(db_path: str = None, log=print, log_every: int = 200, commit_rows: int = 5_000) -> dict:
    """Fingerprint every saved spend again with the catalog and unroll of this process
    (LOADED_FINGERPRINT_STAMP), then classify again the bundles that changed. The puzzle hashes
    worked out are kept in sb_refingerprint_hashes until the end, so a run that stops goes on from
    there; the block reads commit block by block, the writes in parts: the recorder never waits
    long. A puzzle hash whose spend is not in its block (a reorg) keeps its fingerprint
    ('missing'). Returns the counts"""
    stamp = LOADED_FINGERPRINT_STAMP
    conn = sqlite3.connect(db_path or CONF.DB_SB, timeout=CONF.SQL_TIMEOUT)
    counts = {'spends': 0, 'puzzle_hashes': 0, 'blocks': 0, 'missing': 0, 'changed': 0, 'bundles': 0}
    try:
        WDB.create_spend_bundle_db(conn)
        conn.execute("CREATE TABLE IF NOT EXISTS sb_refingerprint_hashes "
                     "(puzzle_hash BLOB PRIMARY KEY, fingerprint TEXT) WITHOUT ROWID;")
        if WDB.sb_meta(conn, 'refingerprint_run') != stamp:  # a run for another catalog: from the start
            conn.execute("DELETE FROM sb_refingerprint_hashes;")
            WDB.set_sb_meta(conn, 'refingerprint_run', stamp)
        conn.commit()
        known = {bytes(h): fp for h, fp in conn.execute("SELECT puzzle_hash, fingerprint FROM sb_refingerprint_hashes;")}
        spends = conn.execute(
            "SELECT s.id, s.spend_bundle_id, s.puzzle_hash, s.fingerprint, "
            "s.puzzle_tree IS NOT NULL OR s.puzzle_full IS NOT NULL, b.block_height "
            "FROM coin_spends s JOIN spend_bundles b ON b.id = s.spend_bundle_id;").fetchall()
        counts['spends'] = len(spends)
        hashes = {bytes(r[2]) for r in spends}
        counts['puzzle_hashes'] = len(hashes)
        log(f"sb_refingerprint: {len(spends):,} spends, {len(hashes):,} puzzle hashes, {len(known):,} done before")

        def remember(found: dict):
            known.update(found)
            conn.executemany("INSERT OR REPLACE INTO sb_refingerprint_hashes VALUES (?, ?);", found.items())
            conn.commit()

        # the full spends: the puzzle is in the row
        codec, found = WDB.PuzzleModCodec(conn), {}
        for spend_id, puzzle_hash in [(r[0], bytes(r[2])) for r in spends if r[4]]:
            if puzzle_hash in known or puzzle_hash in found:
                continue
            tree, full = conn.execute("SELECT puzzle_tree, puzzle_full FROM coin_spends WHERE id = ?;", (spend_id,)).fetchone()
            puzzle = PyProgram.from_bytes(full) if full is not None else codec.decode(tree)
            found[puzzle_hash] = classify_puzzle(PyProgram.from_bytes(bytes(puzzle)))[0]
        remember(found)
        log(f"sb_refingerprint: {len(found):,} puzzle hashes from the full spends")

        # the others: one spend each, read from its block (the lowest height that has one)
        first = {}  # puzzle hash -> the lowest height of a spend of it
        for r in spends:
            puzzle_hash = bytes(r[2])
            if puzzle_hash not in known and r[5] is not None and (puzzle_hash not in first or r[5] < first[puzzle_hash]):
                first[puzzle_hash] = r[5]
        by_height = {}
        for puzzle_hash, height in first.items():
            by_height.setdefault(height, []).append(puzzle_hash)
        log(f"sb_refingerprint: {len(first):,} puzzle hashes to read from {len(by_height):,} blocks")
        node_conn, ref_cache, started = node_connection(), {}, time.time()
        try:
            for height in sorted(by_height):
                found = {}
                for spend in spends_at_height(node_conn, height, ref_cache).values():
                    puzzle_hash = bytes(spend.coin.puzzle_hash)
                    if puzzle_hash in first and puzzle_hash not in known and puzzle_hash not in found:
                        found[puzzle_hash] = classify_puzzle(PyProgram.from_bytes(bytes(spend.puzzle_reveal)))[0]
                counts['missing'] += sum(1 for h in by_height[height] if h not in found and h not in known)
                remember(found)
                counts['blocks'] += 1
                if counts['blocks'] % log_every == 0:
                    log(f"sb_refingerprint: {counts['blocks']:,} of {len(by_height):,} blocks, "
                        f"{len(known):,} puzzle hashes, {time.time() - started:.0f}s")
        finally:
            node_conn.close()

        # the writes: only the spends whose fingerprint changes, in parts
        changes = [(known[bytes(r[2])], r[0], r[1]) for r in spends
                   if bytes(r[2]) in known and known[bytes(r[2])] != r[3]]
        bundles = sorted({c[2] for c in changes})
        for i in range(0, len(changes), commit_rows):
            conn.executemany("UPDATE coin_spends SET fingerprint = ? WHERE id = ?;", [c[:2] for c in changes[i:i + commit_rows]])
            conn.commit()
        for i in range(0, len(bundles), commit_rows):
            part = bundles[i:i + commit_rows]
            conn.execute(f"UPDATE spend_bundles SET classified = 0 WHERE id IN ({','.join('?' * len(part))});", part)
            conn.commit()
        counts['changed'], counts['bundles'] = len(changes), len(bundles)
        WDB.set_sb_meta(conn, SB_FINGERPRINT_STAMP, stamp)
        conn.execute("DELETE FROM sb_refingerprint_hashes;")
        conn.commit()
        log(f"sb_refingerprint: done, {counts['changed']:,} spends with a new fingerprint in {counts['bundles']:,} "
            f"bundles (classified again when the view opens), {counts['missing']:,} puzzle hashes not found")
    finally:
        conn.close()
    return counts


# --- behaviour hints: what the spends of each fingerprint output once run ------------------------
# db/puzzles/chain_scan/behaviour.json (made by resources/puzzles/chain_scan/behaviour.py). Only shown, never saved as a
# value. Loaded and reloaded by CatalogFileWatcher (a thread): the dict is replaced whole, the
# screens read it without a lock; BEHAVIOUR_GENERATION changes with it (for the screens' caches).
BEHAVIOUR_HINTS = {}
BEHAVIOUR_FITS = {}  # custody class -> the custodies it fits
BEHAVIOUR_CLASSES = ['signed', 'by message', 'sends messages', 'by announcement', 'open', 'mixed']
BEHAVIOUR_NOT_RUN = 'not run'
BEHAVIOUR_GENERATION = 0
_behaviour_stamp = None


def reload_behaviour_hints() -> bool:
    """Load behaviour.json when it changed on disk (or went away). True when the hints changed"""
    global BEHAVIOUR_HINTS, BEHAVIOUR_FITS, BEHAVIOUR_GENERATION, _behaviour_stamp
    try:
        st = os.stat(CONF.BEHAVIOUR_HINTS_PATH)
        stamp = (st.st_mtime_ns, st.st_size)
    except FileNotFoundError:
        stamp = None
    if stamp == _behaviour_stamp:
        return False
    data, fits = {}, {}
    if stamp is not None:
        try:
            with open(CONF.BEHAVIOUR_HINTS_PATH) as f:
                saved = json.load(f)
            data, fits = saved['fingerprints'], saved.get('fits', {})
        except (ValueError, KeyError) as e:
            # being written: try again on the next check
            logging(debug_logger, "DEBUG", f"BEHAVIOUR {CONF.BEHAVIOUR_HINTS_PATH} not read: {e}")
            return False
    _behaviour_stamp = stamp
    BEHAVIOUR_HINTS, BEHAVIOUR_FITS = data, fits
    BEHAVIOUR_GENERATION += 1
    return True


BEHAVIOUR_NOTHING = 'nothing'  # the template mode of the spends that output nothing (behaviour.py)


def template_mode_text(t: dict) -> str:
    """One mode of a behaviour template as text (behaviour.py, step 6):
    'signed 90%: AGG_SIG_ME + CREATE_COIN x1-3 [RESERVE_FEE 35%]': the core kinds always output,
    the optional ones in [] with the share of the mode's spends that output them"""
    if t['mode'] == BEHAVIOUR_NOTHING:
        return f"{t['mode']} {t['share']:.0%}: outputs no condition"
    rng = lambda lo, hi: '' if hi == 1 else f' x{lo}' if lo == hi else f' x{lo}-{hi}'
    core = ' + '.join(k + rng(lo, hi) for k, lo, hi in t['core']) or '(no core)'
    optional = ' '.join(f'[{k}{rng(lo, hi)} {sh:.0%}]' for k, sh, lo, hi in t['optional'])
    return f"{t['mode']} {t['share']:.0%}: {core}" + (f' {optional}' if optional else '')


def behaviour_class(layered_puzzle_fingerprint: str) -> str:
    """The custody class of a fingerprint's spends, or 'not run'"""
    h = BEHAVIOUR_HINTS.get(layered_puzzle_fingerprint)
    return h['custody_hint'] if h else BEHAVIOUR_NOT_RUN


def behaviour_custody_hint(layered_puzzle_fingerprint: str, custody: str) -> list:
    """The custodies the class fits, when the layers give none (or unknown, hidden)"""
    if custody not in (None, 'UNKNOWN', 'HIDDEN'):
        return []
    return BEHAVIOUR_FITS.get(behaviour_class(layered_puzzle_fingerprint), [])


class CatalogFileWatcher:
    """Reload layered_puzzle_overrides.json, taxonomy_overrides.json, spend_bundle_overrides.json,
    spend_path_overrides.json and tail_overrides.json when they are edited by hand"""

    def __init__(self, catalog: PuzzleCatalog, delay: float):
        self.catalog = catalog
        self.delay = delay
        self.status = 'waiting'
        self.thread = None

    def start(self):
        self.thread = threading.Thread(target=self.run, daemon=True, name='puzzle catalog watcher')
        self.thread.start()

    def run(self):
        while True:
            try:
                if reload_behaviour_hints():
                    logging(debug_logger, "DEBUG", f"BEHAVIOUR hints loaded: {len(BEHAVIOUR_HINTS):,} fingerprints")
            except Exception as e:
                logging(debug_logger, "DEBUG", f"BEHAVIOUR hints error: {e}")
            try:
                reloaded = PUZ.reload_catalog_files()
                if reloaded:
                    PUZ.bump_catalog_generation()
                    with self.catalog.lock:
                        self.catalog.version += 1
                    self.status = f'reloaded at {time.strftime("%H:%M:%S")}'
                    logging(debug_logger, "DEBUG", f"CATALOG reloaded {reloaded}")
            except Exception as e:
                self.status = f'error: {e}'
                logging(debug_logger, "DEBUG", f"CATALOG WATCHER error: {e}")
                UTILS.logging_traceback('CATALOG WATCHER')
            time.sleep(self.delay)


# --- the TAIL scan: every TAIL revealed on chain, in its own DB (CONF.DB_TAILS) ------------------
# EXPLORING: TAILs (internal/tails.md)
# A CAT runs its TAIL when its inner puzzle outputs (51 () -113 tail_reveal tail_solution). Every
# asset's eve coin must run it (it has no CAT parent, so its lineage proof is ()), and a mint or
# a melt does too (extra_delta not 0): only those spends are run, so every TAIL that ever ran is
# found, and its later mints and melts. A revocable CAT wraps its inner puzzle in the revocation
# layer, which rewrites the puzzle hash of a CREATE_COIN but not the -113: the same run finds it.
# Full scan: the tail_scan job of LAUNCHtiller (TailFullScanJob); the new blocks: TailLiveScanner.
# Same pattern as the price scanner (PRICEtiller): rows by height, replaced when read again.

CAT1_MOD_HASH = '72dec062874cd4d3aab892a0906688a1ae412b0109982e1797a170add88bdcdc'
CAT2_MOD_HASH = '37bef360ee858133b69d595a906dc45d01af50379dad515eb9518abb7c1d2a7a'
REVOCATION_LAYER_HASH = '00848115554ea674131f89f311707a959ad3f4647482648f3fe91ba289131f51'
TAIL_FIRST_HEIGHT = 1_146_819  # the first CAT1 spend (DB_PUZZLES): the full scan starts here
TAIL_MAGIC_AMOUNT = -113
TAIL_INNER_MAX_COST = 11_000_000_000  # a block's cost limit: the most an inner puzzle can cost
TAIL_FULL_CHUNK = 10_000  # heights a chunk of the full scan: saved together
TAIL_FULL_LOG = Path('logs') / 'tail_scan.log'
TAIL_FULL_JOB, TAIL_LIVE_JOB = 'full', 'live'
TAIL_RESET_JOB = 'reset'  # its updated_at: when a fresh full scan deleted everything (the live scanner of any process stops)
TAIL_LIVE_BATCH = 500  # heights scanned and saved together while catching up
TAIL_REORG_HEIGHTS = 32  # read again at each new tip: a reorg replaces them
TAIL_LIVE_CATCH_UP = 50_000  # the first start goes on from the full scan's end when it is this near the tip
TAIL_ROW_TABLES = ('tail_runs',)  # rows by height: replaced when a range is scanned again


def _curried_prefix(mod_hash: str) -> bytes:
    """The first bytes of a puzzle curried from the mod: (a (q . MOD) ...), b'' when the
    catalog does not have the mod's code"""
    code = CONF.catalog_bytecode(mod_hash)
    return b'\xff\x02\xff\xff\x01' + code if code else b''


CAT_PREFIXES = {version: _curried_prefix(h) for version, h in ((1, CAT1_MOD_HASH), (2, CAT2_MOD_HASH))}


def tail_run(spend) -> dict:
    """What a CAT spend tells of its TAIL, None when it is no CAT spend or does not run its TAIL:
    cat_version, asset_id, tail (the reveal, bytes, only when it ran), coin_id, amount,
    extra_delta, eve (the lineage proof is ()), hidden_puzzle_hash (a revocable CAT)"""
    reveal = bytes(spend.puzzle_reveal)
    version = next((v for v, prefix in CAT_PREFIXES.items() if prefix and reveal.startswith(prefix)), None)
    if version is None:
        return None
    _, args = PyProgram.from_bytes(reveal).uncurry()
    _, tail_hash, inner = list(args.as_iter())[:3]
    solution = list(PyProgram.from_bytes(bytes(spend.solution)).as_iter())
    inner_solution, lineage_proof, extra_delta = solution[0], solution[1], solution[6].as_int()
    eve = lineage_proof.atom == b''
    if not eve and extra_delta == 0:
        return None
    _, conditions = inner.run_with_cost(TAIL_INNER_MAX_COST, inner_solution)
    tail = None
    for condition in conditions.as_iter():
        parts = list(condition.as_iter())
        if len(parts) >= 4 and parts[0].atom == b'\x33' and parts[2].atom is not None \
                and parts[2].as_int() == TAIL_MAGIC_AMOUNT:
            tail = parts[3]
            break
    if tail is None:
        return None
    asset_id = tail_hash.as_atom().hex()
    if tail.get_tree_hash().hex() != asset_id:
        return None  # the CAT layer would refuse it: the spend failed, it is not on chain
    inner_mod, inner_args = inner.uncurry()
    hidden = None
    if inner_mod.get_tree_hash().hex() == REVOCATION_LAYER_HASH:
        hidden = list(inner_args.as_iter())[1].as_atom().hex()
    return dict(cat_version=version, asset_id=asset_id, tail=bytes(tail), coin_id=spend.coin.name().hex(),
                amount=spend.coin.amount, extra_delta=extra_delta, eve=eve, hidden_puzzle_hash=hidden)


def tail_scan_heights(args) -> dict:
    """The TAIL runs of the heights [start, end): {start, end, runs [(height, run)], tails
    {(version, asset id): (fingerprint, reveal)}, stats}. In a worker process too"""
    start, end = args
    out = dict(start=start, end=end, runs=[], tails={}, stats={'blocks': 0, 'errors': 0, 'spends': 0})
    stats = out['stats']
    node_conn, ref_cache = node_connection(), {}
    try:
        rows = node_conn.execute("SELECT height, block FROM full_blocks WHERE in_main_chain = 1 "
                                 "AND height >= ? AND height < ? ORDER BY height", (start, end))
        for height, blob in rows:
            try:
                timestamp, spends = block_spends(node_conn, blob, ref_cache)
            except (KeyboardInterrupt, SystemExit):
                raise
            except BaseException as e:  # also a Rust panic
                stats['errors'] += 1
                logging(debug_logger, "DEBUG", f"TAIL SCAN block {height} not read: {e}")
                continue
            if timestamp is None:
                continue
            stats['blocks'] += 1
            for spend in spends:
                try:
                    run = tail_run(spend)
                except (KeyboardInterrupt, SystemExit):
                    raise
                except BaseException as e:  # a spend that does not parse or run: not a TAIL run
                    logging(debug_logger, "DEBUG", f"TAIL SCAN spend {spend.coin.name().hex()} at {height}: {e}")
                    continue
                if run is None:
                    continue
                stats['spends'] += 1
                key = (run['cat_version'], run['asset_id'])
                if key not in out['tails']:
                    out['tails'][key] = (classify_puzzle(PyProgram.from_bytes(run['tail']))[0], run['tail'])
                out['runs'].append((height, run))
    finally:
        node_conn.close()
    return out


def tail_connect(db_path=None):
    conn = sqlite3.connect(db_path or CONF.DB_TAILS, timeout=CONF.SQL_TIMEOUT)
    conn.execute("PRAGMA busy_timeout = 60000")  # the full scan process and the live scanner both write
    conn.execute("PRAGMA journal_mode = WAL")
    # tails: one row a TAIL that ran (its reveal never changes: its hash is the asset id),
    # tail_fingerprint as classify_puzzle gave it with the catalog of the scan. tail_runs: the
    # spends that ran it (eve: the first spend of a lineage; hidden_puzzle_hash: a revocable CAT).
    # scanned: the ranges of the full scan; scan_state: the full scan job and the live scanner
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS tails (cat_version INTEGER, asset_id TEXT, tail_fingerprint TEXT,
            tail_reveal BLOB, PRIMARY KEY (cat_version, asset_id));
        CREATE INDEX IF NOT EXISTS tails_fingerprint ON tails (tail_fingerprint);
        CREATE TABLE IF NOT EXISTS tail_runs (height INTEGER, cat_version INTEGER, asset_id TEXT,
            coin_id TEXT, amount INTEGER, extra_delta INTEGER, eve INTEGER, hidden_puzzle_hash TEXT);
        CREATE INDEX IF NOT EXISTS tail_runs_height ON tail_runs (height);
        CREATE INDEX IF NOT EXISTS tail_runs_asset ON tail_runs (cat_version, asset_id, height);
        CREATE TABLE IF NOT EXISTS scanned (start INTEGER, end INTEGER, scanned_at INTEGER,
            blocks INTEGER, errors INTEGER);
        CREATE TABLE IF NOT EXISTS scan_state (job TEXT PRIMARY KEY, start INTEGER, end INTEGER,
            updated_at REAL, info TEXT);
    """)
    return conn


def tail_save(conn, result: dict, scanned: bool = True) -> int:
    """The rows of a tail_scan_heights result, in place of what the DB had for its heights
    [start, end). scanned: write the range in scanned (the full scan; the live scanner keeps
    its range in scan_state). Returns the runs saved"""
    start, end = result['start'], result['end']
    runs = [tail_run_row(h, r) for h, r in result['runs']]
    with conn:
        for table in TAIL_ROW_TABLES:
            conn.execute(f"DELETE FROM {table} WHERE height >= ? AND height < ?", (start, end))
        conn.executemany("INSERT OR IGNORE INTO tails VALUES (?, ?, ?, ?)",
                         [(v, a, fp, reveal) for (v, a), (fp, reveal) in result['tails'].items()])
        conn.executemany("INSERT INTO tail_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?)", runs)
        if scanned:
            # a range scanned before that overlaps this one keeps only its parts outside it
            old = conn.execute("SELECT rowid, start, end, scanned_at, errors FROM scanned WHERE start < ? AND end > ?",
                               (end, start)).fetchall()
            for rowid, s, e, at, errors in old:
                conn.execute("DELETE FROM scanned WHERE rowid = ?", (rowid,))
                for part in ((s, start), (end, e)):
                    if part[1] > part[0]:
                        conn.execute("INSERT INTO scanned VALUES (?, ?, ?, NULL, ?)", (*part, at, errors))
            conn.execute("INSERT INTO scanned VALUES (?, ?, ?, ?, ?)",
                         (start, end, int(time.time()), result['stats']['blocks'], result['stats']['errors']))
    return len(runs)


def tail_scan_state(conn) -> dict:
    """job -> {start, end, updated_at, info} of scan_state"""
    return {job: dict(start=s, end=e, updated_at=at, info=json.loads(info or '{}'))
            for job, s, e, at, info in conn.execute("SELECT job, start, end, updated_at, info FROM scan_state")}


def tail_set_scan_state(conn, job: str, start: int, end: int, info: dict = None):
    with conn:
        conn.execute("INSERT OR REPLACE INTO scan_state VALUES (?, ?, ?, ?, ?)",
                     (job, start, end, time.time(), json.dumps(info or {})))


def tail_coverage(conn, tip: int) -> dict:
    """The heights [TAIL_FIRST_HEIGHT, tip] read: by the full scan (scanned) and the live
    scanner (scan_state 'live': [start, end)). covered heights, the gaps, the blocks read with
    an error"""
    ranges = conn.execute("SELECT start, end FROM scanned").fetchall()
    errors = conn.execute("SELECT COALESCE(SUM(errors), 0) FROM scanned").fetchone()[0]
    live = tail_scan_state(conn).get(TAIL_LIVE_JOB)
    if live and live['end'] > live['start']:
        ranges.append((live['start'], live['end']))
    merged = []
    for s, e in sorted(ranges):
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    covered, gaps, at = 0, [], TAIL_FIRST_HEIGHT
    for s, e in merged:
        s, e = max(s, at), min(e, tip + 1)
        if s > at:
            gaps.append((at, s))
        if e > s:
            covered += e - s
            at = e
    if at <= tip:
        gaps.append((at, tip + 1))
    return dict(tip=tip, first=TAIL_FIRST_HEIGHT, heights=tip + 1 - TAIL_FIRST_HEIGHT, covered=covered, gaps=gaps,
                errors=errors, live=live)


def tail_counts(conn) -> dict:
    """The TAILs that ran (in a run still on the main chain), by CAT version, the revocable ones,
    the runs, the last one"""
    by_version = dict(conn.execute("SELECT cat_version, COUNT(DISTINCT asset_id) FROM tail_runs GROUP BY cat_version"))
    runs, last = conn.execute("SELECT COUNT(*), MAX(height) FROM tail_runs").fetchone()
    revocable = conn.execute("SELECT COUNT(DISTINCT asset_id) FROM tail_runs "
                             "WHERE hidden_puzzle_hash IS NOT NULL").fetchone()[0]
    return dict(cat1=by_version.get(1, 0), cat2=by_version.get(2, 0), revocable=revocable, runs=runs, last=last)


def tail_mod(tail_fingerprint: str) -> tuple:
    """(mod hash, curried again) of a TAIL fingerprint: its first layer, after the marks of a
    mod curried again (PUZ.CURRIED_AGAIN, the circuit TAILs)"""
    hashes = tail_fingerprint.split('|')
    again = 0
    while len(hashes) > 1 and hashes[0] == PUZ.CURRIED_AGAIN:
        hashes, again = hashes[1:], again + 1
    return hashes[0], again


def tail_override(mod_hash: str) -> dict:
    """The TAIL override of a TAIL mod that is not in the catalog (tail_overrides.json: name,
    issuance, project), {} when it has none. A catalog mod takes its values from the catalog"""
    if mod_hash in CONF.KNOWN_PUZZLES:
        return {}
    return CONF.TAIL_OVERRIDES.get('tails', {}).get(mod_hash) or {}


def tail_issuance(tail_fingerprint: str) -> str:
    """The issuance id of a TAIL: the puzzle override of its mod (puzzle_overrides.json), or the
    TAIL override of a mod not in the catalog (tail_overrides.json); UNKNOWN without one"""
    mod_hash = tail_mod(tail_fingerprint)[0]
    return ((CONF.KNOWN_PUZZLES.get(mod_hash) or {}).get('issuance') or tail_override(mod_hash).get('issuance')
            or 'UNKNOWN')


def tail_label(tail_fingerprint: str, lineage: bool = False) -> str:
    """The name of a TAIL kind: the short name of its mod in the catalog, with its project in
    front when it is an app's (TibetSwap/liquidity_tail) and '+' when it is curried again; 'unknown'
    and the start of the hash for a TAIL mod that is not in the catalog. lineage: also the part
    of the catalog name that tells apart lineages of the same short name (forge/forge_lp_cat_tail v16).
    A mod not in the catalog with a TAIL override (tail_overrides.json) has its name, '~' in front:
    a value a person or an AI decided, not read from code"""
    mod_hash, again = tail_mod(tail_fingerprint)
    if mod_hash not in CONF.KNOWN_PUZZLES:
        override = tail_override(mod_hash)
        if not override.get('name'):
            return f"unknown {mod_hash.removeprefix(SHAPE_FINGERPRINT_PREFIX)[:8]}"
        project = override.get('project')
        name = f"~{override['name']}"
        label = f"{PUZ.project_label(project)}{PUZ.PROJECT_SEPARATOR}{name}" if project else name
        return '+' * again + label
    projects = sorted(PUZ.owner_projects(mod_hash) - {PUZ.CHIA_PROJECT, None})
    name = PUZ.catalog_short_name(mod_hash)
    if lineage:
        folders = PUZ.catalog_name_parts(mod_hash)[0]
        name += f" {folders[0]}" if folders else f" {mod_hash[:8]}"
    label = f"{PUZ.project_label(' + '.join(projects))}{PUZ.PROJECT_SEPARATOR}{name}" if projects else name
    return '+' * again + label


# the TAIL runs that mint (an eve spend, or a CAT coin that adds to the supply) and melt (a CAT
# coin that takes from it). On chain every run is one or the other, but a TAIL may also approve a
# run that changes nothing: then mints + melts < runs
TAIL_MINT_SQL = "SUM(r.eve OR r.extra_delta > 0)"
TAIL_MELT_SQL = "SUM(NOT r.eve AND r.extra_delta < 0)"
TAIL_DELTA_SQL = "(CASE WHEN eve = 1 THEN amount + extra_delta ELSE extra_delta END)"


def _supply_dict(versions: dict) -> dict:
    primary_v = 2 if 2 in versions else max(versions)
    p = versions[primary_v]
    return dict(supply=p['supply'], minted=p['minted'], melted=p['melted'],
                cat_version=primary_v, by_version=versions)


def cat_supplies(db_path=None) -> dict:
    """asset_id -> {supply, minted, melted, cat_version, by_version} from tail_runs in DB_TAILS.
    Amounts are in CAT units (mojos / 1000). Primary version prefers CAT2 when present."""
    if not os.path.exists(db_path or CONF.DB_TAILS):
        return {}
    conn = tail_connect(db_path)
    try:
        rows = conn.execute(f"""
            SELECT asset_id, cat_version,
                   SUM({TAIL_DELTA_SQL}),
                   SUM(CASE WHEN {TAIL_DELTA_SQL} > 0 THEN {TAIL_DELTA_SQL} ELSE 0 END),
                   SUM(CASE WHEN {TAIL_DELTA_SQL} < 0 THEN -{TAIL_DELTA_SQL} ELSE 0 END)
            FROM tail_runs GROUP BY asset_id, cat_version""").fetchall()
    finally:
        conn.close()
    by_asset = {}
    for asset_id, version, supply, minted, melted in rows:
        by_asset.setdefault(asset_id, {})[version] = dict(
            supply=(supply or 0) / 1000.0, minted=(minted or 0) / 1000.0, melted=(melted or 0) / 1000.0)
    return {asset_id: _supply_dict(versions) for asset_id, versions in by_asset.items()}


def cat_tail_supply(asset_id: str, db_path=None):
    """Supply dict for one asset_id (see cat_supplies), or None when not found."""
    if not os.path.exists(db_path or CONF.DB_TAILS):
        return None
    asset_id = str(asset_id).lower().removeprefix('0x')
    conn = tail_connect(db_path)
    try:
        rows = conn.execute(f"""
            SELECT cat_version,
                   SUM({TAIL_DELTA_SQL}),
                   SUM(CASE WHEN {TAIL_DELTA_SQL} > 0 THEN {TAIL_DELTA_SQL} ELSE 0 END),
                   SUM(CASE WHEN {TAIL_DELTA_SQL} < 0 THEN -{TAIL_DELTA_SQL} ELSE 0 END)
            FROM tail_runs WHERE asset_id = ? GROUP BY cat_version""", (asset_id,)).fetchall()
    finally:
        conn.close()
    if not rows:
        return None
    versions = {version: dict(supply=(supply or 0) / 1000.0, minted=(minted or 0) / 1000.0,
                              melted=(melted or 0) / 1000.0) for version, supply, minted, melted in rows}
    return _supply_dict(versions)


def tail_kinds(conn) -> list:
    """The TAILs grouped by their fingerprint (the TAIL mod for a curried TAIL): [dict(
    fingerprint, label, issuance, cat1, cat2, revocable, runs, mints, melts, first, last)], the
    most CATs first"""
    rows = conn.execute(f"""
        SELECT t.tail_fingerprint,
               COUNT(DISTINCT CASE WHEN r.cat_version = 1 THEN r.asset_id END),
               COUNT(DISTINCT CASE WHEN r.cat_version = 2 THEN r.asset_id END),
               COUNT(DISTINCT CASE WHEN r.hidden_puzzle_hash IS NOT NULL THEN r.asset_id END),
               COUNT(*), {TAIL_MINT_SQL}, {TAIL_MELT_SQL}, MIN(r.height), MAX(r.height)
        FROM tail_runs r JOIN tails t USING (cat_version, asset_id)
        GROUP BY t.tail_fingerprint""").fetchall()
    out = []
    for fp, cat1, cat2, revocable, runs, mints, melts, first, last in rows:
        out.append(dict(fingerprint=fp, label=tail_label(fp), issuance=tail_issuance(fp), cat1=cat1, cat2=cat2,
                        revocable=revocable, runs=runs, mints=mints, melts=melts, first=first, last=last))
    # two kinds with the same label: lineages of one short name, told apart by their catalog name
    labels = [k['label'] for k in out]
    for k in out:
        if labels.count(k['label']) > 1:
            k['label'] = tail_label(k['fingerprint'], lineage=True)
    return sorted(out, key=lambda k: (-(k['cat1'] + k['cat2']), k['label']))


def tail_cats(conn, tail_fingerprint: str = None) -> list:
    """Every CAT the TAIL scan found (in a run still on the main chain): [dict(asset_id, versions
    (CAT1, CAT2), tail (tail_label of its TAIL), issuance, revocable, runs, mints, melts, first,
    last)], the last run first. tail_fingerprint: only the CATs of that TAIL kind (tail_kinds)"""
    where, args = ("WHERE t.tail_fingerprint = ?", (tail_fingerprint,)) if tail_fingerprint else ('', ())
    rows = conn.execute(f"""
        SELECT r.asset_id, GROUP_CONCAT(DISTINCT r.cat_version), MAX(r.hidden_puzzle_hash IS NOT NULL),
               COUNT(*), {TAIL_MINT_SQL}, {TAIL_MELT_SQL}, MIN(r.height), MAX(r.height), MAX(t.tail_fingerprint)
        FROM tail_runs r JOIN tails t USING (cat_version, asset_id) {where}
        GROUP BY r.asset_id ORDER BY MAX(r.height) DESC""", args).fetchall()
    labels = {}
    out = []
    for asset_id, versions, revocable, runs, mints, melts, first, last, fp in rows:
        if fp not in labels:
            labels[fp] = (tail_label(fp), tail_issuance(fp))
        out.append(dict(asset_id=asset_id, versions=', '.join(f"CAT{v}" for v in sorted(versions.split(','))),
                        tail=labels[fp][0], issuance=labels[fp][1], revocable=bool(revocable), runs=runs,
                        mints=mints, melts=melts, first=first, last=last))
    return out


def cat_tail_data(asset_id: str, db_path=None) -> list:
    """(key, value) pairs of the TAIL of a CAT for the coin screen: its name (tail_label), issuance,
    curried arguments (PUZ.tail_data), when it was minted. [] before the TAIL scan has it"""
    if not os.path.exists(db_path or CONF.DB_TAILS):
        return []
    conn = tail_connect(db_path)
    try:
        row = conn.execute("SELECT tail_fingerprint, tail_reveal FROM tails WHERE asset_id = ? "
                           "ORDER BY cat_version DESC LIMIT 1", (asset_id,)).fetchone()
        if row is None:
            return [('TAIL', 'not found by the TAIL scan')]
        first, runs, revocable = conn.execute(
            "SELECT MIN(height), COUNT(*), MAX(hidden_puzzle_hash IS NOT NULL) FROM tail_runs WHERE asset_id = ?",
            (asset_id,)).fetchone()
    finally:
        conn.close()
    fp, reveal = row
    out = [('TAIL', tail_label(fp)),
           ('issuance', PUZ.value_label('issuance', tail_issuance(fp)))]
    out += PUZ.tail_data(PyProgram.from_bytes(bytes(reveal)))
    if first is not None:
        out.append(('TAIL runs', f"{runs:,}, the first at height {first:,}" + (", revocable" if revocable else '')))
    return out


def tail_full_scan(end: int, workers: int, chunk: int = TAIL_FULL_CHUNK, db_path=None, log=print):
    """The full scan job: the gaps of [TAIL_FIRST_HEIGHT, end) in chunks, each saved as it is read
    (resumable: what is in scanned is not read again)"""
    conn = tail_connect(db_path)
    try:
        todo = [(s, min(s + chunk, e)) for s, e in tail_coverage(conn, end - 1)['gaps'] for s in range(s, e, chunk)]
        log(f"{len(todo)} chunks to scan, heights {TAIL_FIRST_HEIGHT:,}..{end:,}, {workers} workers")
        t0, total = time.time(), {'blocks': 0, 'errors': 0, 'spends': 0}
        with mp.Pool(workers) as pool:
            for k, part in enumerate(pool.imap_unordered(tail_scan_heights, todo)):
                tail_save(conn, part)
                for key in total:
                    total[key] += part['stats'][key]
                elapsed = time.time() - t0
                log(f"[{k + 1}/{len(todo)}] {part['start']:,}-{part['end']:,}: {part['stats']['blocks']} tx blocks, "
                    f"{len(part['runs'])} TAIL runs, {part['stats']['errors']} errors | elapsed {elapsed / 60:.0f} min, "
                    f"eta {elapsed / (k + 1) * (len(todo) - k - 1) / 60:.0f} min")
    finally:
        conn.close()
    log(f"done: {total}")


class TailFullScanJob:
    """Start, stop and follow the full TAIL scan process (as PRICE.FullScanJob): it survives a
    restart of roto and is resumed from what scanned has"""

    def __init__(self, db_path=None):
        self.db_path = db_path
        self.message = None

    def state(self) -> dict:
        """end, pid, running, info, eta (s) of the full scan"""
        conn = tail_connect(self.db_path)
        try:
            full = tail_scan_state(conn).get(TAIL_FULL_JOB)
            out = dict(end=None, pid=None, running=False, info={}, eta=None)
            if full is None:
                return out
            info = full['info']
            out.update(end=full['end'], pid=info.get('pid'), info=info, running=process_alive(info.get('pid')))
            if out['running']:
                cov = tail_coverage(conn, full['end'] - 1)
                done = cov['covered'] - (info.get('covered_at_start') or 0)
                if done > 0:
                    out['eta'] = (time.time() - (info.get('started_at') or 0)) / done * (cov['heights'] - cov['covered'])
            return out
        finally:
            conn.close()

    def start(self, fresh: bool, workers: int):
        """Start the full scan process, up to the tip; fresh: delete what the DB has and scan
        everything again (after a change of how the spends are read)"""
        tip = chain_tip()
        conn = tail_connect(self.db_path)
        try:
            if fresh:
                with TAIL_LIVE_SCANNER.lock:  # the live scanner must not write its old range back
                    TAIL_LIVE_SCANNER.generation += 1
                    with conn:
                        for table in TAIL_ROW_TABLES + ('tails', 'scanned', 'scan_state'):
                            conn.execute(f"DELETE FROM {table}")
                        # the same for a live scanner in another process (the service)
                        conn.execute("INSERT INTO scan_state VALUES (?, NULL, NULL, ?, '{}')",
                                     (TAIL_RESET_JOB, time.time()))
            covered = tail_coverage(conn, tip)['covered']
            TAIL_FULL_LOG.parent.mkdir(parents=True, exist_ok=True)
            process = subprocess.Popen([sys.executable, '-m', 'src.LAUNCHtiller', 'tail_scan',
                                        str(self.db_path or CONF.DB_TAILS), '--to', str(tip + 1),
                                        '--workers', str(workers), '--chunk', str(TAIL_FULL_CHUNK)],
                                       stdout=open(TAIL_FULL_LOG, 'a'), stderr=subprocess.STDOUT,
                                       start_new_session=True, cwd=os.getcwd())
            tail_set_scan_state(conn, TAIL_FULL_JOB, TAIL_FIRST_HEIGHT, tip + 1,
                                dict(pid=process.pid, workers=workers, chunk=TAIL_FULL_CHUNK, started_at=time.time(),
                                     covered_at_start=covered))
        finally:
            conn.close()
        self.message = f"TAIL scan started: heights {TAIL_FIRST_HEIGHT:,}-{tip:,}, {workers} workers"

    def stop(self):
        pid = self.state()['pid']
        if process_alive(pid):
            os.killpg(pid, signal.SIGTERM)  # the workers are in its process group
            self.message = "TAIL scan stopped: resume it to scan what is left"


class TailLiveScanner:
    """Follow the tip (as PRICE.LiveScanner): every delay, scan from the last height read to the
    tip, the last TAIL_REORG_HEIGHTS heights again when the tip moved (tail_save replaces what
    they had). The first time it starts at the tip (the full scan takes what is before); after a
    stop it goes on from where it was, so a gap is filled"""

    def __init__(self, delay: float, db_path=None):
        self.delay = delay
        self.db_path = db_path
        self.status = 'waiting'
        self.tip = None
        self.thread = None
        self.wake = threading.Event()
        self.lock = threading.Lock()  # a fresh full scan deletes everything: not while a batch is saved
        self.generation = 0  # changed by a fresh full scan: a scan going on stops
        self.owner_lock = UTILS.OwnerLock('tail_live_scan')  # EXPLORING: services (internal/services.md)

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self.run, daemon=True, name='TAIL live scanner')
            self.thread.start()

    def run(self):
        while True:
            try:
                self.scan()
            except Exception as e:
                self.status = f'error: {e}'
                logging(debug_logger, "DEBUG", f"TAIL LIVE SCAN error: {e}")
            self.wake.wait(self.delay)
            self.wake.clear()

    def scan(self):
        if not self.owner_lock.take():
            self.status = f'scanned by {self.owner_lock.owner_status()}'
            return
        tip = chain_tip()
        generation = self.generation
        conn = tail_connect(self.db_path)
        try:
            states = tail_scan_state(conn)
            live, reset = states.get(TAIL_LIVE_JOB), states.get(TAIL_RESET_JOB)
            if live is None:
                # the first time: from the tip, or from where the full scan ended when it is near
                start = max(tip - TAIL_REORG_HEIGHTS, TAIL_FIRST_HEIGHT)
                last_scanned = conn.execute("SELECT MAX(end) FROM scanned").fetchone()[0]
                if last_scanned and tip - TAIL_LIVE_CATCH_UP < last_scanned < start:
                    start = last_scanned
                live = dict(start=start, end=start)
            if tip == self.tip and live['end'] > tip:
                self.status = f'up to date at {tip:,}'
                return
            height = max(live['start'], min(live['end'], tip + 1) - TAIL_REORG_HEIGHTS)
            while height <= tip:
                end = min(height + TAIL_LIVE_BATCH, tip + 1)
                self.status = f'scanning blocks {height:,}-{end - 1:,} of {tip:,}'
                part = tail_scan_heights((height, end))
                with self.lock:
                    if self.generation != generation or tail_scan_state(conn).get(TAIL_RESET_JOB) != reset:
                        return  # a fresh full scan deleted everything: start again from the tip
                    events = tail_live_events(conn, part, tip)
                    tail_save(conn, part, scanned=False)
                    tail_set_scan_state(conn, TAIL_LIVE_JOB, live['start'], max(end, live['end']))
                WDB.add_events(events)
                height = end
            self.tip = tip
            self.status = f'up to date at {tip:,}'
        finally:
            conn.close()


def tail_run_row(height: int, run: dict) -> tuple:
    """The tail_runs row of a run of tail_scan_heights"""
    return (height, run['cat_version'], run['asset_id'], run['coin_id'], run['amount'], run['extra_delta'],
            int(run['eve']), run['hidden_puzzle_hash'])


def tail_run_event(row) -> tuple:
    height, cat_version, asset_id, coin_id, amount, extra_delta, eve, hidden_puzzle_hash = row
    return height, dict(cat_version=cat_version, asset_id=asset_id, coin_id=coin_id, amount=amount,
                        extra_delta=extra_delta, eve=bool(eve), hidden_puzzle_hash=hidden_puzzle_hash)


def tail_live_events(conn, part: dict, tip: int) -> list:
    """The events of a TAIL live scan result, before it is saved (EXPLORING: services,
    internal/services.md): the runs the DB does not have yet (tail_run), the ones it had that are
    gone (reverted), and a cat_minted for a TAIL the DB did not know. Only the last
    CONF.EVENT_HEIGHTS heights (a catch-up after a long stop does not send old runs as news)"""
    near = max(part['start'], tip - CONF.EVENT_HEIGHTS + 1)
    if part['end'] <= near:
        return []
    old = conn.execute("SELECT height, cat_version, asset_id, coin_id, amount, extra_delta, eve, hidden_puzzle_hash "
                       "FROM tail_runs WHERE height >= ? AND height < ?", (near, part['end'])).fetchall()
    runs = [(h, r) for h, r in part['runs'] if h >= near]
    events = WDB.row_events('tail_run', old, [tail_run_row(h, r) for h, r in runs], tail_run_event)
    for (cat_version, asset_id), (fingerprint, _) in part['tails'].items():
        if conn.execute("SELECT 1 FROM tails WHERE cat_version = ? AND asset_id = ?",
                        (cat_version, asset_id)).fetchone():
            continue
        heights = [h for h, r in runs if (r['cat_version'], r['asset_id']) == (cat_version, asset_id)]
        if heights:
            events.append(('cat_minted', min(heights), dict(cat_version=cat_version, asset_id=asset_id,
                                                            tail_fingerprint=fingerprint)))
    return events


TAIL_FULL_SCAN = TailFullScanJob()
TAIL_LIVE_SCANNER = TailLiveScanner(CONF.PUZZLE_SCAN_CHAIN_DELAY)


CATALOG = PuzzleCatalog(CONF.DB_PUZZLES)
FULL_SCAN = FullScanJob()
WINDOW_COUNTS = WindowCounts(CATALOG)
REVEAL_COUNTS = RevealCounts(CATALOG)
CHAIN_SCANNER = ChainPuzzleScanner(CATALOG, CONF.PUZZLE_SCAN_CHAIN_DELAY)
MEMPOOL_SCANNER = MempoolPuzzleScanner(CATALOG, CONF.PUZZLE_SCAN_MEMPOOL_DELAY,
                                       CONF.PUZZLE_SCAN_MEMPOOL_FAST_DELAY, CONF.MEMPOOL_VALIDATED_TX_DELAY)
CATALOG_WATCHER = CatalogFileWatcher(CATALOG, CONF.PUZZLE_CATALOG_WATCH_DELAY)


def hash_hex(value):
    """A header hash of the node DB (bytes) or of live_blocks, as hex"""
    if value is None:
        return None
    return value.hex() if isinstance(value, (bytes, bytearray, memoryview)) else strip_0x(str(value))


def reorg_event(fork: int, old_tip: int, new_tip: int, old_hash, new_hash) -> tuple:
    """The event of a reorg seen by the chain puzzle scanner (EXPLORING: services,
    internal/services.md): the first height whose block changed, how many blocks were rolled back
    (the old tip is the last height counted), and the two blocks at the fork. A reorg deeper than
    LIVE_REORG_DEPTH is not seen"""
    return ('reorg', fork, dict(fork_height=fork, depth=old_tip - fork + 1, old_tip=old_tip, new_tip=new_tip,
                                old_hash=hash_hex(old_hash), new_hash=hash_hex(new_hash)))


BLOCK_WAKE_AGAIN = 3  # s: the second wake after a new block, in case the node's DB did not have it yet


def wake_on_block(scanners: list):
    """The callback of the daemon's new block events: the scanners read the block now, not at the
    end of their wait (EXPLORING: services, internal/services.md). Subscribe it to NEW_BLOCK and
    to GET_BLOCKCHAIN_STATE (TYPES.DaemonEvent): while the node syncs it sends no `block`, only
    the state, at each new peak; a state with a peak already seen wakes nothing. Each scanner is
    woken again BLOCK_WAKE_AGAIN seconds later: the event can come before the block is in the
    node's DB, and a scanner that saw the same tip would wait for its next round"""
    peak = [None]

    def on_block(data=None):
        if (data or {}).get('command') == 'get_blockchain_state':
            try:
                height = data['data']['blockchain_state']['peak']['height']
            except (KeyError, TypeError):
                return
            if peak[0] is not None and height <= peak[0]:
                return
            peak[0] = height
        for scanner in scanners:
            scanner.wake.set()
        timer = threading.Timer(BLOCK_WAKE_AGAIN, lambda: [scanner.wake.set() for scanner in scanners])
        timer.daemon = True
        timer.start()
    return on_block


def open_catalog():
    """Load the puzzles saved in the DB and start the catalog file watcher, only once: the screens
    show them also when the live scanners are off"""
    if CATALOG_WATCHER.thread is not None:
        return
    CONF.DB_FOLDER.mkdir(exist_ok=True)
    CATALOG.load()
    PUZ.reload_catalog_files()  # remember the state of the files loaded by CONFtiller
    CATALOG_WATCHER.start()


def start_scanners():
    """Open the catalog and start the chain and mempool scanners and the TAIL live scanner, only once"""
    if CHAIN_SCANNER.thread is not None:
        return
    open_catalog()
    CHAIN_SCANNER.start()
    MEMPOOL_SCANNER.start()
    TAIL_LIVE_SCANNER.start()
    threading.Thread(target=warm_saved_groups, daemon=True, name='warm saved groups').start()
