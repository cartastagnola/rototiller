"""The trades of the CATs, read from the spends of the node DB (EXPLORING: CAT prices, internal/cat-prices.md).

A block is read with its conditions, and its spends are grouped: two spends are in the same group
when one creates a coin the other spends, when one asserts an announcement the other makes, or
when they send each other a message. A group is a spend bundle, or a few bundles spent together.

- Offers: the settlement coins (OFFER_MOD, XCH or a CAT curried around it) pay notarized payments:
  a nonce, which is one side of an offer, and what that side receives. The fills of a group are
  what each nonce receives, in each asset; a group with two assets is a trade between them.
- Pools (TibetSwap and Forge): a pool keeps its reserves in coins with one puzzle hash per asset
  (p2_singleton_flashloan, p2_delegated_by_singleton, curried with the pool's launcher id). In a
  block the reserve coin of an asset is spent and made again, once per action: the difference
  between two reserve coins is what the pool received (> 0) or paid (< 0). An action where one
  asset comes in and one goes out is a swap; the rest (both in, both out) is liquidity.
- A group with an NFT (the NFT state layer) is an NFT trade: left out.

Amounts are in mojos (XCH 10^12 a coin, a CAT 1000). The trades are saved in CONF.DB_PRICES
(scan_to_db) and read by load_trades.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import multiprocessing as mp
import os
from pathlib import Path
import signal
import sqlite3
import statistics
import subprocess
import sys
import threading
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass, field

import zstd
from chia.consensus.default_constants import DEFAULT_CONSTANTS
from chia.types.blockchain_format.program import Program
from chia.wallet.cat_wallet.cat_utils import CAT_MOD_HASH
from chia.wallet.trading.offer import OFFER_MOD_HASH
from chia_rs import Coin, FullBlock, get_spends_for_trusted_block, get_spends_for_trusted_block_with_conditions

import src.CONFtiller as CONF
import src.SCANtiller as SCAN
import src.UTILStiller as UTILS
import src.WDBtiller as WDB
from src.CONFtiller import logging, debug_logger

XCH = 'xch'
XCH_MOJOS = 10 ** 12
CAT_MOJOS = 1_000
OFFER_HASH = bytes(OFFER_MOD_HASH)
# the settlement puzzle before chia 1.6 (settlement_payments_old, from 1,243,725): the same, without the
# check that an amount is positive
OFFER_OLD_HASH = bytes.fromhex('bae24162efbd568f89bc7a340798a6118df0189eb9e3f8697bcea27af99f8f79')
OFFER_HASHES = {OFFER_HASH, OFFER_OLD_HASH}
CAT_HASH = bytes(CAT_MOD_HASH)
CAT1_HASH = bytes.fromhex('72dec062874cd4d3aab892a0906688a1ae412b0109982e1797a170add88bdcdc')  # CAT v1 (to July 2022)
CAT_HASHES = {CAT_HASH, CAT1_HASH}
FIRST_HEIGHT = 1_243_725  # the first settlement coin (old puzzle): the full scan starts here
# revocable CATs: CAT( revocation_layer(hidden puzzle hash, inner puzzle hash) ), the inner is curried as a hash
REVOCATION_HASH = bytes.fromhex('00848115554ea674131f89f311707a959ad3f4647482648f3fe91ba289131f51')
SINGLETON_HASH = bytes.fromhex('7faa3253bfddd1e0decb0906b2dc6247bbc4cf608f58345d173adb63e8b47c9f')
NFT_STATE_HASH = 'a04d9f57764f54a43e4030befb4d80026e870519aaa66334aef8304f5d0393c2'
# the pool singletons: a layer of their layered puzzle -> venue
POOL_LAYERS = {
    'aa334c2cd5a112871498357aec327922aabd3a08f49b06e3193652c614742925': 'tibet',  # pair_inner_puzzle
    '23b0af536d92deddaa1b384e6d08bf1a9873f01ea970567cfb9b49a68dcd77c1': 'tibet',  # v2r pair_inner_puzzle
    'f5b2e454f879ffbc231d7ec4aa8a61110788c628b744c027063eb753bee473f3': 'tibet',  # v1 beta pair_inner_puzzle
    '45d95942c2cf03723f5429df769beb4f0f987edd4af7f90de398bd7e237bf057': 'forge',  # multi_reserve_finalizer
}
# the reserve puzzles (curried: singleton mod hash, launcher id, ...)
RESERVE_MODS = {
    bytes.fromhex('e889b0009716ec3ab166338a3785533b9c2c041f1c2e2346afe55bb1639c2904'),  # tibet p2_singleton_flashloan
    bytes.fromhex('f28ec9bbf3da851ec00162fe5f189d873df9ee62370b43dcd8eba83093ff3cce'),  # tibet v1 beta
    bytes.fromhex('3f2358e5141470a084ab2f68126f6f07269f01a690994f364e67c9624bb6e05e'),  # p2_delegated_by_singleton (rue)
    bytes.fromhex('57d1db4000b7123a3f0a79d56a0db69c65b897f7ee5c50f4098925cb8b6920ae'),  # p2_delegated_by_singleton
}
CREATE_COIN, CREATE_COIN_ANN, ASSERT_COIN_ANN, CREATE_PUZZLE_ANN, ASSERT_PUZZLE_ANN = 51, 60, 61, 62, 63
ASSERT_CONCURRENT_SPEND, SEND_MESSAGE, RECEIVE_MESSAGE = 64, 66, 67
MESSAGE_MIN_BYTES = 8  # a shorter message is not used to join spends (it could be common)
RESERVE_PARENT_DEPTH = 4  # a new reserve coin is looked for this many parents above the old one
PUZZLE_CACHE_SIZE = 200_000
SIDE_SEARCH_COINS = 12  # side_coins: the coins tried, and how many together at most
SIDE_SEARCH_SIZE = 3
FORGE_CONFIG_DEPTH = 60  # forge_config: how deep the solution is searched
TIED_MAX = 64  # tied_component: a bigger set of tied coins is not one side (it is not tried)


@dataclass
class SpendInfo:
    """What a puzzle hash is, for the trades (cached by puzzle hash; a singleton is cached too,
    its puzzle hash changes at each spend)"""
    settlement: str = None  # the asset of a settlement coin (XCH or the tail hex)
    reserve: tuple = None  # (launcher id hex, asset) of a pool reserve coin
    pool: tuple = None  # (venue, launcher id hex, singleton struct hash hex) of a pool singleton
    nft: bool = False
    revocable: bool = False  # a settlement coin of a revocable CAT (its solution is one level deeper)
    singleton: str = None  # the layered puzzle fingerprint of a singleton that is no pool and no NFT
    pool_state: tuple = None  # a Forge pool: (reserves, fees owed, DAO fees owed) curried before the spend, in its asset order


@dataclass
class BlockTrades:
    height: int
    timestamp: int
    fills: list = field(default_factory=list)  # (group, nonce hex, {asset: received}, {asset: gave})
    trades: list = field(default_factory=list)  # dicts, see trade()
    pool_states: list = field(default_factory=list)  # dicts: the reserves of each pool after the block
    singletons: dict = field(default_factory=dict)  # fingerprint -> groups with an offer it was spent in
    nft_groups: int = 0


def trade(height, timestamp, venue, kind, flows: dict, pool=None, group=None) -> dict:
    """flows: asset -> mojos. An offer: what changed hands in each asset (all positive). A pool
    action: what the pool received (> 0) or paid (< 0)"""
    return {'height': int(height), 'timestamp': int(timestamp), 'venue': venue, 'kind': kind, 'pool': pool,
            'group': group, 'flows': flows}


def spend_info(puzzle_reveal: bytes, puzzle_hash: bytes) -> SpendInfo:
    if puzzle_hash in OFFER_HASHES:
        return SpendInfo(settlement=XCH)
    info = SpendInfo()
    try:
        puzzle = Program.from_bytes(puzzle_reveal)
        mod, args = puzzle.uncurry()
        mod_hash = bytes(mod.get_tree_hash())
        if mod_hash in CAT_HASHES:
            tail = args.at('rf').as_atom().hex()
            inner = args.at('rrf')
            if bytes(inner.get_tree_hash()) in OFFER_HASHES:
                info.settlement = tail
                return info
            mod2, args2 = inner.uncurry()
            if bytes(mod2.get_tree_hash()) == REVOCATION_HASH:
                if args2.at('rrf').as_atom() in OFFER_HASHES:
                    info.settlement, info.revocable = tail, True
                return info
            if bytes(mod2.get_tree_hash()) in RESERVE_MODS:
                info.reserve = (args2.at('rf').as_atom().hex(), tail)
        elif mod_hash in RESERVE_MODS:
            info.reserve = (args.at('rf').as_atom().hex(), XCH)
        elif mod_hash == SINGLETON_HASH:
            fingerprint, _ = SCAN.classify_puzzle(puzzle)
            layers = fingerprint.split('|')
            if NFT_STATE_HASH in layers:
                info.nft = True
            venue = next((POOL_LAYERS[x] for x in layers if x in POOL_LAYERS), None)
            if venue:
                struct = args.at('f')
                info.pool = (venue, struct.rest().first().as_atom().hex(), struct.get_tree_hash().hex())
                if venue == 'forge':
                    info.pool_state = forge_state(args.at('rf'))
            elif not info.nft:
                info.singleton = fingerprint
    except Exception as e:  # a puzzle that does not uncurry as expected: nothing for the trades
        logging(debug_logger, "DEBUG", f"PRICE spend_info {puzzle_hash.hex()}: {e}")
    return info


def forge_state(inner: Program):
    """(reserves, fees owed, DAO fees owed) of a Forge pool: the last argument curried in its
    action layer is the state [reserves, total_lp, fees_owed, oracle, prev_root, dao_fee_bps,
    dao_owed, ...] (forge_v15_driver.forge_state). None when it does not read so"""
    try:
        _, args = inner.uncurry()
        state = list(list(args.as_iter())[-1].as_iter())
        reserves = [x.as_int() for x in state[0].as_iter()]
        fees = [x.as_int() for x in state[2].as_iter()]
        dao = [x.as_int() for x in state[6].as_iter()] if len(state) > 6 else [0] * len(reserves)
        if len(fees) == len(reserves) == len(dao):
            return reserves, fees, dao
    except Exception:
        pass
    return None


def forge_config(solution: Program, depth: int = 0):
    """(asset ids, weights, fee bps) of a Forge pool, from the PoolConfig curried in the leaf its
    solution reveals: [asset ids (zeros for XCH), weights, fee_bps, ...] in every version
    (forge_v15_driver config). None when no leaf is found"""
    if depth > FORGE_CONFIG_DEPTH or not solution.pair:
        return None
    try:
        _, args = solution.uncurry()
        if args is not None and args.pair and args.first().pair:
            config = args.first()
            ids = [x.as_atom() for x in config.first().as_iter()]
            if len(ids) >= 2 and all(x is not None and len(x) == 32 for x in ids):
                weights = [x.as_int() for x in config.rest().first().as_iter()]
                if len(weights) == len(ids):
                    assets = [XCH if x == bytes(32) else x.hex() for x in ids]
                    return assets, weights, config.rest().rest().first().as_int()
    except Exception:
        pass
    return forge_config(solution.first(), depth + 1) or forge_config(solution.rest(), depth + 1)


def settlement_payments(solution: bytes, asset: str, revocable: bool = False) -> list:
    """[(nonce hex, tree hash of the notarized payment, [(puzzle hash, mojos)])] that a settlement
    coin pays. The coin announces the tree hash: the coins of that side assert it"""
    sol = Program.from_bytes(solution)
    if asset != XCH:
        sol = sol.first()  # the inner solution of the CAT
    if revocable:
        sol = sol.rest().rest().first()  # the revocation layer: (hidden inner_puzzle inner_solution)
    out = []
    for notarized in sol.as_iter():
        payments = [(p.first().as_atom(), p.rest().first().as_int()) for p in notarized.rest().as_iter()]
        out.append((notarized.first().as_atom().hex(), bytes(notarized.get_tree_hash()), payments))
    return out


def nonce_of(spend_indexes, coins) -> set:
    """The nonces a side with these coins can have: the tree hash of their sorted ids
    (seen on chain) or of their sorted [parent, puzzle hash, amount] (Offer.notarize_payments)"""
    ids = sorted(coins[j][0] for j in spend_indexes)
    as_lists = [[coins[j][3], coins[j][1], coins[j][2]] for j in sorted(spend_indexes, key=lambda j: coins[j][0])]
    return {Program.to(ids).get_tree_hash().hex(), Program.to(as_lists).get_tree_hash().hex()}


def tied_component(j: int, tied: dict) -> set:
    """The coins tied to j, directly or through others (the coins of one spend bundle: a CAT
    ring, the announcement of a wallet's first coin). None when it grows past TIED_MAX"""
    seen, todo = {j}, [j]
    while todo:
        for k in tied.get(todo.pop(), ()):
            if k not in seen:
                seen.add(k)
                if len(seen) > TIED_MAX:
                    return None
                todo.append(k)
    return seen


def side_coins(nonce: str, asserters: set, makers: list, coins: list, linked: dict = None, tied: dict = None):
    """The spends of the coins of a side: its nonce is the hash of its coins. They are the coins
    that assert its payments, and maybe some that do not (the other coins of a CAT ring, a coin
    that pays the fee). Tried in order: the asserters, with the coins tied to them by
    ASSERT_CONCURRENT_SPEND (linked), each asserter with the coins tied to it by announcements
    (tied: its spend bundle), then a few combinations. None when no set gives the nonce"""
    linked, tied = linked or {}, tied or {}

    def is_side(s):
        return bool(s) and nonce in nonce_of(s, coins)

    near = {k for j in asserters for k in linked.get(j, ())} - asserters
    components = [c for c in (tied_component(j, tied) for j in asserters) if c]
    # a coin of another side can assert the same payment (a taker that checks the makers are
    # paid): each asserter is tried alone too
    tries = [asserters, asserters | near] + components
    if len(asserters) > 1:
        tries += [s for j in asserters for s in ({j}, {j} | linked.get(j, set()))]
        tries.append(set().union(*components) if components else set())
    for s in tries:
        if is_side(s):
            return s
    bundle = set().union(*components) if components else set()
    others = ([j for j in makers if j in bundle and j not in asserters]
              + [j for j in makers if j in near and j not in bundle]
              + [j for j in makers if j not in asserters and j not in near and j not in bundle])[:SIDE_SEARCH_COINS]
    bases = [asserters] + ([{j} for j in asserters] if len(asserters) > 1 else [])
    for size in range(1, SIDE_SEARCH_SIZE + 1):
        for extra in itertools.combinations(others, size):
            for base in bases:
                if is_side(base | set(extra)):
                    return base | set(extra)
    return None


def offer_sides(sides: list, pool_actions: list) -> list:
    """The sides of a group that are trades: [(received, gave)] of sides [(received, gave,
    with_pool)], without the sides that miss one half, the side of a swap with a pool (it traded
    with a pool and receives what the pool paid or gives what it received), one of two sides that
    mirror each other, and a taker that is the sum of the makers it took"""
    # the user of a pool receives what the pool paid, or gives what the pool received (the fees
    # come out of the other half)
    mirrors = [({a: -v for a, v in t['flows'].items() if v < 0}, {a: v for a, v in t['flows'].items() if v > 0})
               for t in pool_actions]
    # a router: a side that only receives what a pool paid (the spread, when it took an offer and
    # swapped it with the pool). Then the side that gave what the pool got is a maker, not the
    # pool's user: its trade is kept, at its own price
    paid_assets = {a for t in pool_actions for a, v in t['flows'].items() if v < 0}
    router = any(received and not gave and set(received) <= paid_assets for received, gave, _ in sides)
    kept = []
    for received, gave, with_pool in sides:
        if not received or not gave:
            continue
        if with_pool and any(set(received) == set(paid) and set(gave) == set(got)
                             and (received == paid or (gave == got and not router))
                             for paid, got in mirrors):
            continue
        if any(r == gave and g == received for r, g in kept):
            continue
        kept.append((received, gave))
    if len(kept) >= 3:
        for k, (received, gave) in enumerate(kept):
            others = kept[:k] + kept[k + 1:]
            if received == add([g for _, g in others]) and gave == add([r for r, _ in others]):
                return others
    # a taker with one half read almost empty: it receives exactly what the makers gave, and its
    # other half is a sliver of what they received (its CAT settlement coins made with 0 or 1
    # mojo, the ring paying the rest: what it gave is read from their amounts). Its trade would
    # repeat the makers' at a wrong price. A half only a bit short is a real side: a bot that
    # matched two makers and kept the difference (both trades are real)
    if len(kept) >= 2:
        for k, (received, gave) in enumerate(kept):
            others = kept[:k] + kept[k + 1:]
            others_gave, others_received = add([g for _, g in others]), add([r for r, _ in others])
            if ((received == others_gave and short_of(gave, others_received))
                    or (gave == others_received and short_of(received, others_gave))):
                return others
    return kept


TAKER_SLIVER = 0.01  # offer_sides: a taker's half read as at most this part of the makers' is misread


def short_of(amounts: dict, full: dict) -> bool:
    """amounts has the assets of full, each a sliver of it (TAKER_SLIVER)"""
    return set(amounts) == set(full) and all(amounts[a] <= full[a] * TAKER_SLIVER for a in full)


def add(amounts: list) -> dict:
    out = {}
    for d in amounts:
        for a, v in d.items():
            out[a] = out.get(a, 0) + v
    return out


class Groups:
    """union-find on the spend indexes of a block"""

    def __init__(self, n):
        self.parent = list(range(n))

    def find(self, i):
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def join(self, i, j):
        a, b = self.find(i), self.find(j)
        if a != b:
            self.parent[max(a, b)] = min(a, b)


def sha(*parts) -> bytes:
    return hashlib.sha256(b''.join(parts)).digest()


def block_trades(height: int, timestamp: int, spends: list, cache: dict) -> BlockTrades:
    """The fills and trades of one block. spends: the output of
    get_spends_for_trusted_block_with_conditions ({'coin_spend', 'conditions'})"""
    out = BlockTrades(height, timestamp)
    n = len(spends)
    groups = Groups(n)
    index_of = {}  # coin id -> spend index
    coins = []  # (coin id, puzzle hash, amount, parent id)
    infos = []
    for i, x in enumerate(spends):
        cs = x['coin_spend']
        coin_id = bytes(cs.coin.name())
        ph = bytes(cs.coin.puzzle_hash)
        index_of[coin_id] = i
        coins.append((coin_id, ph, cs.coin.amount, bytes(cs.coin.parent_coin_info)))
        info = cache.get(ph)
        if info is None:
            info = spend_info(bytes(cs.puzzle_reveal), ph)
            if len(cache) > PUZZLE_CACHE_SIZE:
                cache.clear()
            cache[ph] = info
        infos.append(info)

    created = []  # (coin id, puzzle hash, amount, spend index of the parent)
    made, asserted, messages = {}, [], {}
    for i, x in enumerate(spends):
        coin_id, ph, _, _ = coins[i]
        for op, args in x['conditions']:
            if op == CREATE_COIN:
                amount = int.from_bytes(args[1], 'big') if args[1] else 0
                child = bytes(Coin(coin_id, args[0], amount).name())
                created.append((child, bytes(args[0]), amount, i))
            elif op == CREATE_COIN_ANN:
                made[sha(coin_id, args[0])] = i
            elif op == CREATE_PUZZLE_ANN:
                made[sha(ph, args[0])] = i
            elif op in (ASSERT_COIN_ANN, ASSERT_PUZZLE_ANN):
                asserted.append((bytes(args[0]), i))
            elif op == ASSERT_CONCURRENT_SPEND:
                asserted.append((b'spend' + bytes(args[0]), i))
            elif op in (SEND_MESSAGE, RECEIVE_MESSAGE) and len(args) > 1 and len(args[1]) >= MESSAGE_MIN_BYTES:
                messages.setdefault(bytes(args[1]), []).append(i)
    for child, _, _, i in created:
        j = index_of.get(child)
        if j is not None:
            groups.join(i, j)
    for ann, i in asserted:
        if ann.startswith(b'spend'):
            j = index_of.get(ann[5:])
        else:
            j = made.get(ann)
        if j is not None:
            groups.join(i, j)
    for idx in messages.values():
        for j in idx[1:]:
            groups.join(idx[0], j)

    # what each group has: pools, NFTs, settlement payments
    pool_groups, nft_groups = {}, set()
    for i, info in enumerate(infos):
        g = groups.find(i)
        if info.pool:
            pool_groups.setdefault(g, set()).add(info.pool)
        if info.nft:
            nft_groups.add(g)
    out.nft_groups = len(nft_groups)

    # pools: the reserve coins of each pool and asset, in the order they follow each other. A
    # reserve is curried with the launcher id (TibetSwap) or the singleton struct hash (Forge)
    # the exceptions (an exploit: resources/prices/exceptions.json): their groups are left out
    exceptions = [e for e in EXCEPTIONS if e.start <= height < e.end]
    if exceptions:
        skipped = {g for g, ps in pool_groups.items()
                   if any(e.skips(height, venue, launcher) for e in exceptions for venue, launcher, _ in ps)}
        nft_groups |= skipped  # read as the NFT groups: no settlement payments, no sides
        pool_groups = {g: ps for g, ps in pool_groups.items() if g not in skipped}
    pools = {}
    for ps in pool_groups.values():
        for venue, launcher, struct_hash in ps:
            pools[launcher] = pools[struct_hash] = (venue, launcher)
    pool_actions, reserves = pool_trades(height, timestamp, pools, infos, coins, created, index_of) if pools else ([], [])
    out.trades += pool_actions
    out.pool_states = pool_states(height, timestamp, reserves, spends, infos, coins, cache)

    # offers: a side (a nonce) receives its notarized payments, and gives the settlement coins
    # made by the coins that assert the announcements of those payments
    asserters = {}
    linked = {}  # spend index -> the spends tied to it by ASSERT_CONCURRENT_SPEND
    tied = {}  # spend index -> the spends tied to it by an announcement or a concurrent spend, no settlement coin
    for ann, i in asserted:
        asserters.setdefault(ann, set()).add(i)
        if ann.startswith(b'spend'):
            j = index_of.get(ann[5:])
            if j is not None:
                linked.setdefault(i, set()).add(j)
                linked.setdefault(j, set()).add(i)
        else:
            j = made.get(ann)
        if j is not None and j != i and infos[i].settlement is None and infos[j].settlement is None:
            tied.setdefault(i, set()).add(j)
            tied.setdefault(j, set()).add(i)
    notarized_of = {}  # spend index of a settlement coin -> settlement_payments
    for i, info in enumerate(infos):
        if info.settlement is None or groups.find(i) in nft_groups:
            continue
        try:
            notarized_of[i] = settlement_payments(bytes(spends[i]['coin_spend'].solution), info.settlement,
                                                  info.revocable)
        except Exception as e:
            logging(debug_logger, "DEBUG", f"PRICE settlement {height}: {e}")
    # what a side gave: the amount of the settlement coins made by its coins (one coin can pay
    # several sides: the sum of its payments is not what its maker gave)
    settled = {}  # spend index -> [(asset, mojos)] of the settlement coins it made (spent here)
    maker_of = {}  # spend index of a settlement coin -> spend index of the coin that made it
    for child, _, amount, i in created:
        j = index_of.get(child)
        if j in notarized_of:
            maker_of[j] = i
            settled.setdefault(i, []).append((infos[j].settlement, amount))
    sides = {}  # (group, nonce) -> [received, givers, payers]
    for i, notarized in notarized_of.items():
        info = infos[i]
        g = groups.find(i)
        for nonce, np_hash, payments in notarized:
            side = sides.setdefault((g, nonce), [{}, set(), set()])
            for _, amount in payments:
                side[0][info.settlement] = side[0].get(info.settlement, 0) + amount
            side[1] |= asserters.get(sha(coins[i][1], np_hash), set())
            side[2].add(i)
    by_group = {}
    makers = {}  # group -> spend indexes that make settlement coins
    for j in settled:
        makers.setdefault(groups.find(j), []).append(j)
    sides_asserted = {}  # spend index -> how many sides' payments it asserts
    for _, givers, _ in sides.values():
        for j in givers:
            sides_asserted[j] = sides_asserted.get(j, 0) + 1
    resolved = {}  # (group, nonce) -> (received, gave, givers, payers)
    for (g, nonce), (received, givers, payers) in sides.items():
        found = side_coins(nonce, givers, makers.get(g, []), coins, linked, tied)
        if found is None:
            # not found: leave out the coins that assert other sides' payments too (a taker)
            found = {j for j in givers if sides_asserted[j] == 1} or givers
        givers = found
        gave = {}
        for j in givers:
            for asset, amount in settled.get(j, ()):
                gave[asset] = gave.get(asset, 0) + amount
        received = {a: v for a, v in received.items() if v}
        gave = {a: v for a, v in gave.items() if v}
        resolved[(g, nonce)] = (received, gave, givers, payers)
        out.fills.append((g, nonce, received, gave))
    is_pool = lambda j: j is not None and (infos[j].reserve or infos[j].pool)
    pool_nonces = {key for key, (_, _, givers, _) in resolved.items() if any(is_pool(j) for j in givers)}
    paid_nonces = {}  # spend index of a coin -> the nonces its settlement coins pay
    for j, i in maker_of.items():
        paid_nonces.setdefault(i, set()).update(nonce for nonce, _, _ in notarized_of[j])
    for (g, nonce), (received, gave, givers, payers) in resolved.items():
        if (g, nonce) in pool_nonces:
            continue
        # the side traded with a pool: a pool coin made a settlement coin that pays it, or its
        # settlement coins pay the pool (only then can it be the pool's user, see offer_sides)
        with_pool = (any(is_pool(maker_of.get(j)) for j in payers)
                     or any((g, n) in pool_nonces for j in givers for n in paid_nonces.get(j, ())))
        by_group.setdefault(g, []).append((received, gave, with_pool))
    for g, group_sides in by_group.items():
        for received, gave in offer_sides(group_sides, pool_actions):
            flows = dict(received)
            for a, v in gave.items():
                flows[a] = flows.get(a, 0) - v
            kind = 'trade' if len(received) == 1 and len(gave) == 1 and set(received) != set(gave) else 'legs'
            out.trades.append(trade(height, timestamp, 'offer', kind, flows, group=g))
    # the singletons that are no pool, spent in a group with an offer: a pool of a new version
    # (not in POOL_LAYERS) would be one of them, and its trades would be missing
    offer_groups = {groups.find(i) for i in notarized_of}
    seen = set()
    for i, info in enumerate(infos):
        g = groups.find(i)
        if info.singleton and g in offer_groups and (g, info.singleton) not in seen:
            seen.add((g, info.singleton))
            out.singletons[info.singleton] = out.singletons.get(info.singleton, 0) + 1
    return out


def pool_states(height, timestamp, reserves: list, spends, infos, coins, cache: dict) -> list:
    """The state of each pool after the block: its reserves, the weights of its assets, exact or
    not. TibetSwap: the reserve coins hold the reserves (weights 1). Forge: the reserve coins hold
    the reserves and the fees owed; the fees owed before the block (curried in the pool's first
    spend of the block) are taken off, so a state is approximate; the asset ids and weights are
    in the PoolConfig of its leaves (read from a spend's solution, kept in cache)"""
    out = []
    for venue, launcher, last in reserves:
        state = dict(height=height, timestamp=timestamp, venue=venue, pool=launcher, reserves=dict(last),
                     weights={a: 1 for a in last}, exact=venue == 'tibet')
        if venue == 'forge':
            own = [i for i, info in enumerate(infos) if info.pool and info.pool[1] == launcher]
            ids = {coins[i][0] for i in own}
            first = [i for i in own if coins[i][3] not in ids]  # its parent is not spent here
            config = cache.get(('forge config', launcher))
            if config is None:
                for i in own:
                    config = forge_config(Program.from_bytes(bytes(spends[i]['coin_spend'].solution)))
                    if config:
                        cache[('forge config', launcher)] = config
                        break
            if config:
                assets, weights, _ = config
                state['weights'] = dict(zip(assets, weights))
                before = infos[first[0]].pool_state if first else None
                if before and len(before[0]) == len(assets):
                    for k, asset in enumerate(assets):
                        if asset in state['reserves']:
                            state['reserves'][asset] -= before[1][k] + before[2][k]
        out.append(state)
    return out


def spot_price(state: dict, asset: str, quote: str = XCH):
    """The price of one coin of asset in quote of a pool state (TibetSwap: constant product;
    Forge: (R_quote / w_quote) / (R_asset / w_asset), forge_v15_driver.spot_price). None when the
    pool does not have both"""
    r, w = state['reserves'], state['weights']
    if not r.get(asset) or not r.get(quote) or not w.get(asset) or not w.get(quote):
        return None
    return (units(quote, r[quote]) / w[quote]) / (units(asset, r[asset]) / w[asset])


def reserve_chain(spent: list, created: list, coins: list, index_of: dict, new_ids: set = frozenset()) -> list:
    """The amounts of the reserve coins of one pool and asset, in order: the first spent, then
    each new one. spent: [spend index]; created: [(coin id, amount, parent spend index)]. A new
    reserve coin follows the reserve coin found among its parents (TibetSwap: through a settlement
    coin). Where coins branch (a dust coin with the same puzzle hash), the biggest is followed"""
    reserve_ids = {coins[i][0] for i in spent}
    after = {}  # coin id -> [(amount, coin id)] of the reserve coins made from it
    for coin_id, amount, i in created:
        j, depth = i, 0
        while j is not None and depth < RESERVE_PARENT_DEPTH:
            if coins[j][0] in reserve_ids:
                after.setdefault(coins[j][0], []).append((amount, coin_id))
                break
            j = index_of.get(coins[j][3])
            depth += 1
    made = {c for v in after.values() for _, c in v}
    roots = [i for i in spent if coins[i][0] not in made]
    if not roots:
        return []
    # a reserve coin made in this block by someone else (XCH sent to the reserve address and
    # spent at once: 261,315 XCH at 9,195,157) is not where the pool starts: the coins that were
    # there before the block are
    before = [i for i in roots if coins[i][0] not in new_ids] or roots
    start = max(before, key=lambda i: coins[i][2])
    chain = [coins[start][2]]
    coin_id = coins[start][0]
    while coin_id in after:
        amount, coin_id = max(after[coin_id])
        chain.append(amount)
    return chain


EXCEPTIONS_FILE = 'resources/prices/exceptions.json'


@dataclass
class PriceException:
    """Heights [start, end) where the groups with a pool of venue (one of pools; empty: any)
    are not read: an exploit, an event that is not trading (resources/prices/exceptions.json)"""
    name: str
    venue: str
    start: int
    end: int
    pools: frozenset = frozenset()

    def skips(self, height: int, venue: str, launcher: str) -> bool:
        return (self.start <= height < self.end and venue == self.venue
                and (not self.pools or launcher in self.pools))


def load_exceptions(path=EXCEPTIONS_FILE) -> list:
    try:
        with open(path) as f:
            entries = json.load(f)['exceptions']
    except FileNotFoundError:
        return []
    return [PriceException(e['name'], e['venue'], int(e['start']), int(e['end']),
                           frozenset(p.lower().removeprefix('0x') for p in e.get('pools') or ()))
            for e in entries]


EXCEPTIONS = load_exceptions()
POOL_PRODUCT_JUMP = 1.5  # a TibetSwap swap changes the product of its reserves by its fee only


def product_kept(before: dict, after: dict) -> bool:
    """A swap of a constant product pool (TibetSwap): the product of the reserves stays about the
    same (it grows by the fee). False when it changes more than POOL_PRODUCT_JUMP times"""
    if len(before) != 2 or set(before) != set(after) or not all(before.values()) or not all(after.values()):
        return True
    a, b = before.values()
    c, d = (after[k] for k in before)
    ratio = (c * d) / (a * b)
    return 1 / POOL_PRODUCT_JUMP <= ratio <= POOL_PRODUCT_JUMP


def pool_trades(height, timestamp, pools: dict, infos, coins, created, index_of) -> tuple:
    """(actions, reserves) of the pools spent in a block (pools: launcher id or singleton struct
    hash -> (venue, launcher id)). reserves: [(venue, launcher id, {asset: the amount of its last
    reserve coin})]"""
    reserve_ph = {}  # (launcher, asset) -> puzzle hash
    spent = {}
    for i, info in enumerate(infos):
        if info.reserve and info.reserve[0] in pools:
            key = (pools[info.reserve[0]][1], info.reserve[1])
            reserve_ph[key] = coins[i][1]
            spent.setdefault(key, []).append(i)
    by_ph = {ph: key for key, ph in reserve_ph.items()}
    new_ids = {coin_id for coin_id, _, _, _ in created}  # the coins made in this block
    made = {}
    for coin_id, ph, amount, i in created:
        key = by_ph.get(ph)
        if key:
            made.setdefault(key, []).append((coin_id, amount, i))
    out, reserves = [], []
    for venue, launcher in set(pools.values()):
        steps, last, chains = {}, {}, {}
        for (l, asset), idx in spent.items():
            if l != launcher:
                continue
            chain = reserve_chain(idx, made.get((l, asset), []), coins, index_of, new_ids)
            chains[asset] = chain
            steps[asset] = [b - a for a, b in zip(chain, chain[1:])]
            if chain:
                last[asset] = chain[-1]
        if not steps:
            continue
        counts = {len(v) for v in steps.values()}
        if len(counts) == 1:  # each asset moved at each action: one trade an action
            n = counts.pop()
            actions = [({a: v[k] for a, v in steps.items() if v[k]}, {a: c[k] for a, c in chains.items()},
                        {a: c[k + 1] for a, c in chains.items()}) for k in range(n)]
            aggregated = False
        else:  # the assets moved a different number of times: the block as one action
            actions = [({a: sum(v) for a, v in steps.items() if sum(v)}, {a: c[0] for a, c in chains.items() if c},
                        {a: c[-1] for a, c in chains.items() if c})]
            aggregated = True
        broken = False
        for flows, before, after in actions:
            if not flows:
                continue
            ins = [a for a, v in flows.items() if v > 0]
            outs = [a for a, v in flows.items() if v < 0]
            kind = 'swap' if len(ins) == 1 and len(outs) == 1 else 'liquidity'
            if kind == 'swap' and venue == 'tibet' and not product_kept(before, after):
                kind, broken = 'other', True  # not a swap of a constant product pool (9,195,157)
            t = trade(height, timestamp, venue, kind, flows, pool=launcher)
            t['aggregated'] = aggregated
            out.append(t)
        if not broken:
            reserves.append((venue, launcher, last))
    return out, reserves


def read_block(node_conn, blob: bytes, ref_cache: dict):
    """(timestamp, spends with conditions) of a block of the node DB, (None, []) without
    transactions (as SCAN.block_spends)"""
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
    try:
        spends = get_spends_for_trusted_block_with_conditions(DEFAULT_CONSTANTS, generator, refs, 0)
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as e:  # a Rust panic is a BaseException (9,291,876: "invalid SerializedProgram: OutOfMemory")
        logging(debug_logger, "DEBUG", f"PRICE block read spend by spend: {type(e).__name__} {e}")
        spends = spends_one_by_one(generator, refs)
    return block.foliage_transaction_block.timestamp, spends


SPEND_MAX_COST = 11_000_000_000  # a block's cost limit: the most one spend can cost


def spends_one_by_one(generator, refs) -> list:
    """The spends of a block with their conditions, as get_spends_for_trusted_block_with_conditions
    gives them ({'coin_spend', 'conditions': [(opcode, [atoms])]}), each puzzle run alone: for a
    block that reader can not read. A spend that does not run is left out"""
    out = []
    for cs in get_spends_for_trusted_block(DEFAULT_CONSTANTS, generator, refs, 0)['block_spends']:
        try:
            _, result = Program.from_bytes(bytes(cs.puzzle_reveal)).run_with_cost(
                SPEND_MAX_COST, Program.from_bytes(bytes(cs.solution)))
            conditions = [(c.first().as_int(), [a.as_atom() for a in c.rest().as_iter() if a.atom is not None])
                          for c in result.as_iter()]
        except (KeyboardInterrupt, SystemExit):
            raise
        except BaseException as e:
            logging(debug_logger, "DEBUG", f"PRICE spend {bytes(cs.coin.name()).hex()} not run: {e}")
            continue
        out.append({'coin_spend': cs, 'conditions': conditions})
    return out


def scan_heights(args) -> dict:
    """What the heights [start, end) have: fills (height, group, nonce, {asset: received},
    {asset: gave}), trades, pool_states, singletons [(height, fingerprint, groups)], stats"""
    start, end = args
    node_conn = SCAN.node_connection()
    cache, ref_cache = {}, {}
    out = dict(start=start, end=end, fills=[], trades=[], pool_states=[], singletons=[],
               stats={'blocks': 0, 'errors': 0, 'nft_groups': 0})
    stats = out['stats']
    try:
        rows = node_conn.execute("SELECT height, block FROM full_blocks WHERE in_main_chain = 1 "
                                 "AND height >= ? AND height < ? ORDER BY height", (start, end))
        for height, blob in rows:
            try:
                timestamp, spends = read_block(node_conn, blob, ref_cache)
                if timestamp is None:
                    continue
                bt = block_trades(height, timestamp, spends, cache)
            except (KeyboardInterrupt, SystemExit):
                raise
            except BaseException as e:  # also a Rust panic (a segfault: scan_isolated)
                stats['errors'] += 1
                logging(debug_logger, "DEBUG", f"PRICE block {height} not read: {e}")
                continue
            stats['blocks'] += 1
            stats['nft_groups'] += bt.nft_groups
            out['fills'] += [(height, g, nonce, received, gave) for g, nonce, received, gave in bt.fills]
            out['trades'] += bt.trades
            out['pool_states'] += bt.pool_states
            out['singletons'] += [(height, fp, n) for fp, n in bt.singletons.items()]
    finally:
        node_conn.close()
    return out


def merge_parts(start: int, end: int, parts: list) -> dict:
    """The results of scan_heights of consecutive ranges as one result of [start, end)"""
    out = dict(start=start, end=end, fills=[], trades=[], pool_states=[], singletons=[],
               stats={'blocks': 0, 'errors': 0, 'nft_groups': 0})
    for part in sorted(parts, key=lambda p: p['start']):
        for key in ('fills', 'trades', 'pool_states', 'singletons'):
            out[key] += part[key]
        for key in out['stats']:
            out['stats'][key] += part['stats'][key]
    return out


def scan_isolated(chunk: tuple, fn=None) -> dict:
    """fn (scan_heights) of the heights [start, end) in a process of its own. A worker that dies
    (a segfault, killed by the OS) breaks only its chunk, and the scan does not wait for it
    forever, as a shared pool did: the chunk is split in halves, each read again, down to one
    height, which is a block not read (errors). A Rust panic does not get here: scan_heights
    catches it (a BaseException)"""
    fn = fn or scan_heights
    start, end = chunk
    try:
        with ProcessPoolExecutor(1, mp_context=mp.get_context('spawn')) as ex:
            return ex.submit(fn, chunk).result()
    except BrokenProcessPool:
        logging(debug_logger, "DEBUG", f"PRICE worker died on heights {start:,}-{end - 1:,}")
        if end - start <= 1:
            out = merge_parts(start, end, [])
            out['stats']['errors'] = 1
            return out
        mid = (start + end) // 2
        return merge_parts(start, end, [scan_isolated((start, mid), fn), scan_isolated((mid, end), fn)])


def scan_parts(chunks: list, workers: int, fn=None):
    """The results of the chunks [(start, end)] as they end, `workers` at a time, each chunk in
    its own process (scan_isolated)"""
    with ThreadPoolExecutor(workers) as pool:
        for future in as_completed([pool.submit(scan_isolated, c, fn) for c in chunks]):
            yield future.result()


def scan_range(start: int, end: int, workers: int = 8, chunk: int = 2_000, progress=None) -> dict:
    """scan_heights of [start, end) in chunks, on `workers` processes, joined in one result"""
    chunks = [(h, min(h + chunk, end)) for h in range(start, end, chunk)]
    parts = []
    for k, part in enumerate(scan_parts(chunks, workers)):
        parts.append(part)
        if progress:
            progress(k + 1, len(chunks))
    return merge_parts(start, end, parts)


# ---- the trades DB (CONF.DB_PRICES): what the screens and the candle graph read ----
# trades: one a trade of two assets, base and quote (XCH is always the quote; between two CATs
# the lower asset id), amounts in mojos, side 'buy' / 'sell' (the base, bought or sold from a
# pool) or NULL (an offer: who took it is not known). actions: the pool liquidity and the trades
# of more than two assets, flows as JSON, no price. pool_states: the reserves of a pool after a
# block, a row an asset. singletons: the singletons that are no pool spent with an offer (a pool
# of a new version would be one). scanned: the height ranges read by the full scan (and by
# scan_to_db); scan_state: the full scan job and the live scanner.

def connect(db_path=None):
    conn = sqlite3.connect(db_path or CONF.DB_PRICES, timeout=CONF.SQL_TIMEOUT)
    conn.execute("PRAGMA busy_timeout = 60000")  # the full scan process and the live scanner both write
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS trades (height INTEGER, timestamp INTEGER, venue TEXT, pool TEXT,
            base TEXT, quote TEXT, base_amount INTEGER, quote_amount INTEGER, side TEXT);
        CREATE INDEX IF NOT EXISTS trades_pair ON trades (base, quote, timestamp);
        CREATE INDEX IF NOT EXISTS trades_height ON trades (height);
        CREATE INDEX IF NOT EXISTS trades_time ON trades (timestamp);
        CREATE TABLE IF NOT EXISTS actions (height INTEGER, timestamp INTEGER, venue TEXT, kind TEXT,
            pool TEXT, flows TEXT);
        CREATE INDEX IF NOT EXISTS actions_height ON actions (height);
        CREATE TABLE IF NOT EXISTS pool_states (height INTEGER, timestamp INTEGER, venue TEXT, pool TEXT,
            asset TEXT, reserve INTEGER, weight INTEGER, exact INTEGER);
        CREATE INDEX IF NOT EXISTS pool_states_pool ON pool_states (pool, height);
        CREATE INDEX IF NOT EXISTS pool_states_asset ON pool_states (asset, height);
        CREATE INDEX IF NOT EXISTS pool_states_height ON pool_states (height);
        CREATE TABLE IF NOT EXISTS singletons (height INTEGER, fingerprint TEXT, groups INTEGER);
        CREATE INDEX IF NOT EXISTS singletons_height ON singletons (height);
        CREATE TABLE IF NOT EXISTS scanned (start INTEGER, end INTEGER, scanned_at INTEGER,
            blocks INTEGER, errors INTEGER);
        CREATE TABLE IF NOT EXISTS scan_state (job TEXT PRIMARY KEY, start INTEGER, end INTEGER,
            updated_at REAL, info TEXT);
    """)
    return conn


HEIGHT_TABLES = ('trades', 'actions', 'pool_states', 'singletons')  # rows by height: replaced when a range is scanned again


def trade_row(t: dict):
    """The trades row of a trade of block_trades, None when it is not a trade of two assets"""
    flows = t['flows']
    if t['kind'] not in ('trade', 'swap') or len(flows) != 2:
        return None
    quote = XCH if XCH in flows else min(flows)
    base = next(a for a in flows if a != quote)
    if not flows[base] or not flows[quote] or (flows[base] > 0) == (flows[quote] > 0):
        return None
    side = None
    if t['venue'] != 'offer':  # the flows of a pool: what the pool received
        side = 'buy' if flows[base] < 0 else 'sell'
    return (t['height'], t['timestamp'], t['venue'], t['pool'], base, quote, abs(flows[base]),
            abs(flows[quote]), side)


def save(conn, result: dict, scanned: bool = True) -> tuple:
    """The rows of a scan_heights / scan_range result, in place of what the DB had for its
    heights [start, end). scanned: write the range in scanned (the full scan; the live scanner
    keeps its range in scan_state). Returns (trades, actions)"""
    start, end = result['start'], result['end']
    trades, stats = result['trades'], result['stats']
    rows = [r for r in map(trade_row, trades) if r]
    actions = [(t['height'], t['timestamp'], t['venue'], t['kind'], t['pool'], json.dumps(t['flows']))
               for t in trades if trade_row(t) is None]
    states = [(s['height'], s['timestamp'], s['venue'], s['pool'], asset, reserve, s['weights'].get(asset),
               int(s['exact'])) for s in result['pool_states'] for asset, reserve in s['reserves'].items()]
    with conn:
        for table in HEIGHT_TABLES:
            conn.execute(f"DELETE FROM {table} WHERE height >= ? AND height < ?", (start, end))
        conn.executemany("INSERT INTO trades VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        conn.executemany("INSERT INTO actions VALUES (?, ?, ?, ?, ?, ?)", actions)
        conn.executemany("INSERT INTO pool_states VALUES (?, ?, ?, ?, ?, ?, ?, ?)", states)
        conn.executemany("INSERT INTO singletons VALUES (?, ?, ?)", result['singletons'])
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
                         (start, end, int(time.time()), stats.get('blocks', 0), stats.get('errors', 0)))
    return len(rows), len(actions)


def scan_chunks_to_db(chunks: list, workers: int = 8, db_path=None, progress=None) -> dict:
    """Scan the height ranges [(start, end)] on `workers` processes and save each one as it is
    read (an interrupted scan keeps the ranges done). progress(k, n, part) after each one.
    Returns the stats with the trades and actions saved"""
    total = {'blocks': 0, 'errors': 0, 'nft_groups': 0, 'trades': 0, 'actions': 0}
    conn = connect(db_path)
    try:
        for k, part in enumerate(scan_parts(chunks, workers)):
            trades, actions = save(conn, part)
            for key in ('blocks', 'errors', 'nft_groups'):
                total[key] += part['stats'][key]
            total['trades'] += trades
            total['actions'] += actions
            if progress:
                progress(k + 1, len(chunks), part)
    finally:
        conn.close()
    return total


def scan_to_db(start: int, end: int, workers: int = 8, db_path=None, progress=None, chunk: int = 2_000) -> dict:
    """Scan the heights [start, end) and save them, chunk by chunk"""
    return scan_chunks_to_db([(h, min(h + chunk, end)) for h in range(start, end, chunk)], workers, db_path, progress)


def scan_state(conn) -> dict:
    """job -> {start, end, updated_at, info} of scan_state"""
    return {job: dict(start=s, end=e, updated_at=at, info=json.loads(info or '{}'))
            for job, s, e, at, info in conn.execute("SELECT job, start, end, updated_at, info FROM scan_state")}


def set_scan_state(conn, job: str, start: int, end: int, info: dict = None):
    with conn:
        conn.execute("INSERT OR REPLACE INTO scan_state VALUES (?, ?, ?, ?, ?)",
                     (job, start, end, time.time(), json.dumps(info or {})))


def merged_ranges(ranges: list) -> list:
    out = []
    for s, e in sorted(ranges):
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [tuple(r) for r in out]


def coverage(conn, tip: int) -> dict:
    """The heights [FIRST_HEIGHT, tip] read: by the full scan (scanned) and the live scanner
    (scan_state 'live': [start, end)). covered heights, the gaps, the blocks read with an error"""
    ranges = conn.execute("SELECT start, end FROM scanned").fetchall()
    errors = conn.execute("SELECT COALESCE(SUM(errors), 0) FROM scanned").fetchone()[0]
    live = scan_state(conn).get(LIVE_JOB)
    if live and live['end'] > live['start']:
        ranges.append((live['start'], live['end']))
    covered, gaps, at = 0, [], FIRST_HEIGHT
    for s, e in merged_ranges(ranges):
        s, e = max(s, at), min(e, tip + 1)
        if s > at:
            gaps.append((at, s))
        if e > s:
            covered += e - s
            at = e
    if at <= tip:
        gaps.append((at, tip + 1))
    return dict(tip=tip, first=FIRST_HEIGHT, heights=tip + 1 - FIRST_HEIGHT, covered=covered, gaps=gaps,
                errors=errors, live=live)


def db_counts(conn) -> dict:
    """The rows of the price DB: trades, actions, pool states, the time of the last trade"""
    trades, last = conn.execute("SELECT COUNT(*), MAX(timestamp) FROM trades").fetchone()
    return dict(trades=trades, last_trade=last,
                actions=conn.execute("SELECT COUNT(*) FROM actions").fetchone()[0],
                pools=conn.execute("SELECT COUNT(DISTINCT pool) FROM pool_states").fetchone()[0])


def singleton_counts(conn, limit: int = 20) -> list:
    """[(fingerprint, groups, last height)] of the singletons that are no pool spent with an
    offer, the most seen first"""
    return conn.execute("SELECT fingerprint, SUM(groups), MAX(height) FROM singletons GROUP BY fingerprint "
                        "ORDER BY SUM(groups) DESC LIMIT ?", (limit,)).fetchall()


# ---- the full scan: a separate process (the price_scan job of LAUNCHtiller) ----

FULL_JOB, LIVE_JOB = 'full', 'live'
RESET_JOB = 'reset'  # its updated_at: when a fresh full scan deleted everything (the live scanner of any process stops)
FULL_CHUNK = 2_000  # heights a chunk of the full scan: saved together
FULL_LOG = Path('logs') / 'price_scan.log'


def full_scan(end: int, workers: int, chunk: int = FULL_CHUNK, db_path=None, log=print):
    """The full scan job: the gaps of [FIRST_HEIGHT, end) in chunks, each saved as it is read
    (resumable: what is in scanned is not read again)"""
    conn = connect(db_path)
    try:
        todo = [(s, min(s + chunk, e)) for s, e in coverage(conn, end - 1)['gaps'] for s in range(s, e, chunk)]
    finally:
        conn.close()
    log(f"{len(todo)} chunks to scan, heights {FIRST_HEIGHT:,}..{end:,}, {workers} workers")
    t0 = time.time()

    def progress(k, n, part):
        elapsed = time.time() - t0
        log(f"[{k}/{n}] {part['start']:,}-{part['end']:,}: {part['stats']['blocks']} tx blocks, "
            f"{len(part['trades'])} trades, {part['stats']['errors']} errors | elapsed {elapsed / 60:.0f} min, "
            f"eta {elapsed / k * (n - k) / 60:.0f} min")

    total = scan_chunks_to_db(todo, workers, db_path, progress)
    log(f"done: {total}")


class FullScanJob:
    """Start, stop and follow the full scan process (as SCAN.FullScanJob for the puzzles): it
    survives a restart of roto and is resumed from what scanned has"""

    def __init__(self, db_path=None):
        self.db_path = db_path
        self.message = None

    def state(self) -> dict:
        """end, pid, running, info, eta (s) of the full scan"""
        conn = connect(self.db_path)
        try:
            full = scan_state(conn).get(FULL_JOB)
            out = dict(end=None, pid=None, running=False, info={}, eta=None)
            if full is None:
                return out
            info = full['info']
            out.update(end=full['end'], pid=info.get('pid'), info=info, running=SCAN.process_alive(info.get('pid')))
            if out['running']:
                started, covered_at_start = info.get('started_at') or 0, info.get('covered_at_start') or 0
                cov = coverage(conn, full['end'] - 1)
                done = cov['covered'] - covered_at_start
                if done > 0:
                    out['eta'] = (time.time() - started) / done * (cov['heights'] - cov['covered'])
            return out
        finally:
            conn.close()

    def start(self, fresh: bool, workers: int):
        """Start the full scan process, up to the tip; fresh: delete what the DB has and scan
        everything again (after a change of how the blocks are read)"""
        tip = SCAN.chain_tip()
        conn = connect(self.db_path)
        try:
            if fresh:
                with LIVE_SCANNER.lock:  # the live scanner must not write its old range back
                    LIVE_SCANNER.generation += 1
                    with conn:
                        for table in HEIGHT_TABLES + ('scanned', 'scan_state'):
                            conn.execute(f"DELETE FROM {table}")
                        # the same for a live scanner in another process (the service)
                        conn.execute("INSERT INTO scan_state VALUES (?, NULL, NULL, ?, '{}')",
                                     (RESET_JOB, time.time()))
            covered = coverage(conn, tip)['covered']
            FULL_LOG.parent.mkdir(parents=True, exist_ok=True)
            process = subprocess.Popen([sys.executable, '-m', 'src.LAUNCHtiller', 'price_scan',
                                        str(self.db_path or CONF.DB_PRICES), '--to', str(tip + 1),
                                        '--workers', str(workers), '--chunk', str(FULL_CHUNK)],
                                       stdout=open(FULL_LOG, 'a'), stderr=subprocess.STDOUT,
                                       start_new_session=True, cwd=os.getcwd())
            set_scan_state(conn, FULL_JOB, FIRST_HEIGHT, tip + 1,
                           dict(pid=process.pid, workers=workers, chunk=FULL_CHUNK, started_at=time.time(),
                                covered_at_start=covered))
        finally:
            conn.close()
        self.message = f"price scan started: heights {FIRST_HEIGHT:,}-{tip:,}, {workers} workers"

    def stop(self):
        pid = self.state()['pid']
        if SCAN.process_alive(pid):
            os.killpg(pid, signal.SIGTERM)  # the workers are in its process group
            self.message = "price scan stopped: resume it to scan what is left"


# ---- the live scanner: the new blocks, in a thread of roto ----

LIVE_BATCH = 500  # heights scanned and saved together while catching up
REORG_HEIGHTS = 32  # read again at each new tip: a reorg replaces them
LIVE_CATCH_UP = 50_000  # the first start goes on from the full scan's end when it is this near the tip


class LiveScanner:
    """Follow the tip: every delay, scan from the last height read to the tip, the last
    REORG_HEIGHTS heights again when the tip moved (save replaces what they had). The first
    time it starts at the tip (the full scan takes what is before); after a stop it goes on from
    where it was, so a gap is filled"""

    def __init__(self, delay: float, db_path=None):
        self.delay = delay
        self.db_path = db_path
        self.status = 'waiting'
        self.tip = None
        self.thread = None
        self.wake = threading.Event()
        self.lock = threading.Lock()  # a fresh full scan deletes everything: not while a batch is saved
        self.generation = 0  # changed by a fresh full scan: a scan going on stops
        self.owner_lock = UTILS.OwnerLock('price_live_scan')  # EXPLORING: services (internal/services.md)

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self.run, daemon=True, name='price live scanner')
            self.thread.start()

    def run(self):
        while True:
            try:
                self.scan()
            except Exception as e:
                self.status = f'error: {e}'
                logging(debug_logger, "DEBUG", f"PRICE LIVE SCAN error: {e}")
            self.wake.wait(self.delay)
            self.wake.clear()

    def scan(self):
        if not self.owner_lock.take():
            self.status = f'scanned by {self.owner_lock.owner_status()}'
            return
        tip = SCAN.chain_tip()
        generation = self.generation
        conn = connect(self.db_path)
        try:
            states = scan_state(conn)
            live, reset = states.get(LIVE_JOB), states.get(RESET_JOB)
            if live is None:
                # the first time: from the tip, or from where the full scan ended when it is near
                start = max(tip - REORG_HEIGHTS, FIRST_HEIGHT)
                last_scanned = conn.execute("SELECT MAX(end) FROM scanned").fetchone()[0]
                if last_scanned and tip - LIVE_CATCH_UP < last_scanned < start:
                    start = last_scanned
                live = dict(start=start, end=start)
            if tip == self.tip and live['end'] > tip:
                self.status = f'up to date at {tip:,}'
                return
            height = max(live['start'], min(live['end'], tip + 1) - REORG_HEIGHTS)
            while height <= tip:
                end = min(height + LIVE_BATCH, tip + 1)
                self.status = f'scanning blocks {height:,}-{end - 1:,} of {tip:,}'
                part = scan_heights((height, end))
                with self.lock:
                    if self.generation != generation or scan_state(conn).get(RESET_JOB) != reset:
                        return  # a fresh full scan deleted everything: start again from the tip
                    events = live_events(conn, part, tip)
                    save(conn, part, scanned=False)
                    set_scan_state(conn, LIVE_JOB, live['start'], max(end, live['end']))
                WDB.add_events(events)
                height = end
            self.tip = tip
            self.status = f'up to date at {tip:,}'
        finally:
            conn.close()


def trade_event(row) -> tuple:
    """(height, data) of the event of a trades row"""
    height, timestamp, venue, pool, base, quote, base_amount, quote_amount, side = row
    return height, dict(timestamp=timestamp, venue=venue, pool=pool, base=base, quote=quote,
                        base_amount=base_amount, quote_amount=quote_amount, side=side)


def live_events(conn, part: dict, tip: int) -> list:
    """The events of a live scan result, before it is saved (EXPLORING: services,
    internal/services.md): its trades that the DB does not have yet, the ones it had that are gone
    (reverted). Only the last CONF.EVENT_HEIGHTS heights: a scanner that catches up after a long
    stop does not send the old trades as news (a node that brings many blocks at once still does)"""
    near = max(part['start'], tip - CONF.EVENT_HEIGHTS + 1)
    if part['end'] <= near:
        return []
    old = conn.execute("SELECT height, timestamp, venue, pool, base, quote, base_amount, quote_amount, side "
                       "FROM trades WHERE height >= ? AND height < ?", (near, part['end'])).fetchall()
    new = [r for r in map(trade_row, part['trades']) if r and r[0] >= near]
    return WDB.row_events('trade', old, new, trade_event)


FULL_SCAN = FullScanJob()
LIVE_SCANNER = LiveScanner(CONF.PUZZLE_SCAN_CHAIN_DELAY)


def units(asset: str, mojos: int) -> float:
    return mojos / (XCH_MOJOS if asset == XCH else CAT_MOJOS)


def load_trades(base: str, quote: str = XCH, since: int = None, until: int = None, db_path=None) -> list:
    """The trades of base in quote as CANDLE.Trade (amounts in coins, price in quote for one base,
    with the venue and the height), oldest first; a pair saved the other way round is turned"""
    import src.CANDLEtiller as CANDLE  # the graph module (curses): only when trades are loaded
    base, quote = base.lower().removeprefix('0x'), quote.lower().removeprefix('0x')
    since, until = since or 0, until or 2 ** 62
    conn = connect(db_path)
    try:
        rows = conn.execute("SELECT timestamp, base, base_amount, quote_amount, side, venue, height FROM trades "
                            "WHERE ((base = ? AND quote = ?) OR (base = ? AND quote = ?)) "
                            "AND timestamp >= ? AND timestamp < ? ORDER BY timestamp, height",
                            (base, quote, quote, base, since, until)).fetchall()
    finally:
        conn.close()
    out = []
    for ts, row_base, base_mojos, quote_mojos, side, venue, height in rows:
        if row_base != base:  # saved as quote / base
            base_mojos, quote_mojos = quote_mojos, base_mojos
            side = {'buy': 'sell', 'sell': 'buy'}.get(side)
        b, q = units(base, base_mojos), units(quote, quote_mojos)
        out.append(CANDLE.Trade(ts, q / b, b, q, side, venue, height))
    return out


def load_pair_stats(db_path=None) -> dict:
    """(base, quote) -> (trades, timestamp of the last trade) of the distinct trade pairs in the
    price DB, in the orientation used by load_trades: XCH is the quote; between two CATs the
    lower asset id is the base"""
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT base, quote, COUNT(*), MAX(timestamp) FROM trades "
            "WHERE base IS NOT NULL AND quote IS NOT NULL GROUP BY base, quote"
        ).fetchall()
    finally:
        conn.close()

    stats = {}
    for base, quote, count, last in rows:
        base, quote = base.lower(), quote.lower()
        if base == quote:
            continue
        if base == XCH or (quote != XCH and quote < base):
            base, quote = quote, base
        old_count, old_last = stats.get((base, quote), (0, None))
        stats[(base, quote)] = (old_count + count, max(t for t in (old_last, last) if t is not None)
                                if old_last is not None or last is not None else None)
    return stats


def load_pairs(db_path=None) -> list:
    """The distinct trade pairs in the price DB, sorted (see load_pair_stats)"""
    return sorted(load_pair_stats(db_path))


MIN_PRICE_XCH = 0.01  # a trade worth less does not set a price (candles, last price): dust, test swaps
DAY_SECONDS = 86_400
# same outlier rule as CANDLE.mark_off_scale: a tiny trade far from the median of its neighbors is skipped
OFF_SCALE_WINDOW = 21
OFF_SCALE_MIN_NEIGHBORS = 4
OFF_SCALE_FACTOR = 3.0
OFF_SCALE_SHARE = 0.10


def last_priced_trade(trades_desc: list):
    """The newest trade that is not an off-scale outlier (as CANDLE.mark_off_scale).
    trades_desc: [(timestamp, venue, base_units, quote_units)] newest first.
    Returns (timestamp, venue, price) or None"""
    pts = [(ts, venue, b, q, q / b) for ts, venue, b, q in trades_desc if b > 0 and q > 0]
    if not pts:
        return None
    if len(pts) <= OFF_SCALE_MIN_NEIGHBORS:
        return pts[0][0], pts[0][1], pts[0][4]
    for k, t in enumerate(pts):
        near = pts[:k] + pts[k + 1:]
        ref = statistics.median(x[4] for x in near)
        if ref <= 0 or ref / OFF_SCALE_FACTOR <= t[4] <= ref * OFF_SCALE_FACTOR:
            return t[0], t[1], t[4]
        worth = min(t[2] * ref, t[3])
        if worth > OFF_SCALE_SHARE * (sum(x[3] for x in near) + worth):
            return t[0], t[1], t[4]
    return pts[0][0], pts[0][1], pts[0][4]


def cat_prices(now: float = None, db_path=None) -> dict:
    """asset -> {price, venue, timestamp (of the last non-outlier trade in XCH worth MIN_PRICE_XCH or more),
    volume (XCH in the last 24 h), trades (in the last 24 h), volume_30d_xch, trades_30d_xch
    (XCH trading in the last 30 days), volume_30d_cat, volume_30d_cat_asset, trades_30d_cat
    (the most traded non-XCH pair in the last 30 days), cat_trades (all the trades against
    another CAT, not XCH), partners ({the other CAT: its trades}, the most first)}"""
    now = now or time.time()
    min_mojos = int(MIN_PRICE_XCH * XCH_MOJOS)
    out = {}
    conn = connect(db_path)
    try:
        # by the index (base, quote, timestamp): from one CAT to the next, and for each its last
        # OFF_SCALE_WINDOW trades worth enough (skipping tiny outlier spikes). Of two trades of the
        # same second, the last written
        bases = [r[0] for r in conn.execute(
            "WITH RECURSIVE bases (base) AS (SELECT MIN(base) FROM trades UNION ALL "
            "SELECT (SELECT MIN(base) FROM trades WHERE base > bases.base) FROM bases WHERE bases.base IS NOT NULL) "
            "SELECT base FROM bases WHERE base IS NOT NULL")]
        for base in bases:
            rows = conn.execute(
                "SELECT timestamp, venue, base_amount, quote_amount FROM trades "
                "WHERE base = ? AND quote = ? AND quote_amount >= ? "
                "ORDER BY timestamp DESC, rowid DESC LIMIT ?",
                (base, XCH, min_mojos, OFF_SCALE_WINDOW)).fetchall()
            picked = last_priced_trade([(ts, venue, units(base, bm), units(XCH, qm))
                                        for ts, venue, bm, qm in rows])
            if picked is not None:
                ts, venue, price = picked
                out[base] = dict(price=price, venue=venue, timestamp=ts, volume=0.0, trades=0)
        for base, volume, n in conn.execute(
                "SELECT base, SUM(quote_amount), COUNT(*) FROM trades INDEXED BY trades_time "
                "WHERE quote = ? AND timestamp >= ? GROUP BY base", (XCH, int(now - DAY_SECONDS))):
            entry = out.setdefault(base, dict(price=None, venue=None, timestamp=None, volume=0.0, trades=0))
            entry.update(volume=units(XCH, volume), trades=n)
        # the trades of a CAT against another CAT (a CAT that never trades against XCH has no price)
        empty = dict(price=None, venue=None, timestamp=None, volume=0.0, trades=0)
        for base, quote, n in conn.execute("SELECT base, quote, COUNT(*) FROM trades WHERE base != ? AND quote != ? "
                                           "GROUP BY base, quote", (XCH, XCH)):
            for asset, other in ((base, quote), (quote, base)):
                entry = out.setdefault(asset, dict(empty))
                entry['cat_trades'] = entry.get('cat_trades', 0) + n
                partners = entry.setdefault('partners', {})
                partners[other] = partners.get(other, 0) + n
        # the last 30 days: XCH volume and the most traded non-XCH pair (ties: larger quote volume)
        xch_30d, cat_30d = {}, {}
        for base, quote, base_sum, quote_sum, n in conn.execute(
                "SELECT base, quote, SUM(base_amount), SUM(quote_amount), COUNT(*) "
                "FROM trades INDEXED BY trades_time WHERE timestamp >= ? GROUP BY base, quote",
                (int(now - 30 * DAY_SECONDS),)):
            for asset, other, other_sum in ((base, quote, quote_sum), (quote, base, base_sum)):
                if asset == XCH or not other or other == asset:
                    continue
                target = xch_30d.setdefault(asset, [0, 0]) if other == XCH else \
                    cat_30d.setdefault(asset, {}).setdefault(other, [0, 0])
                target[0] += n
                target[1] += other_sum or 0
        for asset, (n, mojos) in xch_30d.items():
            entry = out.setdefault(asset, dict(empty))
            entry.update(volume_30d_xch=units(XCH, mojos), trades_30d_xch=n)
        for asset, partners in cat_30d.items():
            best = max(partners, key=lambda o: (partners[o][0], partners[o][1]))
            entry = out.setdefault(asset, dict(empty))
            entry.update(volume_30d_cat=units(best, partners[best][1]), volume_30d_cat_asset=best,
                         trades_30d_cat=partners[best][0])
        for entry in out.values():
            entry.setdefault('cat_trades', 0)
            entry.setdefault('volume_30d_xch', 0.0)
            entry.setdefault('trades_30d_xch', 0)
            entry.setdefault('volume_30d_cat', 0.0)
            entry.setdefault('volume_30d_cat_asset', None)
            entry.setdefault('trades_30d_cat', 0)
            entry['partners'] = dict(sorted(entry.get('partners', {}).items(), key=lambda kv: -kv[1]))
    finally:
        conn.close()
    return out


def cat_pairs(asset: str, now: float = None, db_path=None) -> list:
    """The assets asset traded against (XCH or another CAT), the most trades first: [{quote (the
    other asset), price (of one asset in quote, of the last trade worth enough: in XCH only the ones
    worth MIN_PRICE_XCH or more), venue (of that trade), volume_24h, volume_30d, volume_1y (in quote),
    trades_24h, trades
    (all time), last_timestamp, venues}]"""
    asset = asset.lower().removeprefix('0x')
    now = now or time.time()
    min_mojos = int(MIN_PRICE_XCH * XCH_MOJOS)
    since = int(now - DAY_SECONDS)
    since_30d, since_1y = int(now - 30 * DAY_SECONDS), int(now - 365 * DAY_SECONDS)
    out = []
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT CASE WHEN base = ? THEN quote ELSE base END AS other, COUNT(*), MAX(timestamp), "
            "GROUP_CONCAT(DISTINCT venue), "
            "SUM(CASE WHEN timestamp >= ? THEN (CASE WHEN base = ? THEN quote_amount ELSE base_amount END) ELSE 0 END), "
            "SUM(CASE WHEN timestamp >= ? THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN timestamp >= ? THEN (CASE WHEN base = ? THEN quote_amount ELSE base_amount END) ELSE 0 END), "
            "SUM(CASE WHEN timestamp >= ? THEN (CASE WHEN base = ? THEN quote_amount ELSE base_amount END) ELSE 0 END) "
            "FROM trades WHERE base = ? OR quote = ? GROUP BY other",
            (asset, since, asset, since, since_30d, asset, since_1y, asset, asset, asset)).fetchall()
        for other, count, last, venues, volume, n24, vol_30d, vol_1y in rows:
            if other is None or other == asset:
                continue
            enough = ' AND {} >= ?' if other == XCH else ''
            args = (min_mojos,) if other == XCH else ()
            found = []
            # as the base (the other is the quote) and as the quote (the other is the base): the trade's
            # amounts as (asset, other)
            for sql, a, b in (("SELECT timestamp, rowid, venue, base_amount, quote_amount FROM trades "
                               "WHERE base = ? AND quote = ?" + enough.format('quote_amount') +
                               " ORDER BY timestamp DESC, rowid DESC LIMIT ?", asset, other),
                              ("SELECT timestamp, rowid, venue, quote_amount, base_amount FROM trades "
                               "WHERE base = ? AND quote = ?" + enough.format('base_amount') +
                               " ORDER BY timestamp DESC, rowid DESC LIMIT ?", other, asset)):
                found += conn.execute(sql, (a, b) + args + (OFF_SCALE_WINDOW,)).fetchall()
            found.sort(key=lambda r: (r[0], r[1]), reverse=True)
            picked = last_priced_trade([(ts, v, units(asset, am), units(other, om))
                                        for ts, _, v, am, om in found[:OFF_SCALE_WINDOW]])
            price, venue = (picked[2], picked[1]) if picked is not None else (None, None)
            out.append(dict(quote=other, price=price, venue=venue, volume_24h=units(other, volume or 0),
                            volume_30d=units(other, vol_30d or 0), volume_1y=units(other, vol_1y or 0),
                            trades_24h=n24 or 0, trades=count, last_timestamp=last,
                            venues=sorted(v for v in (venues or '').split(',') if v)))
    finally:
        conn.close()
    out.sort(key=lambda d: (-d['trades'], d['quote'] != XCH, -(d['last_timestamp'] or 0), d['quote']))
    return out


def pool_prices(asset: str, quote: str = XCH, db_path=None) -> list:
    """The last state of each pool that has asset and quote (XCH by default), newest first: {venue,
    pool, height, timestamp, price (quote for one coin), xch (the quote reserve, in coins),
    quote_reserve, reserve (coins of asset), exact}"""
    asset = asset.lower().removeprefix('0x')
    quote = quote.lower().removeprefix('0x')
    out = []
    conn = connect(db_path)
    try:
        last = conn.execute("SELECT pool, MAX(height) FROM pool_states WHERE asset = ? GROUP BY pool",
                            (asset,)).fetchall()
        for pool, height in last:
            rows = conn.execute("SELECT venue, timestamp, asset, reserve, weight, exact FROM pool_states "
                                "WHERE pool = ? AND height = ?", (pool, height)).fetchall()
            state = dict(reserves={r[2]: r[3] for r in rows}, weights={r[2]: r[4] or 1 for r in rows})
            price = spot_price(state, asset, quote)
            if price is None:
                continue
            quote_reserve = units(quote, state['reserves'][quote])
            out.append(dict(venue=rows[0][0], pool=pool, height=height, timestamp=rows[0][1], price=price,
                            xch=units(XCH, state['reserves'][XCH]) if XCH in state['reserves'] else quote_reserve,
                            quote_reserve=quote_reserve, reserve=units(asset, state['reserves'][asset]),
                            exact=bool(rows[0][5])))
    finally:
        conn.close()
    return sorted(out, key=lambda p: -p['height'])
