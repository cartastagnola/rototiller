from __future__ import annotations
from dataclasses import dataclass
import contextlib
import functools
import hashlib
import json
import math
import os
import re  # clvm formatter
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

#from clvm_tools.binutils import disassemble as bu_disassemble
#from chia.wallet.util.debug_spend_bundle import disassemble
#from clvm_tools.binutils import disassemble


from chia.types.blockchain_format.serialized_program import SerializedProgram
from chia.types.blockchain_format.program import Program as PyProgram
from chia.types.condition_opcodes import ConditionOpcode
from clvm_tools.binutils import disassemble as py_disassemble
from chia.wallet.util.debug_spend_bundle import debug_spend_bundle
from chia.wallet.util.debug_spend_bundle import uncurry_dump

from chia_rs import Program as RsProgram
from chia_rs import G1Element, G2Element
from chia_rs import is_canonical_serialization, serialized_length, tree_hash
from chia_rs.sized_bytes import bytes32
from chia.wallet.cat_wallet.cat_utils import CAT_MOD_HASH
from chia.wallet.nft_wallet.nft_puzzles import NFT_OWNERSHIP_LAYER_HASH, NFT_STATE_LAYER_MOD_HASH
from chia.wallet.puzzles.p2_delegated_puzzle_or_hidden_puzzle import MOD as STANDARD_MOD
from chia.wallet.puzzles.singleton_top_layer_v1_1 import SINGLETON_MOD_HASH
from chia.wallet.did_wallet.did_wallet_puzzles import DID_INNERPUZ_MOD_HASH

from clvm_tools_rs import binutils as binutils_rs

rs_disassemble = binutils_rs.disassemble_generic

DISASSEMBLE_APART = 8_000  # bytes: about 20 ms (twice the size takes four times as long)


def _disassemblies():
    """The puzzle cache, with the table of the disassembled codes (their text never changes)"""
    CONF.DB_FOLDER.mkdir(exist_ok=True)
    conn = sqlite3.connect(CONF.DB_PUZZLE_CACHE, timeout=CONF.SQL_TIMEOUT)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE IF NOT EXISTS disassemblies (code_hash TEXT PRIMARY KEY, text TEXT NOT NULL)")
    return conn


def saved_disassembly(code: bytes):
    """The text of a long code in the puzzle cache, None when it is not there"""
    try:
        with contextlib.closing(_disassemblies()) as conn:
            row = conn.execute("SELECT text FROM disassemblies WHERE code_hash = ?",
                               (hashlib.sha256(code).hexdigest(),)).fetchone()
        return row[0] if row else None
    except sqlite3.Error as e:
        CONF.logging(CONF.debug_logger, "DEBUG", f"PUZZLE CACHE disassembly not read: {e}")
        return None


def save_disassembly(code: bytes, text: str):
    try:
        with contextlib.closing(_disassemblies()) as conn, conn:
            conn.execute("INSERT OR REPLACE INTO disassemblies VALUES (?, ?)", (hashlib.sha256(code).hexdigest(), text))
    except sqlite3.Error as e:
        CONF.logging(CONF.debug_logger, "DEBUG", f"PUZZLE CACHE disassembly not saved: {e}")


@functools.lru_cache(maxsize=16)
def disassemble_puzzle(code: bytes) -> str:
    """rs_disassemble, a long code from the puzzle cache (the service prepares them,
    SCAN.fill_puzzle_cache), else in a process of its own: it holds the GIL until it ends (3 s for
    70,000 bytes), so in a thread it stops the drawing too"""
    if len(code) >= DISASSEMBLE_APART:
        text = saved_disassembly(code)
        if text is not None:
            return text
        script = ("import sys; from clvm_tools_rs import binutils; "
                  "sys.stdout.buffer.write(binutils.disassemble_generic(sys.stdin.buffer.read()).encode())")
        try:
            text = subprocess.run([sys.executable, '-I', '-c', script], input=code, capture_output=True,
                                  check=True).stdout.decode()
            save_disassembly(code, text)
            return text
        except (OSError, subprocess.SubprocessError) as e:
            CONF.logging(CONF.debug_logger, "DEBUG", f"PUZZLE disassembled here, not in a process: {e}")
    return rs_disassemble(code)

try:
    from chia.types.spend_bundle import SpendBundle
except ImportError:
    try:
        from chia_rs import SpendBundle
    except ImportError:
        raise ImportError("this chia-blockchain version is not supported: no SpendBundle") from None

from src.CONFtiller import logging, debug_logger
import src.CONFtiller as CONF
from src.RPCtiller import call_rpc_node, call_rpc_daemon
import src.UTILStiller as UTILS
import src.TYPEStiller as TYPES
import src.RPCtiller as RPC
import src.WDBtiller as WDB

# puzzle repo: https://github.com/Chia-Network/chia-blockchain/tree/fad414132e6950e79e805629427af76bf9ddcbc5/chia/wallet/puzzles


# parse spend bundle
#
# INPUT coins -> what coin are used > puzzle reveal
#                                   > memo for cat?
# solution -> what is created > number of coin, memo

def get_opcode_name(number: int):
    """Take an int and return the opcode name"""
    return ConditionOpcode(bytes([number])).name


def condition_arg_text(arg) -> str:
    """An argument of a condition (bundle_conditions) as text: a short atom as a number, a longer
    one as 0x hex; a list is already its clvm text"""
    if isinstance(arg, str):
        return arg
    if len(arg) <= 8:
        return f"{int.from_bytes(arg, 'big', signed=True):,}" if arg else '0'
    return f"0x{arg.hex()}"


def bundle_conditions(coin_spends: list) -> list:
    """Every spend of a bundle (json coin spends) run with its solution, in the bundle's order:
    a dict per spend, 'coin_id' and 'puzzle_hash' (hex, no 0x), 'conditions' [(opcode name, [args:
    bytes for an atom, the clvm text of a list])], 'error' (a text when it did not run, else None).
    Only plain values: it runs in a thread, and the chia_rs objects of a run can not leave it"""
    out = []
    for c in coin_spends:
        coin = c['coin']
        coin_id = UTILS.calc_coin_id(coin['parent_coin_info'], coin['puzzle_hash'], coin['amount']).hex()
        spend = {'coin_id': coin_id, 'puzzle_hash': str(coin['puzzle_hash']).removeprefix('0x').lower(),
                 'conditions': [], 'error': None}
        try:
            result = PyProgram.fromhex(c['puzzle_reveal'].removeprefix('0x')).run(
                PyProgram.fromhex(c['solution'].removeprefix('0x')))
            for condition in result.as_iter():
                number = condition.first().as_int()
                try:
                    name = get_opcode_name(number)
                except ValueError:
                    name = f"unknown ({number})"
                args = [bytes(a.as_atom()) if a.atom is not None else py_disassemble(a)
                        for a in condition.rest().as_iter()]
                spend['conditions'].append((name, args))
        except Exception as e:
            spend['error'] = str(e) or type(e).__name__
        out.append(spend)
    return out


def condition_counts(spends: list) -> tuple:
    """From bundle_conditions: ({opcode name: [conditions, spends that output it]}, spends that
    did not run)"""
    counts = {}
    for spend in spends:
        for name in {n for n, _ in spend['conditions']}:
            counts.setdefault(name, [0, 0])[1] += 1
        for name, _ in spend['conditions']:
            counts[name][0] += 1
    return counts, sum(1 for spend in spends if spend['error'])


def bundle_announcements(spends: list) -> list:
    """The announcements of a bundle, from bundle_conditions: who creates each one and who asserts
    it. A dict per announcement: 'kind' (coin or puzzle), 'id' (hex: sha256 of the creator's coin
    id or puzzle hash and the message), 'message' (bytes, None when no spend of the bundle creates
    it), 'created_by' (index of the spend, or None), 'asserted_by' [index of the spends]. The created
    ones first, in the bundle's order, then the asserted ones that nothing in the bundle creates"""
    announcements, by_id = [], {}
    creators = {'CREATE_COIN_ANNOUNCEMENT': ('coin', 'coin_id'),
                'CREATE_PUZZLE_ANNOUNCEMENT': ('puzzle', 'puzzle_hash')}
    asserts = {'ASSERT_COIN_ANNOUNCEMENT': 'coin', 'ASSERT_PUZZLE_ANNOUNCEMENT': 'puzzle'}
    for i, spend in enumerate(spends):
        for name, args in spend['conditions']:
            if name in creators and args and isinstance(args[0], bytes):
                kind, field = creators[name]
                ann_id = hashlib.sha256(bytes.fromhex(spend[field]) + args[0]).hexdigest()
                if ann_id not in by_id:
                    by_id[ann_id] = {'kind': kind, 'id': ann_id, 'message': args[0], 'created_by': i,
                                     'asserted_by': []}
                    announcements.append(by_id[ann_id])
    for i, spend in enumerate(spends):
        for name, args in spend['conditions']:
            if name in asserts and args and isinstance(args[0], bytes):
                ann_id = args[0].hex()
                if ann_id not in by_id:
                    by_id[ann_id] = {'kind': asserts[name], 'id': ann_id, 'message': None, 'created_by': None,
                                     'asserted_by': []}
                    announcements.append(by_id[ann_id])
                by_id[ann_id]['asserted_by'].append(i)
    return announcements


def get_puzzle_reveals_and_solutions(spend_bundle: str):
    reveals = []
    solutions = []
    for coin in spend_bundle['coin_spends']:
        puz_rev = bytes.fromhex(coin['puzzle_reveal'])
        puz_rev_prog = PyProgram.from_bytes(puz_rev)
        reveals.append(puz_rev_prog)

        puz_sol = bytes.fromhex(coin['solution'])
        puz_sol_prog = PyProgram.from_bytes(puz_sol)
        solutions.append(puz_sol_prog)

    return reveals, solutions


# In a layered puzzle fingerprint, a known puzzle curried in two steps: the program curried once is not a layer of
# its own (its hash changes with the data curried in it), it is marked with CURRIED_AGAIN and
# the known puzzle follows it. Eg: every Forge pool is
# singleton_top_layer_v1_1|action|+|forge_multi_reserve_finalizer|forge_reserve_amount
CURRIED_AGAIN = '+'
# Raise it with a change of the unroll (layer_tree, puzzle_layers) that changes the fingerprints:
# the service then computes the fingerprints of the puzzles DB again (SCAN.fingerprint_stamp)
UNROLL_VERSION = 1
CURRIED_AGAIN_NAME = '(curried again)'


def known_base_of(program: PyProgram):
    """The hash of the known puzzle that a curried program is made of, uncurrying it as many
    times as needed, or None. Only the shared catalog counts (the fingerprint is the same everywhere)."""
    for _ in range(8):
        base, _ = program.uncurry()
        if base is program:
            return None
        base_hash = program_hash(base).hex()
        if base_hash in CONF.KNOWN_PUZZLES:
            return base_hash
        program = base
    return None


# fingerprints of the puzzles that are not curried and not in the catalog: the whole puzzle
# (SCAN.classify_puzzle) or the inner puzzle of a known layer (layer_tree), where
# the hash changes with every value written in the code
QUOTED_CONDITIONS_FINGERPRINT = 'quoted_conditions'  # a puzzle that only returns its conditions: (q . conditions)
SHAPE_FINGERPRINT_PREFIX = 'shape_'  # code not curried, grouped by shape
SHAPE_DATA_ATOM_LENGTH = 4  # atoms with this length or more are data (hashes, amounts, keys), not part of the shape


def shape_hash(puzzle: PyProgram) -> str:
    """Hash of the puzzle code with the data atoms (hashes, amounts, keys) replaced by a
    placeholder: the same code with different data has the same shape hash"""
    sha = hashlib.sha256()
    stack = [puzzle]
    while stack:
        node = stack.pop()
        if node.pair is not None:
            # pre-order walk, like the clvm serialization: the result is not ambiguous
            sha.update(b'\xff')
            stack.append(node.pair[1])
            stack.append(node.pair[0])
        elif len(node.atom) >= SHAPE_DATA_ATOM_LENGTH:
            sha.update(b'\xfe')
        else:
            sha.update(bytes([len(node.atom)]) + node.atom)
    return sha.hexdigest()


def is_quoted_conditions(program: PyProgram) -> bool:
    """(q . conditions): a program that only returns its conditions"""
    return program.pair is not None and program.first().atom == b'\x01'


def uncurried_code_fingerprint(program: PyProgram) -> str:
    """The fingerprint of code that is not curried and not in the catalog: quoted_conditions,
    else shape_<shape hash>"""
    if is_quoted_conditions(program):
        return QUOTED_CONDITIONS_FINGERPRINT
    return SHAPE_FINGERPRINT_PREFIX + shape_hash(program)


def code_fingerprint_name(fingerprint: str):
    """The readable name of an uncurried code fingerprint, None for a mod hash"""
    if fingerprint == QUOTED_CONDITIONS_FINGERPRINT:
        return '(q . conditions)'
    if fingerprint.startswith(SHAPE_FINGERPRINT_PREFIX):
        return f"not curried code {fingerprint[len(SHAPE_FINGERPRINT_PREFIX):][:8]}"
    return None


# --- Classification of a layer combination ------------------------------------------
# EXPLORING: classification (internal/classification.md)
# Family, puzzle type, custody and project come from fields set by hand on the base puzzles
# (catalog/overrides/puzzle_overrides.json, merged into the catalog: family on the family layers, puzzle_type on the purpose layers,
# custody on the p2 puzzles, inner_arg on the layers that wrap an inner puzzle, project where
# the sources give no single one), set by lineage or by puzzle hash and read by hash; an entry of layered_puzzle_overrides.json can
# override them. The names, types and families are for people: no code decides from them.
# The asset, the vault rule and held_by come from the code: the mod hashes below, fixed facts
# of puzzles deployed on chain (docs/classification.md).

HELD_CUSTODIES = ('KEY', 'KEYS', 'OFFER', 'SINGLETON', 'ANYONE')  # someone holds the coin
CAT_V1_MOD_HASH = '72dec062874cd4d3aab892a0906688a1ae412b0109982e1797a170add88bdcdc'
CAT_V2_MOD_HASH = '37bef360ee858133b69d595a906dc45d01af50379dad515eb9518abb7c1d2a7a'  # chia's CAT_MOD_HASH
REVOCATION_LAYER_MOD_HASH = '00848115554ea674131f89f311707a959ad3f4647482648f3fe91ba289131f51'
# a partial offer (CHIP-0052): the partial puzzle or the maker's, in a 1-of-n; the CAT makers tell it
# the puzzle hash of a coin of the offered asset
PARTIAL_OFFER_MOD_HASH = 'e8b38a9da89c523f3a1e4b2679d893e1f565d800ecd4e37b25ef644ae84fe868'
P2_1_OF_N_MOD_HASH = '46b29fd87fbeb6737600c4543931222a6c1ed3db6fa5601a3ca284a9f4efe780'
DEFAULT_CAT_MAKER_MOD_HASH = 'd6693f7aacfeb7e6901cd71a00f5e4b318d73234fbffd5b4d84da2c1371b3181'
REVOCABLE_CAT_MAKER_MOD_HASH = 'f1b280e985d067fa79a86eca600d8fe9ca62bf2eaa5346a6ddaf23c7773ee955'
XCH_CAT_MAKER_HASH = 'a12871fee210fb8619291eaea194581cbd2531e4b23759d225f6806923f63222'
# the MIPS custody of chia's vault: the vault singleton's inner puzzle starts with these two, and
# the coins it holds are these two around singleton_member (the vault singleton approves)
MIPS_INDEX_WRAPPER_MOD_HASH = '847d971ef523417d555ea9854b1612837155d34d453298defcd310774305f657'
MIPS_DELEGATED_PUZZLE_FEEDER_MOD_HASH = '9db33d93853179903d4dd272a00345ee6630dc94907dbcdd96368df6931060fd'
MIPS_SINGLETON_MEMBER_MOD_HASH = '6f1cebc5a6d3661ad87d3558146259ca580729b244b7662757f8d1c34a6a9ad9'
MIPS_PREFIX = [MIPS_INDEX_WRAPPER_MOD_HASH, MIPS_DELEGATED_PUZZLE_FEEDER_MOD_HASH]
# a plot NFT's pool contract: the pool rewards, claimed by the plot NFT singleton (or, after a
# delay, by its owner)
P2_SINGLETON_OR_DELAYED_MOD_HASH = 'adb656e0211e2ab4f42069a4c5efc80dc907e7062be08bf1628c8e5b6d94d25b'
# a DataLayer store has the layers of an NFT with no owner layer: the singleton, the NFT state layer.
# Its metadata updater tells it, as chia does (match_dl_singleton): ACS_MU, the owner writes any root
STORE_LAYERS = ['7faa3253bfddd1e0decb0906b2dc6247bbc4cf608f58345d173adb63e8b47c9f',  # singleton_top_layer_v1_1
                'a04d9f57764f54a43e4030befb4d80026e870519aaa66334aef8304f5d0393c2']  # nft_state_layer
STORE_METADATA_UPDATER_HASH = '57bfd1cb0adda3d94315053fda723f2028320faa8338225d99f629e3d46d43a9'
CAT_ASSETS = {CAT_V1_MOD_HASH: 'CAT1', CAT_V2_MOD_HASH: 'CAT2'}  # the outer layer -> the asset
TOKEN_ASSETS = ('CAT1', 'CAT2', 'REVOCABLE_CAT')  # the assets that are CATs
HELD_SINGLETON = 'SINGLETON'  # the type of a held singleton with no purpose layer (it has no asset)
CHIA_PROJECT = 'chia'
_custody_cache = {}  # layered puzzle fingerprint -> (custody, origin): puzzles.json is read once, at start


# --- Programs whose hashes are kept -------------------------------------------------------------
# The puzzle code asks the tree hash of the same sub-programs again and again (each layer, each
# curried value, each node of a reveal searched for a mod). chia's get_tree_hash serializes the
# program in Python every time, and a program read by PyProgram.from_bytes (LazyNode) makes new
# children on every access, so nothing can be kept on them. A program of hashed_program is made of
# HashedNode: places in the bytes it was read from, read only where the code looks, each keeping
# its hash (chia_rs.tree_hash of its bytes) once asked (2026-12-20)

class HashedNode:
    """A node of a serialized program: its bytes are blob[start:end] (blob a memoryview). Its atom
    and pair (two HashedNode) are read the first time they are asked (__getattr__: then they are
    plain slots, read at the speed of an attribute), its tree hash (hashed) the first time
    program_hash needs it, and kept"""
    __slots__ = ('blob', 'start', 'end', 'atom', 'pair', 'hashed')

    def __init__(self, blob, start, end):
        self.blob, self.start, self.end = blob, start, end
        self.hashed = None

    def __getattr__(self, name):  # only for a slot not set yet: atom and pair before they are read
        if name not in ('atom', 'pair'):
            raise AttributeError(name)
        blob, start = self.blob, self.start
        first = blob[start]
        if first == 0xff:  # a pair: its first element, then its second up to the end
            middle = start + 1 + serialized_length(blob[start + 1:])
            self.pair = (HashedNode(blob, start + 1, middle), HashedNode(blob, middle, self.end))
            self.atom = None
        else:  # an atom: one byte up to 0x7f, else a size prefix of as many bytes as its leading 1 bits
            self.pair = None
            if first <= 0x7f:
                self.atom = bytes((first,))
            else:
                prefix = 1
                while first & (0x80 >> prefix):
                    prefix += 1
                self.atom = bytes(blob[start + prefix:self.end])
        return self.atom if name == 'atom' else self.pair


def hashed_program(blob: bytes) -> PyProgram:
    """The program of blob (serialized clvm), made of HashedNode: the same program as
    PyProgram.from_bytes, whose program_hash is computed once per node. Use it for a program whose
    hashes are asked many times (a reveal being classified or searched)"""
    blob = bytes(blob)
    if not is_canonical_serialization(blob):  # back references (0xfe): written again without
        blob = bytes(PyProgram.from_bytes(blob))
    return PyProgram.to(HashedNode(memoryview(blob), 0, len(blob)))


def _node_hash(node: HashedNode) -> bytes:
    if node.hashed is None:
        node.hashed = bytes(tree_hash(node.blob[node.start:node.end]))
    return node.hashed


def program_hash(program) -> bytes32:
    """The tree hash of program, as program.get_tree_hash() gives it. A program of hashed_program
    (or a pair of two of its nodes, as uncurry and first give them): from the hashes its nodes keep;
    any other program: get_tree_hash"""
    if type(program) is HashedNode:
        return bytes32(_node_hash(program))
    pair = program.pair
    if pair is None:
        return bytes32(hashlib.sha256(b'\x01' + program.atom).digest())
    left, right = pair
    if type(left) is HashedNode and type(right) is HashedNode:
        return bytes32(hashlib.sha256(b'\x02' + _node_hash(left) + _node_hash(right)).digest())
    return program.get_tree_hash()


def uncurry_fully(program: PyProgram):
    """(base hash, args) of a known puzzle curried once or more (the args of every curry, in
    the order they are passed), or (None, None)"""
    levels = []
    for _ in range(8):
        mod, curried_args = program.uncurry()
        if mod is program:  # uncurry gives the program itself when it is not curried
            return None, None
        levels.append(list(curried_args.as_iter()))
        mod_hash = program_hash(mod).hex()
        if mod_hash in CONF.KNOWN_PUZZLES:
            return mod_hash, [arg for level in reversed(levels) for arg in level]
        program = mod
    return None, None


_depth_cache = {}  # layered puzzle fingerprint -> depth


def puzzle_depth(puzzle_reveal: bytes) -> int:
    """How many puzzles deep a puzzle is: its layer, plus the deepest of the curried programs it
    holds as arguments (the inner puzzle, a transfer program...). The same nodes as the layers of
    layer_tree: a puzzle of the catalog is 1 and ends the walk; a puzzle curried in
    two steps (CURRIED_AGAIN) is one level, the args of both curries are its children; args that
    are not curried are not layers. Programs side by side do not add up: the deepest counts.
    0 when the puzzle is not curried.

    It works on the serialized puzzle, a node is its offset in the bytes: the hashes are
    chia_rs.tree_hash of the bytes of the node and only the curry wrappers are read, 7x faster
    than uncurry and get_tree_hash, which serialize every program again (0.5 s for 1,227
    puzzles)."""
    blob = bytes(puzzle_reveal)
    if not is_canonical_serialization(blob):  # back references (0xfe): written again without
        blob = bytes(PyProgram.from_bytes(blob))
    mv = memoryview(blob)
    PAIR, NIL = 0xff, 0x80

    def length(s):
        return serialized_length(mv[s:])

    def rest(s):  # s is a pair: where its second element starts
        return s + 1 + length(s + 1)

    def is_known(s):
        return tree_hash(mv[s:s + length(s)]).hex() in CONF.KNOWN_PUZZLES

    def uncurry(s):
        """(mod, [args]) of (a (q . mod) (c (q . arg) (c ... 1))), offsets; (None, None)
        when it is not curried. The small atoms (a=2, q=1, c=4) are one byte"""
        # (2 . ((1 . mod) . (args . ())))
        if mv[s] != PAIR or mv[s + 1] != 0x02 or mv[s + 2] != PAIR:
            return None, None
        quoted = s + 3
        if mv[quoted] != PAIR or mv[quoted + 1] != 0x01:
            return None, None
        mod = quoted + 2
        tail = rest(s + 2)
        if mv[tail] != PAIR or mv[rest(tail)] != NIL:
            return None, None
        node, args = tail + 1, []
        # (4 . ((1 . arg) . (next . ())))
        while mv[node] == PAIR:
            if mv[node + 1] != 0x04 or mv[node + 2] != PAIR:
                return None, None
            quoted = node + 3
            if mv[quoted] != PAIR or mv[quoted + 1] != 0x01:
                return None, None
            args.append(quoted + 2)
            tail = rest(node + 2)
            if mv[tail] != PAIR or mv[rest(tail)] != NIL:
                return None, None
            node = tail + 1
        if mv[node] != 0x01:
            return None, None
        return mod, args

    def depth(s, level):
        if level > 30 or is_known(s):
            return 1
        args, curried, program = [], False, s
        for _ in range(8):  # the curries of this layer, down to its mod
            mod, curried_args = uncurry(program)
            if mod is None:
                break
            curried = True
            args += curried_args
            if is_known(mod):
                break
            program = mod
        if not curried:
            return 0
        children = [depth(a, level + 1) for a in args if mv[a] == PAIR and uncurry(a)[0] is not None]
        return 1 + max(children, default=0)

    return depth(0, 0)


def _infer_custody(puzzle: PyProgram, layers: list):
    """RECOGNIZEtiller.infer_custody, static only (the behaviour hints are only shown), or None
    when the code can not be read. Imported here: RECOGNIZEtiller imports this module"""
    import src.RECOGNIZEtiller as RECOGNIZE
    try:
        return RECOGNIZE.infer_custody(puzzle, layers)
    except Exception as e:  # a program the reader does not expect: the walk goes on as before
        logging(debug_logger, "DEBUG", f"CUSTODY inference failed: {e!r}")
        return None


def walk_custody(puzzle: PyProgram):
    """(custody, origin) of a puzzle: walk from the outside in, through the inner puzzle
    argument (inner_arg) of each known layer, to the innermost puzzle. A whole puzzle of the
    catalog ends the walk (a compiled puzzle with constants looks curried). An argument that
    is only a hash: HIDDEN. An unknown puzzle: its custody is inferred from its code
    (RECOGNIZEtiller.infer_custody, origin 'inferred'); when the code tells nothing, or it is a
    wrapper around a curried inner puzzle, go on with its last argument that is a program, the
    origin becomes 'guessed'."""
    origin = 'walk'
    layers = []  # the names of the catalog layers walked through, for the inference
    for _ in range(30):
        puzzle_hash = program_hash(puzzle).hex()
        if puzzle_hash in CONF.KNOWN_PUZZLES:
            return CONF.KNOWN_PUZZLES[puzzle_hash].get('custody', 'CONTRACT'), origin
        base_hash, args = uncurry_fully(puzzle)
        if base_hash is None:
            mod, curried_args = puzzle.uncurry()
            if mod is puzzle and origin == 'walk' and is_quoted_conditions(puzzle):
                # as at the top level (classify_fingerprint), quoted conditions can be spent by anyone
                return 'ANYONE', 'quoted conditions'
            inferred = _infer_custody(puzzle, layers)
            if inferred and inferred['custody'] != 'UNKNOWN' and not inferred['wraps']:
                return inferred['custody'], 'inferred'
            if mod is puzzle and origin == 'walk':
                # the inner puzzle of a known layer is code that is not curried (a program, or
                # an atom shorter than a hash), and its code tells nothing
                return 'UNKNOWN', 'unknown code'
            programs = [arg for arg in curried_args.as_iter() if arg.atom is None] if mod is not puzzle else []
            if not programs:
                return 'UNKNOWN', origin
            puzzle, origin = programs[-1], 'guessed'
            continue
        base = CONF.KNOWN_PUZZLES[base_hash]
        layers.append(base['name'])
        inner_arg = base.get('inner_arg')
        if inner_arg is None:
            return base.get('custody', 'CONTRACT'), origin
        if inner_arg > len(args):
            logging(debug_logger, "DEBUG", f"CATALOG inner_arg {inner_arg} of {base['name']} past its {len(args)} args")
            return 'UNKNOWN', origin
        inner = args[inner_arg - 1]
        if is_puzzle_hash_atom(inner):
            return 'HIDDEN', origin
        puzzle = inner
    return 'UNKNOWN', origin


def source_projects(puzzle_hash: str) -> set:
    """The project ids of a base puzzle: its project field (set by hand), else the projects of
    its sources (the projects of taxonomy_overrides.json group sources; a source not listed is its own
    project)"""
    entry = CONF.KNOWN_PUZZLES.get(puzzle_hash, {})
    if entry.get('project'):
        return {entry['project']}
    project_of = {source: project for project, p in CONF.TAXONOMY.get('projects', {}).items()
                  for source in p.get('sources', [])}
    return {project_of.get(source.get('source'), source.get('source')) for source in entry.get('sources', [])}


def owner_projects(puzzle_hash: str) -> set:
    """The project of a base puzzle for its classification: its project field (set by hand),
    else the project of the source that names it in the catalog (the builder's rule:
    name_priority, then the source where it appeared first), not the sources that copied it
    (CAT v2 is chia's, also built by crypto_utils and wallet_lib); source_projects without a
    naming source"""
    entry = CONF.KNOWN_PUZZLES.get(puzzle_hash, {})
    if entry.get('project'):
        return {entry['project']}
    owner = next((s.get('source') for s in entry.get('sources', []) if s.get('name') == entry.get('name')), None)
    if owner is None:
        return source_projects(puzzle_hash)
    project_of = {source: project for project, p in CONF.TAXONOMY.get('projects', {}).items()
                  for source in p.get('sources', [])}
    return {project_of.get(owner, owner)}


def known_projects() -> list:
    """Every project id of the catalog: the projects of taxonomy_overrides.json and the projects of
    the sources and of the project fields set by hand (catalog/overrides/puzzle_overrides.json)"""
    projects = set(CONF.TAXONOMY.get('projects', {}))
    for puzzle_hash in CONF.KNOWN_PUZZLES:
        projects |= source_projects(puzzle_hash)
    projects.discard(None)
    return sorted(projects)


# every list of taxonomy_overrides.json (families, types, custodies, issuances, projects) maps an id to
# a label: the code and the json files keep the id, the screens show the label, so a value is
# renamed by changing its label only. Only a power user reading the json sees the ids.
# issuance: set by hand on the TAIL mods (who can mint and melt the CATs of a TAIL); asset and
# held_by: set by the code only (their ids are the code's, the lists give their labels)
TAXONOMY_LISTS = {'family': 'families', 'puzzle_type': 'types', 'custody': 'custodies', 'issuance': 'issuances',
               'project': 'projects', 'asset': 'assets', 'held_by': 'holders'}


def field_entries(field: str) -> dict:
    return CONF.TAXONOMY.get(TAXONOMY_LISTS[field], {})


def field_values(field: str) -> list:
    """The ids of a list; for the project, also the projects of the catalog's sources"""
    return known_projects() if field == 'project' else list(field_entries(field))


def value_label(field: str, value) -> str:
    """The label of an id; 'a + b' (an undecided project) gives each label"""
    if not value:
        return value
    entries = field_entries(field)
    return ' + '.join((entries.get(v) or {}).get('label', v) for v in value.split(' + '))


def value_id(field: str, label: str) -> str:
    """The id of a label; a label that is not in the list is a new id"""
    return next((v for v, e in field_entries(field).items() if e.get('label', v) == label), label)


def value_description(field: str, value: str) -> str:
    return (field_entries(field).get(value) or {}).get('description', '')


def project_label(project) -> str:
    return value_label('project', project)


def project_id(label: str) -> str:
    return value_id('project', label)


# --- editing the lists of taxonomy_overrides.json (the lists view) --------------------------------

# the ids the code decides from: they can be renamed (label) but not deleted
CODE_VALUES = {'family': {'XCH', 'CAT', 'SINGLETON', 'UNKNOWN'},
               'puzzle_type': {'XCH', HELD_SINGLETON, 'VAULT'} | set(CAT_ASSETS.values()) | set(TOKEN_ASSETS),
               'asset': {'XCH'} | set(CAT_ASSETS.values()) | set(TOKEN_ASSETS),
               'held_by': {'VAULT'},
               'custody': set(HELD_CUSTODIES) | {'CONTRACT', 'HIDDEN', 'UNKNOWN'},
               'issuance': {'UNKNOWN'},
               'project': {CHIA_PROJECT, 'unknown'}}
PROJECT_ROLES = ('app', 'framework', 'base')


def new_value_id(field: str, label: str) -> str:
    """An id for a new value, made from its label (projects lowercase, the others uppercase),
    not used yet in its list"""
    base = re.sub(r'[^0-9A-Za-z]+', '_', label).strip('_') or 'VALUE'
    base = base.lower() if field == 'project' else base.upper()
    value, n = base, 2
    while value in field_entries(field):
        value, n = f"{base}_{n}", n + 1
    return value


def value_uses(field: str, value: str) -> int:
    """How many entries of the catalog files name the value: the puzzle overrides
    (catalog/overrides/puzzle_overrides.json; for a project, also the sources it groups), the overrides
    of catalog/overrides/layered_puzzle_overrides.json"""
    n = sum(1 for e in CONF.KNOWN_LAYERED_PUZZLES.values() if e.get(field) == value)
    for e in CONF.KNOWN_PUZZLES.values():
        if e.get(field) == value:
            n += 1
        elif field == 'project' and not e.get('project') and value in source_projects(e.get('puzzle_hash', '')):
            n += 1
    return n


def dump_taxonomy(data: dict) -> str:
    """taxonomy_overrides.json with one value per line, as it is written by hand"""
    parts = []
    for name, values in data.items():
        if isinstance(values, dict):
            body = ',\n'.join(f'        {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}' for k, v in values.items())
            parts.append(f'    {json.dumps(name)}: {{\n{body}\n    }}')
        else:
            parts.append(f'    {json.dumps(name)}: {json.dumps(values, ensure_ascii=False)}')
    return '{\n' + ',\n'.join(parts) + '\n}\n'


def edit_taxonomy(change):
    """Read catalog/overrides/taxonomy_overrides.json from disk, apply change(data) and write it back (one value
    per line), then update the lists in memory. Raise ValueError if the file is not valid json
    (it is never overwritten)."""
    path = CONF.TAXONOMY_OVERRIDES_PATH
    with CONF.LAYERED_PUZZLES_LOCK:
        with open(path, 'r') as f:
            data = json.loads(f.read())
        if change(data) is False:
            return
        tmp_path = f"{path}.tmp"
        with open(tmp_path, 'w') as f:
            f.write(dump_taxonomy(data))
        os.replace(tmp_path, path)
        _catalog_file_stamps[path] = _file_stamp(path)
        _replace_in_place(CONF.TAXONOMY, data)
    bump_catalog_generation()


def save_list_value(field: str, value: str, label: str, description: str, role: str = None,
                    sources: list = None) -> str:
    """Add (value None: a new id from the label) or change a value of a list. Return its id."""
    label = label.strip()
    if not label:
        raise ValueError('the label is empty')
    if any(e.get('label', v) == label for v, e in field_entries(field).items() if v != value):
        raise ValueError(f'"{label}" is already a label of this list')
    value = value or new_value_id(field, label)

    def change(data):
        entries = data.setdefault(TAXONOMY_LISTS[field], {})
        entry = dict(entries.get(value, {}))
        entry['label'] = label
        if field == 'project':
            entry.pop('description', None)
            if description.strip():
                entry['description'] = description.strip()
            if role and role != 'app':
                entry['role'] = role
            else:
                entry.pop('role', None)
            if sources:
                entry['sources'] = sources
            else:
                entry.pop('sources', None)
        else:
            entry['description'] = description.strip()
        entries[value] = entry
    edit_taxonomy(change)
    return value


def delete_list_value(field: str, value: str):
    """Delete a value no catalog entry and no code uses (ValueError otherwise)"""
    if value in CODE_VALUES.get(field, ()):
        raise ValueError('the code uses this value: it can be renamed, not deleted')
    uses = value_uses(field, value)
    if uses:
        raise ValueError(f'{uses} catalog entries use this value')
    edit_taxonomy(lambda data: data.get(TAXONOMY_LISTS[field], {}).pop(value, None) is not None or False)


# the role of a project (project_roles in taxonomy_overrides.json) decides which project of the
# layers leads a puzzle: an app before a framework, a framework before the base (chia)
PROJECT_ROLE_RANK = {'base': 0, 'framework': 1, 'app': 2}


def project_role(project: str) -> str:
    return CONF.TAXONOMY.get('projects', {}).get(project, {}).get('role', 'app')


def layer_hashes(layered_puzzle_fingerprint: str) -> list:
    """The layers of a layered puzzle fingerprint, without the CURRIED_AGAIN markers"""
    return [h for h in layered_puzzle_fingerprint.split('|') if h != CURRIED_AGAIN]


def all_layers_known(layered_puzzle_fingerprint: str) -> bool:
    """Every layer is in catalog/puzzles/; quoted conditions count as known, the shape
    fingerprint of other code not curried does not"""
    return all(h in CONF.KNOWN_PUZZLES or h == QUOTED_CONDITIONS_FINGERPRINT
               for h in layer_hashes(layered_puzzle_fingerprint))


def unknown_layer_hashes(layered_puzzle_fingerprint: str) -> list:
    """The layers not in catalog/puzzles/ that an entry of the catalog could name: mod
    hashes, not the fingerprints of code that is not curried (quoted_conditions, shape_...)"""
    return [h for h in layer_hashes(layered_puzzle_fingerprint)
            if h not in CONF.KNOWN_PUZZLES and h != QUOTED_CONDITIONS_FINGERPRINT
            and not h.startswith(SHAPE_FINGERPRINT_PREFIX)]


def layers_asset(layers: list, family: str) -> tuple:
    """(asset, origin) of a layer combination: the token it carries, from the mod hash of its
    outer layer. CAT1, CAT2; REVOCABLE_CAT for a CAT2 around the revocation layer; XCH for a
    coin with no family layer; None for a singleton (its type says what it is) and the rest"""
    if layers and layers[0] in CAT_ASSETS:
        if layers[0] == CAT_V2_MOD_HASH and len(layers) > 1 and layers[1] == REVOCATION_LAYER_MOD_HASH:
            return 'REVOCABLE_CAT', 'layer 2'
        return CAT_ASSETS[layers[0]], 'layer 1'
    if family == 'XCH':
        return 'XCH', 'no family layer'
    return None, 'singleton' if family == 'SINGLETON' else 'not known'


def store_or_nft(layered_puzzle_fingerprint: str) -> bool:
    """Whether the layers can be a DataLayer store or an NFT: only the puzzle of the coin tells
    (is_datalayer_store), not an example of the same layers"""
    return layered_puzzle_fingerprint.startswith('|'.join(STORE_LAYERS) + '|')


def is_datalayer_store(puzzle: PyProgram) -> bool:
    """The DataLayer rule, for a puzzle with the layers of store_or_nft: the metadata updater of its
    NFT state layer (mod hash, metadata, metadata updater hash, inner puzzle)"""
    try:
        state_args = puzzle.uncurry()[1].at('rf').uncurry()[1]
        return state_args.at('rrf').as_atom().hex() == STORE_METADATA_UPDATER_HASH
    except (ValueError, AttributeError):  # not curried as expected
        return False


def classify_fingerprint(layered_puzzle_fingerprint: str, puzzle: PyProgram = None, overrides: bool = True,
                         example: bool = False) -> dict:
    """name, family, puzzle_type, custody, asset, held_by, project of a layer combination, each value with
    its origin: 'set' (layered_puzzle_overrides.json), 'layer N', 'walk', 'guessed', 'held', ...
    puzzle: a puzzle reveal with this fingerprint, for the custody (cached per fingerprint).
    overrides=False: what the layers give, without the entry's overrides.
    example: the puzzle is not the coin's, only one with the same layers: the DataLayer rule is not used"""
    entry = (CONF.KNOWN_LAYERED_PUZZLES.get(layered_puzzle_fingerprint) or {}) if overrides else {}
    is_store = False
    if puzzle is not None and not example and store_or_nft(layered_puzzle_fingerprint):
        is_store = is_datalayer_store(puzzle)
        entry = {k: v for k, v in entry.items() if k != 'name'}  # the name is of the layers, for both
    out = {'name': entry.get('name')}
    if layered_puzzle_fingerprint == QUOTED_CONDITIONS_FINGERPRINT:
        out.update(family=('XCH', 'quoted conditions'), custody=('ANYONE', 'quoted conditions'),
                   puzzle_type=('XCH', 'held'), asset=('XCH', 'quoted conditions'),
                   held_by=(None, 'not known'), project=(CHIA_PROJECT, 'quoted conditions'),
                   project_dependencies=([], 'quoted conditions'))
        return out
    if layered_puzzle_fingerprint.startswith(SHAPE_FINGERPRINT_PREFIX):
        out.update(family=('UNKNOWN', 'unknown code'), custody=('UNKNOWN', 'unknown code'),
                   puzzle_type=(None, 'unknown code'), asset=(None, 'unknown code'),
                   held_by=(None, 'unknown code'), project=('unknown', 'unknown code'),
                   project_dependencies=([], 'unknown code'))
        return out
    layers = layer_hashes(layered_puzzle_fingerprint)
    fields = [CONF.KNOWN_PUZZLES.get(h, {}) for h in layers]

    # family: the outer layer. A layer with a family is a wrapper (skipped for the puzzle type
    # and the label) when it also wraps an inner puzzle (inner_arg); without one it is a contract
    # that keeps its own lineage (e.g. circuit's announcer), its family is its behavior
    family_layer = bool(fields) and 'family' in fields[0] and 'inner_arg' in fields[0]
    if 'family' in entry:
        out['family'] = (entry['family'], 'set')
    elif family_layer:
        out['family'] = (fields[0]['family'], 'layer 1')
    elif fields and 'family' in fields[0]:
        out['family'] = (fields[0]['family'], 'layer 1, own lineage')
    elif layers and layers[0] in CONF.KNOWN_PUZZLES:
        out['family'] = ('XCH', 'no family layer')
    else:
        # not XCH: an unknown outer layer may wrap the coin (a CAT or singleton build not in
        # the catalog)
        out['family'] = ('UNKNOWN', 'unknown outer layer')

    # custody: the innermost puzzle
    if 'custody' in entry:
        out['custody'] = (entry['custody'], 'set')
    elif layered_puzzle_fingerprint in _custody_cache:
        out['custody'] = _custody_cache[layered_puzzle_fingerprint]
    elif puzzle is not None:
        out['custody'] = _custody_cache[layered_puzzle_fingerprint] = walk_custody(puzzle)
    elif len(layers) == 1 and layers[0] in CONF.KNOWN_PUZZLES:
        out['custody'] = (fields[0].get('custody', 'CONTRACT'), 'layer 1')
    else:
        out['custody'] = (None, 'no example')

    # asset: the token the coin carries, from the outer layer's mod hash (never set by hand)
    out['asset'] = layers_asset(layers, out['family'][0])

    # type: the outermost purpose layer inside the family layer, else a vault (the vault rule),
    # else for a held coin its asset (a singleton with no purpose: SINGLETON)
    start = 1 if family_layer else 0
    inner = layers[start:]
    if is_store:
        out['puzzle_type'] = ('DATALAYER', 'DataLayer rule')
    elif 'puzzle_type' in entry:
        out['puzzle_type'] = (entry['puzzle_type'], 'set')
    else:
        found = next(((f['puzzle_type'], f'layer {i + 1}') for i, f in enumerate(fields)
                      if i >= start and 'puzzle_type' in f), None)
        if found:
            out['puzzle_type'] = found
        elif out['family'][0] == 'SINGLETON' and family_layer and inner[:2] == MIPS_PREFIX:
            out['puzzle_type'] = ('VAULT', 'vault rule')
        elif out['custody'][0] in HELD_CUSTODIES or out['custody'][0] == 'HIDDEN':
            # HIDDEN: someone holds it, its inner puzzle is only a hash (a revocable CAT)
            held = out['asset'][0] or (HELD_SINGLETON if out['family'][0] == 'SINGLETON' else None)
            out['puzzle_type'] = (held, 'held')
        else:
            out['puzzle_type'] = (None, 'app contract' if out['custody'][0] == 'CONTRACT' else 'not known')

    # held by: who owns the coin, when the layers show it (custody is what a spend needs).
    # VAULT: its innermost puzzle is the vault's MIPS custody around singleton_member, wherever
    # it is (XCH, a CAT, an NFT inside its NFT layers); the vault itself ends with its members
    # (1_of_n, m_of_n). It assumes the singleton is a vault: its launcher id is not followed
    if layers[-3:] == MIPS_PREFIX + [MIPS_SINGLETON_MEMBER_MOD_HASH]:
        out['held_by'] = ('VAULT', 'vault rule')
    elif layers == [P2_SINGLETON_OR_DELAYED_MOD_HASH]:
        out['held_by'] = ('POOL', 'pool contract rule')
    else:
        out['held_by'] = (None, 'not known')

    # project: the lead, the projects of the layers (owner_projects) with the strongest role
    # (app > framework > base); the other ones, without the base, are its dependencies
    projects = set()
    for h in layers:
        projects |= owner_projects(h)
    projects.discard(None)
    if 'project' in entry:
        out['project'] = (entry['project'], 'set')
    else:
        rank = max((PROJECT_ROLE_RANK.get(project_role(p), 2) for p in projects), default=0)
        lead = {p for p in projects if PROJECT_ROLE_RANK.get(project_role(p), 2) == rank}
        if rank == 0 and not all_layers_known(layered_puzzle_fingerprint):
            # only the base is known: the unknown layer may be an app's
            out['project'] = ('unknown', 'unknown layer')
        elif len(lead) == 1:
            out['project'] = (lead.pop(), 'layers')
        elif lead:
            out['project'] = (' + '.join(sorted(lead)), 'undecided')
        else:
            out['project'] = (CHIA_PROJECT, 'layers')
    leads = set((out['project'][0] or '').split(' + '))
    out['project_dependencies'] = (sorted(p for p in projects if p not in leads and project_role(p) != 'base'),
                                   'layers')
    return out


LABEL_SEPARATOR = ' '  # between the parts of a label made from the classification: XCH singleton
PROJECT_SEPARATOR = '/'  # after the project in front of a label: project ids hold '_', never '/'
SUBTYPE_SEPARATOR = ' · '  # before the subtype of a layer (its puzzle override "subtype"): plot NFT contract · pool member
UNKNOWN_SEPARATOR = ' + '  # before the unknown layers: NFT offer + ?30b4e407 ?0964de17
TAG_AUTO = '(auto)'  # every layer known, nothing set by a person
TAG_GUESS = '(guess)'  # a value guessed: a custody inferred from the code of an unknown puzzle, an unknown layer named by its code
GUESSED_ORIGINS = ('inferred', 'guessed')  # the origins of a custody that is a guess (walk_custody)
GUESS_PREFIX = '~'  # an unknown layer named by the code match: NFT offer + ~slot (guess)

# EXPLORING: tree system (internal/tree-system.md, T4): the code match names an unknown layer
# when it is a build of a catalog puzzle (code_match_kind 'match': not too small, not code found
# inside a much bigger puzzle) with at least half of its code found there (decided 2026-12-04)
CODE_GUESS_MIN_SHARE = 0.5
CODE_GUESSES = {}  # unknown mod hash -> the catalog puzzle it is guessed to be (SCAN.load_code_guesses)
CODE_GUESS_BODIES = {}  # the body of a guessed compiled mod -> its mod's guess: named only right after that mod


def code_guess(matches, subtrees: int):
    """The catalog puzzle an unknown mod is guessed to be, from its code matches [(other, share,
    jaccard)] and its size; None when no match is good enough"""
    best = [m for m in matches if code_match_kind(m[1], m[2], subtrees) == 'match' and m[1] >= CODE_GUESS_MIN_SHARE]
    return max(best, key=lambda m: m[1])[0] if best else None


def set_code_guesses(guesses: dict, bodies: dict = None) -> bool:
    """Replace the guesses and the bodies' guesses (in place); the labels are made again when
    they changed"""
    bodies = bodies or {}
    if guesses == CODE_GUESSES and bodies == CODE_GUESS_BODIES:
        return False
    for target, new in ((CODE_GUESSES, guesses), (CODE_GUESS_BODIES, bodies)):
        target.clear()
        target.update(new)
    bump_catalog_generation()
    return True


def without_auto_tag(label: str) -> str:
    """A label without the (auto) trust tag, the (guess) one kept: cni/CAT offer (auto) ->
    cni/CAT offer"""
    return label[:-len(TAG_AUTO) - 1] if label.endswith(f" {TAG_AUTO}") else label


def build_date(puzzle_hash: str) -> str:
    """The date of an old build of its lineage (not in the lineage's last commit), else ''"""
    build = CONF.KNOWN_PUZZLES.get(puzzle_hash, {}).get('build')
    return build['date'] if build and not build.get('current', True) else ''


def unknown_layer_names(layered_puzzle_fingerprint: str) -> list:
    """The layers that are not in the catalog, as the start of their hash: ?30b4e407; code that
    is not curried by its shape: ?d5791a20; one the code match names (CODE_GUESSES): ~slot. A
    name once (a compiled mod is two layers, the mod and its body: the body takes the mod's guess
    right after it, CODE_GUESS_BODIES, else it keeps its ?hash)"""
    out, last = [], None
    for h in layer_hashes(layered_puzzle_fingerprint):
        if h in CONF.KNOWN_PUZZLES or h == QUOTED_CONDITIONS_FINGERPRINT:
            last = None
            continue
        guess = CODE_GUESSES.get(h) or (CODE_GUESS_BODIES.get(h) if CODE_GUESS_BODIES.get(h) == last else None)
        out.append(f"{GUESS_PREFIX}{catalog_short_name(guess, ' ')}" if guess in CONF.KNOWN_PUZZLES
                   else f"?{h.removeprefix(SHAPE_FINGERPRINT_PREFIX)[:8]}")
        last = guess
    return list(dict.fromkeys(out))


def classification_label(c: dict, layered_puzzle_fingerprint: str) -> str:
    """The label of a combination (docs/classification.md, "The label"):
    - a name set by a person: the name as it is;
    - else what it is: type and custody (XCH singleton), or with no type the first known layer
      inside the family layer (atom_announcer), or with nothing known the family (CAT); the
      subtype of its layers (puzzle override) after a dot, the date of an old build;
    - the project in front (cni/CAT offer), not when a layer is unknown (it may be an app's);
    - the unknown layers after a +: NFT offer + ?30b4e407 ?0964de17, the one the code match
      names by the catalog puzzle it is guessed to be: NFT offer + ~slot;
    - a tag: (guess) when the label shows a custody that was guessed (inferred from the code of
      an unknown puzzle) or a layer named by the code match, (auto) when every layer is known
      and nobody checked it; none for a combination a person saved (VERIFIED), nor for unknown
      layers with nothing guessed (their ?hash says it)."""
    if c.get('name'):
        return c['name']
    fp = layered_puzzle_fingerprint
    layers = layer_hashes(fp)
    known = [h for h in layers if h in CONF.KNOWN_PUZZLES]
    unknown = unknown_layer_names(fp)
    fields = [CONF.KNOWN_PUZZLES.get(h, {}) for h in layers]
    puzzle_type, custody = value_label('puzzle_type', c['puzzle_type'][0]), value_label('custody', c['custody'][0])
    dates = []
    if puzzle_type:
        label = LABEL_SEPARATOR.join(p for p in (puzzle_type, custody) if p)
        # the build of the layer that gives the type, and of the innermost known layer (the center)
        origin = c['puzzle_type'][1]
        said = [layers[int(origin.split()[1]) - 1]] if origin.startswith('layer ') else []
        dates = [build_date(h) for h in dict.fromkeys(said + known[-1:])]
    else:
        start = 1 if fields and 'family' in fields[0] and 'inner_arg' in fields[0] else 0
        core = next((h for h in layers[start:] if h in CONF.KNOWN_PUZZLES), None)
        if core:
            label = catalog_name_parts(core)[1]
            dates = [build_date(core)]
        else:
            family = c['family'][0]
            label = value_label('family', family) if family and family != 'UNKNOWN' else ''
    subtypes = [CONF.KNOWN_PUZZLES[h]['subtype'] for h in known if CONF.KNOWN_PUZZLES[h].get('subtype')]
    label = LABEL_SEPARATOR.join(p for p in [label] + [d for d in dates if d] if p)
    label += ''.join(f"{SUBTYPE_SEPARATOR}{v}" for v in subtypes)
    project = c['project'][0]
    if not unknown and project and project != 'unknown' and label:
        label = f"{project_label(project)}{PROJECT_SEPARATOR}{label}"
    if unknown:
        label = f"{label}{UNKNOWN_SEPARATOR}{' '.join(unknown)}" if label else ' '.join(unknown)
    if ((puzzle_type and custody and c['custody'][1] in GUESSED_ORIGINS)  # the custody is in the label
            or any(name.startswith(GUESS_PREFIX) for name in unknown)):
        label += f" {TAG_GUESS}"
    elif not unknown and fp not in CONF.KNOWN_LAYERED_PUZZLES:
        label += f" {TAG_AUTO}"
    return label


def compare_to_known_puzzles(puzzle_hash):
    """Look up a puzzle hash in known puzzles, then in saved unknown puzzles. """
    if puzzle_hash == CURRIED_AGAIN:
        return CURRIED_AGAIN_NAME
    # Check against known puzzles first
    puzzle = CONF.KNOWN_PUZZLES.get(str(puzzle_hash), None)
    if puzzle is not None:
        return puzzle['name']

    # Check against previously saved unknown puzzles
    puzzle = CONF.UNKNOWN_PUZZLES.get(str(puzzle_hash), None)
    if puzzle is not None:
        return puzzle['name']

    return CONF.UNKNOWN_PUZZLE


# --- catalog files edited by hand ---------------------------------------------
# layered_puzzle_overrides.json, taxonomy_overrides.json, spend_bundle_overrides.json,
# spend_path_overrides.json and tail_overrides.json are in the
# repo and can be edited by hand while roto runs: a change on disk is reloaded
# (reload_catalog_files), and a save reads the file from disk and changes only its own entry
# (update_catalog_file), so nothing written by hand is lost. Both need CONF.LAYERED_PUZZLES_LOCK.

# --- the catalog builder (resources/puzzles/PUZZLECATALOGiller.py) -------------------------------
# Its state (check_catalog: its status step, in its own process) and its build and assemble (CatalogJob,
# in their own process, output in CONF.CATALOG_LOG). A new catalog is loaded when roto and the service
# start again.
CATALOG_SCRIPT = Path('resources/puzzles/PUZZLECATALOGiller.py')
# the states of a source that only a check of its repo's server says (kept by an offline check)
CATALOG_UPSTREAM_STATES = ('new commits upstream', 'upstream not reached', 'no clone')
CATALOG_TO_BUILD_STATES = ('never built', 'entry or engine changed', 'new commits upstream')


def read_catalog_status() -> dict:
    """The last check of the catalog (CONF.CATALOG_STATUS), None when there is none"""
    try:
        return json.loads(Path(CONF.CATALOG_STATUS).read_text())
    except (OSError, ValueError):
        return None


def check_catalog(upstream: bool = False, timeout: float = 300) -> dict:
    """The state of the catalog: the builder's status step, in its own process (nothing fetched,
    built or written; upstream: it asks each repo's server too). Written in CONF.CATALOG_STATUS. An
    offline check keeps the upstream state of a source from the last upstream check while its build
    is the same; upstream_at says when that check was"""
    out = subprocess.run([sys.executable, CATALOG_SCRIPT.name, 'status'] + (['--upstream'] if upstream else []),
                         cwd=CATALOG_SCRIPT.parent, capture_output=True, text=True, timeout=timeout)
    if out.returncode != 0:
        raise RuntimeError((out.stderr.strip().splitlines() or ['the status step failed'])[-1])
    status = json.loads(out.stdout.strip().splitlines()[-1])
    previous = read_catalog_status() or {}
    if upstream:
        status['upstream_at'] = status['checked_at']
    else:
        before = {s['name']: s for s in previous.get('sources', [])}
        for s in status['sources']:
            old = before.get(s['name'])
            if (s['state'] == 'built' and old and old.get('state') in CATALOG_UPSTREAM_STATES
                    and old.get('build') == s.get('build')):
                s['state'] = old['state']
        status['upstream_at'] = previous.get('upstream_at')
    UTILS.write_json_atomic(CONF.CATALOG_STATUS, status)
    return status


def catalog_to_build(status: dict) -> list:
    """The sources to build again: never built, entry or engine changed, new commits upstream"""
    return [s['name'] for s in (status or {}).get('sources', []) if s['state'] in CATALOG_TO_BUILD_STATES]


def catalog_summary(status: dict) -> str:
    """One line: what the catalog needs (the services overview, the service's status)"""
    if not status:
        return 'not checked yet'
    to_build, assemble = catalog_to_build(status), status.get('assemble')
    if not to_build and not assemble:
        return f"up to date ({len(status['sources'])} sources)"
    parts = []
    if to_build:
        parts.append(f"{len(to_build)} sources to build")
    if assemble:
        parts.append(f"to assemble: {assemble}")
    return ', '.join(parts)


class CatalogJob:
    """A build or an assemble of the catalog started from roto, in its own process (low priority),
    its output in CONF.CATALOG_LOG. One at a time"""

    def __init__(self):
        self.process = None
        self.step = None  # 'build' (build the sources, then assemble) or 'assemble'
        self.started_at = None
        self.returncode = None

    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def start(self, step: str, sources: list = None):
        """step 'build' with the sources to build (then the catalog is assembled), or 'assemble'"""
        if self.running():
            raise RuntimeError(f"a {self.step} runs already")
        args = [sys.executable, CATALOG_SCRIPT.name] + (['assemble'] if step == 'assemble' else
                                                        (['--source', *sources] if sources else []))
        log_path = Path(CONF.CATALOG_LOG).resolve()
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, 'a') as log:
            log.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} {step}"
                      + (f": {' '.join(sources)}" if sources else '') + "\n")
            log.flush()
            self.process = subprocess.Popen(args, cwd=CATALOG_SCRIPT.parent, stdin=subprocess.DEVNULL, stdout=log,
                                            stderr=subprocess.STDOUT, start_new_session=True,
                                            preexec_fn=lambda: os.nice(10))
        self.step, self.started_at, self.returncode = step, time.time(), None

    def poll(self):
        """The exit code once it has ended (None while it runs or before it ran)"""
        if self.process is not None and self.returncode is None:
            self.returncode = self.process.poll()
        return self.returncode

    def stop(self) -> str:
        """Stop the running catalog build or assemble process."""
        if not self.running():
            return "not running"
        try:
            pgid = os.getpgid(self.process.pid)
            os.killpg(pgid, signal.SIGTERM)
        except Exception:
            self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(os.getpgid(self.process.pid), signal.SIGKILL)
            except Exception:
                self.process.kill()
            self.process.wait(timeout=2)
        self.returncode = self.process.poll()
        return "catalog job stopped"

    @staticmethod
    def output(lines: int) -> list:
        """The last lines of CONF.CATALOG_LOG"""
        try:
            with open(CONF.CATALOG_LOG, 'rb') as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 20_000))
                text = f.read().decode('utf-8', errors='replace')
        except OSError:
            return []
        return [line for line in text.splitlines() if line.strip()][-lines:]


CATALOG_JOB = CatalogJob()


# path -> (mtime_ns, size) of the file as last loaded or written by roto
_catalog_file_stamps = {}


def _catalog_files():
    """(path, dict in memory) of the catalog files that are watched"""
    return ((CONF.LAYERED_PUZZLE_OVERRIDES_PATH, CONF.KNOWN_LAYERED_PUZZLES),
            (CONF.TAXONOMY_OVERRIDES_PATH, CONF.TAXONOMY),
            (CONF.SPEND_BUNDLE_OVERRIDES_PATH, CONF.SPEND_BUNDLE_OVERRIDES),
            (CONF.SOLUTION_ACTION_OVERRIDES_PATH, CONF.SOLUTION_ACTION_OVERRIDES),
            (CONF.TAIL_OVERRIDES_PATH, CONF.TAIL_OVERRIDES))


def _file_stamp(path):
    stat = os.stat(path)
    return stat.st_mtime_ns, stat.st_size


def _replace_in_place(target: dict, data: dict):
    """Update the dict in memory without replacing it, other modules keep a reference to it.
    No clear(): a reader in another thread never sees an empty catalog."""
    target.update(data)
    for key in [key for key in target if key not in data]:
        del target[key]


def reload_catalog_files():
    """Reload the catalog files changed on disk. Return the paths reloaded.
    A file that is not valid json (eg: an edit not finished) is skipped until it changes again."""
    reloaded = []
    with CONF.LAYERED_PUZZLES_LOCK:
        for path, target in _catalog_files():
            try:
                stamp = _file_stamp(path)
            except FileNotFoundError:
                continue
            last_stamp = _catalog_file_stamps.get(path)
            _catalog_file_stamps[path] = stamp
            if last_stamp is None or stamp == last_stamp:
                # first check: the file was just loaded by CONFtiller
                continue
            try:
                with open(path, 'r') as f:
                    data = json.load(f)
            except ValueError as e:
                logging(debug_logger, "DEBUG", f"CATALOG {path} is not valid json, keeping the previous version: {e}")
                continue
            _replace_in_place(target, data)
            reloaded.append(path)
    return reloaded


def update_catalog_file(path, target: dict, change):
    """Read the file from disk, apply change(data) and write it back, then update the dict
    in memory. change returns False when there is nothing to write.
    Raise ValueError if the file on disk is not valid json: it is never overwritten."""
    with open(path, 'r') as f:
        text = f.read()
    data = json.loads(text)
    if change(data) is False:
        _replace_in_place(target, data)
        return
    tmp_path = f"{path}.tmp"
    with open(tmp_path, 'w') as f:
        json.dump(data, f, indent=4)
        if text.endswith('\n'):
            f.write('\n')
    os.replace(tmp_path, path)  # a crash can not leave a truncated file
    _catalog_file_stamps[path] = _file_stamp(path)
    _replace_in_place(target, data)


# --- harvesting in batches: a backfill adds hundreds of entries, each write rewrites a whole
# (several MB) json file. Inside harvest_batch() the files are written once, at the end.
_harvest_batch_depth = 0
_harvest_dirty = set()  # paths to write when the batch ends
_harvest_batch_lock = threading.Lock()


def _write_harvest_file(path, data: dict):
    with _harvest_batch_lock:
        if _harvest_batch_depth:
            _harvest_dirty.add(path)
            return
    with open(path, 'w') as f:
        json.dump(data, f, indent=4)


@contextlib.contextmanager
def harvest_batch():
    global _harvest_batch_depth
    with _harvest_batch_lock:
        _harvest_batch_depth += 1
    try:
        yield
    finally:
        with _harvest_batch_lock:
            _harvest_batch_depth -= 1
            paths = set(_harvest_dirty) if _harvest_batch_depth == 0 else set()
            if paths:
                _harvest_dirty.clear()
        for path in paths:
            if path == CONF.UNKNOWN_PUZZLES_PATH:
                with CONF.UNKNOWN_PUZZLES_LOCK:
                    _write_harvest_file(path, CONF.UNKNOWN_PUZZLES)
            else:
                with CONF.UNKNOWN_LAYERED_PUZZLES_LOCK:
                    _write_harvest_file(path, CONF.UNKNOWN_LAYERED_PUZZLES)


# the generation of the catalog files: incremented when they change (reload, a name saved, a
# list edited), so the classifications cached by the screens are computed again
_catalog_generation = 0


def catalog_generation() -> int:
    return _catalog_generation


def bump_catalog_generation():
    global _catalog_generation
    _catalog_generation += 1


def save_layered_puzzle(layered_puzzle_fingerprint: str, sub_hashes: list, sub_names: list):
    """Save a layer combination with an unknown layer in puzzle_harvesting/layered_puzzles.json,
    named unknown_layered_NN, and return its name. A combination whose layers are all known is
    not saved: its classification comes from its layers (classify_fingerprint).
    The catalog (catalog/overrides/layered_puzzle_overrides.json) is written only when the user saves a name."""
    with CONF.UNKNOWN_LAYERED_PUZZLES_LOCK:
        target = CONF.UNKNOWN_LAYERED_PUZZLES
        if layered_puzzle_fingerprint in target:
            return target[layered_puzzle_fingerprint]['name']
        numbers = [int(e['name'].rsplit('_', 1)[-1]) for e in target.values()
                   if e.get('name', '').startswith('unknown_layered_') and e['name'].rsplit('_', 1)[-1].isdigit()]
        name = f"unknown_layered_{max(numbers, default=0) + 1:02d}"
        target[layered_puzzle_fingerprint] = {'name': name, 'sub_puzzle_hashes': sub_hashes, 'sub_puzzle_names': sub_names}
        # local file, only roto writes it
        _write_harvest_file(CONF.UNKNOWN_LAYERED_PUZZLES_PATH, target)
        return name


def harvest_unknown(layered_puzzle_fingerprint: str, sub_puzzle_hashes: list, puzzle: PyProgram):
    """Put a combination with an unknown layer in puzzle_harvesting/: the combination in
    layered_puzzles.json (unknown_layered_NN) and its unknown puzzles in puzzles.json
    (unknown_puzz_NN, by unroll_puzzle_to_nodes). Called by the scanners for the fingerprints they
    see first; a known or named combination, or one already harvested, is skipped.
    Return True if something was added."""
    if (layered_puzzle_fingerprint in CONF.KNOWN_LAYERED_PUZZLES or layered_puzzle_fingerprint in CONF.UNKNOWN_LAYERED_PUZZLES
            or not unknown_layer_hashes(layered_puzzle_fingerprint)):
        return False
    unroll_puzzle_to_nodes(puzzle)  # saves the unknown puzzles
    save_layered_puzzle(layered_puzzle_fingerprint, sub_puzzle_hashes, [compare_to_known_puzzles(h) for h in sub_puzzle_hashes])
    return True


def compare_unrolled_puzzle_to_known_layered_puzzles(sub_puzzle_hashes: list, puzzle: PyProgram = None):
    """(puzzle type, label) of a layer combination: its derived type ('-' when it has none) and
    its label (classification_label). A combination with an unknown layer that is not in the
    catalog is saved in puzzle_harvesting/layered_puzzles.json (its local name is not the label).
    puzzle: the puzzle reveal, for the custody."""
    layered_puzzle_fingerprint = '|'.join(sub_puzzle_hashes)
    named = layered_puzzle_fingerprint in CONF.KNOWN_LAYERED_PUZZLES and CONF.KNOWN_LAYERED_PUZZLES[layered_puzzle_fingerprint].get('name')
    if not named and unknown_layer_hashes(layered_puzzle_fingerprint) \
            and layered_puzzle_fingerprint not in CONF.UNKNOWN_LAYERED_PUZZLES:
        save_layered_puzzle(layered_puzzle_fingerprint, sub_puzzle_hashes,
                            [compare_to_known_puzzles(h) for h in sub_puzzle_hashes])
    c = classify_fingerprint(layered_puzzle_fingerprint, puzzle)
    return value_label('puzzle_type', c['puzzle_type'][0]) or '-', classification_label(c, layered_puzzle_fingerprint)


def auto_label(layered_puzzle_fingerprint: str, puzzle: PyProgram = None) -> str:
    """The label a combination gets from its layers only: without the name and the overrides a
    person saved in layered_puzzle_overrides.json (classify_fingerprint overrides=False). The
    coin view shows it under the puzzle name, to see what the code makes of a puzzle"""
    c = classify_fingerprint(layered_puzzle_fingerprint, puzzle, overrides=False)
    return classification_label(c, layered_puzzle_fingerprint)


def print_tree_path(path: list, level):
    text = f'lev: {level} | '
    for i in path:
        if len(i) == 0:
            text += "()"
        else:
            text += f"({i[0]}_{i[1]}), "
    return text


def save_unknown_puzzle(puzzle_hash: str, puzzle: PyProgram, example: str = None):
    """Save an unknown puzzle to unknown_puzzle.json if not already present."""
    with CONF.UNKNOWN_PUZZLES_LOCK:
        if puzzle_hash in CONF.KNOWN_PUZZLES or puzzle_hash in CONF.UNKNOWN_PUZZLES:
            return

        max_num = 0
        for entry in CONF.UNKNOWN_PUZZLES.values():
            name = entry.get('name', '')
            if name.startswith('unknown_puzz_'):
                try:
                    num = int(name.split('_')[-1])
                    if num > max_num:
                        max_num = num
                except ValueError:
                    pass

        new_num = max_num + 1
        unique_name = f"unknown_puzz_{new_num:02d}"

        entry = {
            "file_name": None,
            "name": unique_name,
            "puzzle_hash": puzzle_hash,
            "clvm": None,
            "bytecode": "0x" + bytes(puzzle).hex(),
            "bytecode_disassembled": rs_disassemble(bytes(puzzle))
        }
        if example is not None:
            entry["example_curried_instance"] = example

        CONF.UNKNOWN_PUZZLES[puzzle_hash] = entry
        _write_harvest_file(CONF.UNKNOWN_PUZZLES_PATH, CONF.UNKNOWN_PUZZLES)


G1_INFINITY = bytes(G1Element())  # c0 followed by 47 zero bytes
TIMESTAMP_RANGE = (1_500_000_000, 2_500_000_000)  # an int in this range is shown also as a date


def puzzle_hash_to_address(puzzle_hash: bytes) -> str:
    from chia.util.bech32m import encode_puzzle_hash
    return encode_puzzle_hash(bytes32(puzzle_hash), CONF.ADD_PREFIX)


CHAIN_CHECKING = 'checking the chain...'


def chain_lookup_hash(hash_hex: str) -> str:
    """What 32 bytes are on chain: a coin id (asked to the node), the puzzle hash or the hint
    of some coin (looked up in the node DB: the node answers with every coin record, 87,000 for a pool).
    Empty if nothing is known about them. Run it in a thread"""
    found = []
    try:
        record = RPC.call_rpc_node('get_coin_record_by_name', name='0x' + hash_hex)
    except Exception:
        record = None  # not a coin id: the node answers with an error
    if record:
        spent = (f"spent at height {record['spent_block_index']:,}" if record.get('spent')
                 else 'unspent')
        found.append(f"coin id: {UTILS.xch_amount(record['coin']['amount'])} XCH, created at height "
                     f"{record['confirmed_block_index']:,}, {spent}")
    value = bytes.fromhex(hash_hex)
    conn = sqlite3.connect(CONF.DB_BLOCKCHAIN_RO, uri=True, timeout=CONF.SQL_TIMEOUT)
    try:
        coins = conn.execute("SELECT 1 FROM coin_record WHERE puzzle_hash = ? LIMIT 1", (value,)).fetchone()
        hinted = conn.execute("SELECT 1 FROM hints WHERE hint = ? LIMIT 1", (value,)).fetchone()
    finally:
        conn.close()
    if coins:
        found.append(f"address: {puzzle_hash_to_address(value)}")
    if hinted:
        found.append("hint")
    return ' | '.join(found)


def unknown_hashes_in_arg(arg: PyProgram, cat_names: dict = None) -> list:
    """The 32 byte atoms of a curried arg (also inside a list) that are not a known puzzle
    or a CAT asset id: the ones to look up on chain with chain_lookup_hash"""
    hashes, stack = [], [arg]
    while stack:
        n = stack.pop()
        if n.pair is not None:
            # a curried or known puzzle is not data
            if compare_to_known_puzzles(n.get_tree_hash().hex()) != CONF.UNKNOWN_PUZZLE:
                continue
            if n.uncurry()[0] != n:
                continue
            stack += [PyProgram.to(n.pair[1]), PyProgram.to(n.pair[0])]
        elif len(n.atom) == 32:
            h = n.atom.hex()
            if compare_to_known_puzzles(h) == CONF.UNKNOWN_PUZZLE and h not in (cat_names or {}):
                hashes.append(h)
    return hashes


def _short_atom_type(atom: bytes, cat_names: dict = None, chain: dict = None) -> str:
    """Type of an atom in a few words, with what it is when known (for lists)"""
    kind, meaning = _describe_atom(atom, cat_names, chain)
    if not meaning or meaning == CHAIN_CHECKING or kind != 'hash 32':
        return kind
    if meaning.startswith(('mod or puzzle: ', 'CAT asset id: ')):
        return f"{kind} = {meaning.split(': ', 1)[1]}"
    # on chain: only what it is (coin id, address, hint), the details are too long for a list
    return f"{kind} = " + ', '.join(part.split(':')[0].split(' of ')[0] for part in meaning.split(' | '))


def _describe_atom(atom: bytes, cat_names: dict = None, chain: dict = None):
    size = len(atom)
    if size == 0:
        return 'nil', ''
    if size == 32:
        name = compare_to_known_puzzles(atom.hex())
        if name != CONF.UNKNOWN_PUZZLE:
            return 'hash 32', f"mod or puzzle: {name}"
        cat = (cat_names or {}).get(atom.hex())
        if cat:
            return 'hash 32', f"CAT asset id: {cat}"
        # looked up on chain by the screen: None while it runs, '' if nothing was found
        found = (chain or {}).get(atom.hex(), '')
        return 'hash 32', CHAIN_CHECKING if found is None else found
    if size == 48:
        if atom == G1_INFINITY:
            # a valid point, but no key: anyone can sign for it
            return 'pubkey 48', 'infinity point (empty key)'
        try:
            G1Element.from_bytes(atom)
            return 'pubkey 48', 'valid BLS public key'
        except Exception:
            return 'bytes 48', 'not a valid BLS public key'
    if size == 96:
        try:
            G2Element.from_bytes(atom)
            return 'signature 96', 'valid BLS signature'
        except Exception:
            return 'bytes 96', 'not a valid BLS signature'
    if size >= 3 and all(32 <= b < 127 for b in atom):
        return 'text', atom.decode()
    if size <= 8:
        value = int.from_bytes(atom, 'big', signed=True)
        if TIMESTAMP_RANGE[0] <= value <= TIMESTAMP_RANGE[1]:
            return 'int', f"{value:,}, as date: {UTILS.timestamp_to_date(value)}"
        return 'int', f"{value:,}"
    return f"bytes {size}", ''


def describe_curried_arg(arg: PyProgram, cat_names: dict = None, chain: dict = None):
    """Return (type, meaning) of a curried arg: hash 32 (with the name of a known mod, the
    CAT name of an asset id, or what it is on chain), pubkey 48, signature 96, int, text, list,
    puzzle (a curried puzzle or a known one).
    cat_names: asset id hex -> 'name (TICKER)'
    chain: hash hex -> chain_lookup_hash result, None while the lookup runs"""
    if arg.pair is None:
        return _describe_atom(arg.atom, cat_names, chain)

    arg_hash = program_hash(arg)
    name = compare_to_known_puzzles(arg_hash.hex())
    # a known puzzle keeps its name: uncurry also splits a puzzle that is not curried,
    # e.g. settlement payments `(a (q . code) 1)` gives its code as a mod with no args
    if name == CONF.UNKNOWN_PUZZLE:
        mod, _ = arg.uncurry()
        if mod is not arg:
            name = compare_to_known_puzzles(program_hash(mod).hex())
    if name != CONF.UNKNOWN_PUZZLE:
        return 'puzzle', f"{name}, address: {puzzle_hash_to_address(arg_hash)}"

    # a list (or pairs): the type of its first atoms
    items, node = 0, arg
    while node.pair is not None:
        items += 1
        node = node.pair[1]
    kind = f"list ({items})" if node.atom == b'' else 'pairs'
    atoms, stack = [], [arg]
    while stack and len(atoms) < 5:
        n = stack.pop()
        if n.pair is not None:
            stack += [n.pair[1], n.pair[0]]
        else:
            atoms.append(n.atom)
    leaves = [_short_atom_type(a, cat_names, chain) for a in atoms if a != b'']
    return kind, ', '.join(leaves) + (', ...' if stack else '')


def unroll_puzzle_to_nodes(puzzle: PyProgram, level: int = 0, array: list = None, path: list = None):
    """Recursive function to uncurry a puzzle to list all the puzzles used and their parameters"""
    if array is None:
        array = []
    if path is None:
        path = [('L',0)]


    puzzle_hash = puzzle.get_tree_hash().hex()
    puzzle_name = compare_to_known_puzzles(puzzle_hash)

    mod, curried_args = puzzle.uncurry()
    mod_hash = mod.get_tree_hash().hex()
    mod_name = compare_to_known_puzzles(mod_hash)

    level += 1

    # Base structure for this node
    node = {
        "level": level,
        "path": print_tree_path(path, level),
        "is_curried": None,
        "hash": None,
        "puzz_name": None,
        "disassembly": None,
        "puzzle_hash": puzzle_hash,  # hash of the puzzle at this level, curried args included
        "args": [],
        "arg_hex": []  # the curried args serialized, for describe_curried_arg
    }

    if mod != puzzle and puzzle_name == CONF.UNKNOWN_PUZZLE:
        node['is_curried'] = True
        node['hash'] = mod_hash
        node['puzz_name'] = mod_name
        node['disassembly'] = disassemble_puzzle(bytes(mod))  # should we put the disassembly of the mod?
        base_hash = known_base_of(mod) if mod_name == CONF.UNKNOWN_PUZZLE else None
        if base_hash is not None:
            # a known puzzle curried again: not an unknown puzzle, it is not saved
            node['puzz_name'] = f"{compare_to_known_puzzles(base_hash)}, curried again"

        # Save unknown template with an example curried instance
        if mod_name == CONF.UNKNOWN_PUZZLE and base_hash is None:
            save_unknown_puzzle(
                mod_hash,
                mod,
                example=disassemble_puzzle(bytes(puzzle))
            )

        # Recursively capture arguments and store in the node
        count = 0
        for arg in curried_args.as_iter():
            node["arg_hex"].append(bytes(arg).hex())
            arg_hash = arg.get_tree_hash().hex()
            arg_name = compare_to_known_puzzles(arg_hash)
            if arg_name != CONF.UNKNOWN_PUZZLE:
                node["args"].append(arg_name)
            else:
                sub_mod, sub_curried_args = arg.uncurry()
                if sub_mod != arg:
                    sub_mod_hash = sub_mod.get_tree_hash().hex()
                    sub_mod_name = compare_to_known_puzzles(sub_mod_hash)
                    node["args"].append(sub_mod_name)
                else:
                    node["args"].append(disassemble_puzzle(bytes(arg)))
            count += 1

        array.append(node)

        # Check if the mod itself can be uncurried further
        # here add the number
        mod2, curried_args2 = mod.uncurry()
        if mod2 != mod and node['puzz_name'] == CONF.UNKNOWN_PUZZLE:
            new_path = path + [('LL', 0)]
            unroll_puzzle_to_nodes(mod, level, array=array, path=new_path)

        # scan again the args to launch the recursion
        # here add the letters
        for n, arg in enumerate(curried_args.as_iter()):
            current_path = path.copy()
            arg_hash = arg.get_tree_hash().hex()
            arg_name = compare_to_known_puzzles(arg_hash)
            sub_mod, sub_curried_args = arg.uncurry()
            if sub_mod != arg:
                sub_mod_hash = sub_mod.get_tree_hash().hex()
                sub_mod_name = compare_to_known_puzzles(sub_mod_hash)
                # remove last level and fo to the right
                current_path.pop(-1)
                ## TODO move this if at the beginning of unroll_puzzle_to_nodes by
                ## passing the path without [(L, 0)]
                if arg_name != CONF.UNKNOWN_PUZZLE:
                    new_path = current_path + [('R',n)] + [()]
                else:
                    new_path = current_path + [('R',n)] + [('L', 0)]
                unroll_puzzle_to_nodes(arg, level, array=array, path=new_path)

    elif puzzle_name != CONF.UNKNOWN_PUZZLE:
        node['is_curried'] = False
        node['hash'] = puzzle_hash
        node['puzz_name'] = puzzle_name
        node['disassembly'] = disassemble_puzzle(bytes(puzzle))

        array.append(node)

    else:
        # Non-curried unknown puzzle
        node['is_curried'] = False
        node['hash'] = puzzle_hash
        node['puzz_name'] = puzzle_name
        node['disassembly'] = disassemble_puzzle(bytes(puzzle))

        array.append(node)
        save_unknown_puzzle(puzzle_hash, puzzle)

    return array


# --- the solution of a spend: its items (option 1) and its arguments named by the layers (option 2)
SOLUTION_INNER_NAMES = ('inner_puzzle_solution', 'inner_solution', 'solution')  # the part for the next layer


@dataclass
class ModParams:
    """The parameters of a Chialisp mod: items (a name, or a ModParams for a nested pattern) and
    rest (the name after '.', or None)"""
    items: list
    rest: str = None

    def text(self) -> str:
        inner = ' '.join(i.text() if isinstance(i, ModParams) else i for i in self.items)
        return f"({inner}{' . ' + self.rest if self.rest else ''})"


def chialisp_forms(source: str) -> list:
    """The forms of a Chialisp source, as nested lists of tokens (comments and strings skipped)"""
    tokens = []
    for line in source.splitlines():
        line = re.sub(r'"[^"]*"', ' "" ', line).split(';', 1)[0]
        tokens += line.replace('(', ' ( ').replace(')', ' ) ').split()
    stack = [[]]
    for token in tokens:
        if token == '(':
            stack.append([])
        elif token == ')':
            if len(stack) > 1:
                done = stack.pop()
                stack[-1].append(done)
        else:
            stack[-1].append(token)
    return stack[0]


def mod_params(source: str):
    """The parameters of the first (mod ...) of a Chialisp source: a name (the whole
    environment), a ModParams, or None without a mod"""
    def find(forms):
        for form in forms:
            if isinstance(form, list):
                if form and form[0] == 'mod' and len(form) > 1:
                    return form[1]
                found = find(form)
                if found is not None:
                    return found
        return None

    def build(form):
        if not isinstance(form, list):
            return form
        if '.' in form:
            i = form.index('.')
            return ModParams([build(f) for f in form[:i]], form[i + 1] if i + 1 < len(form) else None)
        return ModParams([build(f) for f in form])

    found = find(chialisp_forms(source or ''))
    return None if found is None else build(found)


def solution_items(solution: PyProgram) -> list:
    """Option 1: the items of a solution as (label, program): arg 0, arg 1... and the rest of a
    list that does not end in nil. A solution that is an atom is one item"""
    if not solution.listp():
        return [('solution', solution)]
    items, n = [], 0
    while solution.listp():
        items.append((f"arg {n}", solution.first()))
        solution = solution.rest()
        n += 1
    if solution.atom:
        items.append(('rest', solution))
    return items


def name_solution(params, curried: int, solution: PyProgram):
    """The arguments of a solution named by the mod's parameters, after its curried ones: a list
    of (name, program), or None when the parameters can not be split there (one name for the
    whole environment of a curried mod, fewer parameters than curried arguments)"""
    if isinstance(params, str):
        return [(params, solution)] if curried == 0 else None
    if curried > len(params.items):
        return None
    out = []
    for p in params.items[curried:]:
        if not solution.listp():
            break  # the solution is shorter: the other parameters are nil
        out.append((p.text() if isinstance(p, ModParams) else p, solution.first()))
        solution = solution.rest()
    if params.rest:
        out.append((params.rest, solution))
    elif solution.listp() or solution.atom:
        out += [(f"extra {n}", item) for n, (_, item) in enumerate(solution_items(solution))]
    return out


def node_children(nodes: list, i: int) -> list:
    """The layers right inside layer i of unroll_puzzle_to_nodes (the next ones a level deeper,
    up to the next one at its level or above)"""
    children = []
    for j in range(i + 1, len(nodes)):
        if nodes[j]['level'] <= nodes[i]['level']:
            break
        if nodes[j]['level'] == nodes[i]['level'] + 1:
            children.append(j)
    return children


def curried_param_name(params, child: dict) -> str:
    """The name of the curried parameter a layer is in, from its path (its last R_n: the index of
    the curried argument in its parent); '' when it is not known"""
    found = re.findall(r'\(R_(\d+)\)', child.get('path') or '')
    if not found or not isinstance(params, ModParams):
        return ''
    n = int(found[-1])
    item = params.items[n] if n < len(params.items) else None
    return item if isinstance(item, str) else ''


def solution_by_layer(nodes: list, solution: PyProgram) -> tuple:
    """Option 2: the solution split by the layers of the puzzle (unroll_puzzle_to_nodes), from the
    outer one: each layer's arguments named by its mod's parameters (the Chialisp source in the
    catalog), and the part named like SOLUTION_INNER_NAMES goes to the layer inside. Returns
    (layers, note): layers a list of (node index, [(name, program)], named), named False when the
    arguments are numbered (no source, a puzzle curried again, unknown); note says where it
    stopped, or None when every layer got its part. A guess by the names: a puzzle that builds
    its inner solution in code is split wrong"""
    layers, i = [], 0
    while nodes and i is not None:
        node = nodes[i]
        entry = CONF.KNOWN_PUZZLES.get(node['hash'] or '', {}) if node.get('hash') else {}
        params = mod_params(CONF.catalog_clvm(node['hash'])) if entry else None
        named = name_solution(params, len(node['args']), solution) if params is not None else None
        if named is None:
            layers.append((i, solution_items(solution), False))
            reason = 'no Chialisp source in the catalog' if params is None else 'its parameters do not split there'
            rest = len(nodes) - i - 1
            return layers, (f"the arguments of ({i}) are numbered: {reason}" +
                            (f"; the {rest} layer{'s' if rest > 1 else ''} inside {'are' if rest > 1 else 'is'} not followed"
                             if rest else ''))
        layers.append((i, named, True))
        children = node_children(nodes, i)
        if not children:
            return layers, None
        if len(children) > 1:
            # more puzzles curried in (an NFT ownership layer: TRANSFER_PROGRAM and INNER_PUZZLE):
            # the one whose curried parameter is named like an inner puzzle
            inner_children = [j for j in children if 'inner' in curried_param_name(params, nodes[j]).lower()]
            if len(inner_children) != 1:
                return layers, f"({i}) has {len(children)} puzzles inside: which one gets the solution is not known"
            children = inner_children
        inner = next((value for name in SOLUTION_INNER_NAMES for n, value in named if n == name), None)
        if inner is None:  # another name of it (did_innerpuz: my_amount_or_inner_solution)
            inner = next((value for n, value in named if 'inner' in n and 'solution' in n), None)
        if inner is None:
            return layers, f"no argument of ({i}) is named like an inner solution: the layers inside are not followed"
        solution, i = inner, children[0]
    return layers, None


def is_puzzle_hash_atom(program: PyProgram) -> bool:
    """An atom of 32 bytes: a puzzle hash (an inner puzzle revealed only in the solution). A
    shorter atom is code: the program `5` returns the second element of the solution"""
    return program.atom is not None and len(program.atom) == 32


def _inner_uncurried_hash(base_hash: str, args: list):
    """The hash of the inner puzzle (inner_arg) of a known layer when it is not curried: a
    known puzzle, or code not in the catalog; None when it is curried (the recursion records
    it), a puzzle hash, or there is no inner puzzle. base_hash, args: as uncurry_fully gives them"""
    inner_arg = CONF.KNOWN_PUZZLES[base_hash].get('inner_arg')
    if not inner_arg or inner_arg > len(args):
        return None
    inner = args[inner_arg - 1]
    if is_puzzle_hash_atom(inner) or inner.uncurry()[0] != inner:
        return None
    return inner.get_tree_hash().hex()


# --- Trees ------------------------------------------------------------------------------------
# EXPLORING: tree system (internal/tree-system.md, docs/tree-system.md). How a puzzle is peeled
# into layers, and how unknown code is compared with the catalog:
# - the layer tree of a layered puzzle: a node per layer, its children the curried arguments that
#   are layers, each with its position. The layered puzzle fingerprint is this tree flattened
#   (its labels in pre-order); the tree fingerprint keeps the structure:
#   singleton(2=nft_state(4=nft_ownership(3=transfer_program,4=p2))), with hashes as labels;
# - the code tree of a puzzle mod (a normal puzzle: one program, not curried): every node of the
#   clvm tree has a hash, computed like a puzzle hash. Two builds of the same source share most
#   of their subtrees, so two mods are compared by the subtrees they share.
# The trees of the puzzles seen and the code index are in the puzzles DB (SCANtiller, tree_index).

MOD_POSITION = 'm'  # the position of the known puzzle under a '+', or of the mod of an unknown curried mod


def layer_tree(puzzle: PyProgram, inner_uncurried_hash: str = None, mods: dict = None):
    """(label, [(position, child), ...]) of a puzzle, or None when it is not curried and not
    known. Its labels in pre-order are the layered puzzle fingerprint (puzzle_layers). label: a mod hash, '+' (a known puzzle curried again),
    quoted_conditions or shape_...; position: the curried argument, from 1, or MOD_POSITION.
    mods: filled with label -> the program of every unknown mod met, also one that uncurries
    again: a mod compiled with functions or constants has the form of a curried one, and the
    walk cuts it in body and table, so the whole mod is kept for the code match"""
    puzzle_hash = program_hash(puzzle).hex()
    if puzzle_hash in CONF.KNOWN_PUZZLES:
        return (puzzle_hash, [])
    mod, curried_args = puzzle.uncurry()
    if mod == puzzle:
        return None
    mod_hash = program_hash(mod).hex()
    mod_is_known = mod_hash in CONF.KNOWN_PUZZLES
    mod_is_curried = mod.uncurry()[0] != mod
    curried_again = not mod_is_known and known_base_of(mod) is not None
    label = CURRIED_AGAIN if curried_again else mod_hash
    if mods is not None and not mod_is_known and not curried_again:
        mods.setdefault(mod_hash, mod)
    if inner_uncurried_hash is None:
        if mod_is_known:
            inner_uncurried_hash = _inner_uncurried_hash(mod_hash, list(curried_args.as_iter()))
        elif curried_again:
            inner_uncurried_hash = _inner_uncurried_hash(*uncurry_fully(puzzle))
    children = []
    if mod_is_curried and not mod_is_known:
        children.append((MOD_POSITION, layer_tree(mod, inner_uncurried_hash, mods)))
    for n, arg in enumerate(curried_args.as_iter()):
        if arg.uncurry()[0] != arg:
            child = layer_tree(arg, mods=mods)
            if child is not None:
                children.append((n + 1, child))
        elif (inner_uncurried_hash is not None and not is_puzzle_hash_atom(arg)
              and program_hash(arg).hex() == inner_uncurried_hash):
            if inner_uncurried_hash in CONF.KNOWN_PUZZLES:
                children.append((n + 1, (inner_uncurried_hash, [])))
            else:
                children.append((n + 1, (uncurried_code_fingerprint(arg), [])))
    return (label, children)


def tree_of_puzzle(puzzle: PyProgram, mods: dict = None):
    """The layer tree of any puzzle: a puzzle that is not curried and not known is one node,
    its uncurried code fingerprint (as SCAN.classify_puzzle)"""
    tree = layer_tree(puzzle, mods=mods)
    if tree is None or (not tree[1] and tree[0] not in CONF.KNOWN_PUZZLES and tree[0] != CURRIED_AGAIN
                        and tree[0] == program_hash(puzzle).hex()):
        return (uncurried_code_fingerprint(puzzle), [])
    return tree


def flat(tree) -> list:
    """The labels in pre-order: the layers of the layered puzzle fingerprint"""
    return [tree[0]] + [label for _, child in tree[1] for label in flat(child)]


def puzzle_layers(puzzle: PyProgram, mods: dict = None) -> tuple:
    """(names, hashes) of the layers of a puzzle, from its layer tree in pre-order.
    '|'.join(hashes) is its layered puzzle fingerprint. A puzzle
    not curried and not known is one layer, its uncurried code fingerprint. mods: as layer_tree"""
    hashes = flat(tree_of_puzzle(puzzle, mods))
    names = [code_fingerprint_name(h) or compare_to_known_puzzles(h) for h in hashes]
    return names, hashes


def nodes(tree):
    yield tree
    for _, child in tree[1]:
        yield from nodes(child)


def tree_fingerprint(tree, positions: bool = True) -> str:
    """The tree as text: label(position=child,...)"""
    label, children = tree
    if not children:
        return label
    return label + '(' + ','.join((f"{p}=" if positions else '') + tree_fingerprint(c, positions) for p, c in children) + ')'


def parse_tree_fingerprint(text: str):
    """The tree of a tree fingerprint"""
    def node(i):
        j = i
        while j < len(text) and text[j] not in '(),':
            j += 1
        label, children = text[i:j], []
        if j < len(text) and text[j] == '(':
            j += 1
            while True:
                k = text.index('=', j)
                position = text[j:k]
                child, j = node(k + 1)
                children.append((position if position == MOD_POSITION else int(position), child))
                if text[j] == ')':
                    j += 1
                    break
                j += 1  # ','
        return (label, children), j
    return node(0)[0]


def catalog_name_parts(puzzle_hash: str) -> tuple:
    """(folders, short name) of a catalog puzzle, the parts of its name
    --<project tag>-<folders>-<short name>, as the builder wrote them (fields "folders",
    "short_name": a file stem may have a -, genesis-by-coin-id-with-0); split from the name for a
    catalog written before those fields"""
    entry = CONF.KNOWN_PUZZLES[puzzle_hash]
    if 'short_name' in entry:
        return entry.get('folders') or [], entry['short_name']
    *folders, short_name = entry['name'].lstrip('-').split('-')[1:]
    return folders, short_name


def catalog_short_name(puzzle_hash: str, separator: str = None) -> str:
    """The short name of a catalog puzzle (field "short_name": the file stem), with the date of
    its build when it is an old one of its lineage: 'slot', 'slot (2025-07-26)', or with a
    separator 'slot 2025-07-26'. A lineage is one file of a source followed through its history,
    its builds share the name (catalog field "build")"""
    name = catalog_name_parts(puzzle_hash)[1]
    date = build_date(puzzle_hash)
    if date and separator is not None:
        return f"{name}{separator}{date}"
    return f"{name} ({date})" if date else name


def label_name(label: str) -> str:
    """A short readable name of a tree label"""
    if label == CURRIED_AGAIN:
        return '+'
    if label.startswith(CURRIED_AGAIN):
        return '+' + label_name(label[1:])
    name = code_fingerprint_name(label)
    if name:
        return name
    if label in CONF.KNOWN_PUZZLES:
        return catalog_short_name(label)
    return '?' + label[:8]


def label_project_name(label: str) -> str:
    """The name of a tree label with the project tag in front for a catalog puzzle,
    e.g. 'slot_machine: slot': short names are shared by puzzles of different projects"""
    if label in CONF.KNOWN_PUZZLES:
        tag = CONF.KNOWN_PUZZLES[label]['name'].lstrip('-').split('-')[0]
        return f"{project_label(tag)}: {label_name(label)}"
    if label.startswith(CURRIED_AGAIN) and label[1:] in CONF.KNOWN_PUZZLES:
        return '+' + label_project_name(label[1:])
    return label_name(label)


def tree_text(tree) -> str:
    """The tree with names in place of hashes, to read"""
    label, children = tree
    return label_name(label) + ('(' + ', '.join(f"{p}={tree_text(c)}" for p, c in children) + ')' if children else '')


def collapse_curried_mods(tree, compiled=None):
    """The tree with an unknown mod curried twice or more as one node, '+<the mod not curried>',
    as '+' does for a known puzzle. The current walk records the once-curried program as a layer
    of its own, and its hash changes with the data: two instances of the same contract get
    different labels. Collapsed, they are the same tree.
    compiled: mod hash -> label of the unknown mods that are compiled mods, not curried ones
    (compiled_mod_notes): the walk cut such a mod in body and table, its node loses the body and
    gets that label, its own hash (the node it will have once it is in the catalog), or '+' and
    the most spent mod of the builds whose tables differ only in their atoms"""
    compiled = compiled or {}
    label, children = tree
    while children and children[0][0] == MOD_POSITION and label != CURRIED_AGAIN:
        mod_label, mod_children = children[0][1]
        if label in compiled:
            label = compiled[label]
            children = mod_children + children[1:]
            break
        label = mod_label if mod_label.startswith(CURRIED_AGAIN) else CURRIED_AGAIN + mod_label
        children = mod_children + children[1:]
    return (label, [(p, collapse_curried_mods(c, compiled)) for p, c in children])


# A compiled mod or a curried one. Currying gives (a (q . MOD) (c (q . DATA) 1)); the compiler
# gives the same form to a mod with functions or constants, (a (q . BODY) (c (q . TABLE) 1)).
# The function rule tells them apart: BODY calls a function of TABLE and gives it the table
# again, (a PATH (c 2 ...)), which curried data is never given. Measured 2026-11-24
# (internal/tree-system.md): 3,816 of 4,202 compiled catalog mods, 2 false of 28 real curries.
# The constants rule (a table of opcodes and hashes) is weaker: it only gives a "maybe".

def compiled_form(mod: PyProgram):
    """(BODY, TABLE) of a mod of the compiled form whose BODY is not curried, else None"""
    body, args = mod.uncurry()
    # uncurry gives the program itself when it is not curried: `is`, a deep == costs a walk of both
    if body is mod or body.uncurry()[0] is not body:
        return None
    args = list(args.as_iter())
    if len(args) != 1 or args[0].pair is None:
        return None
    return body, args[0]


def calls_function_table(body: PyProgram) -> bool:
    """True when body calls (a EVEN_PATH (c 2 ...)) in its own environment: a function taken
    from the table (argument 2), given the table again. Quoted code is not entered, except the
    two branches of an if, (a (i C (q . THEN) (q . ELSE)) 1)"""
    stack = [body]
    while stack:
        node = stack.pop()
        if node.pair is None:
            continue
        op, rest = node.pair
        if op.atom == b'\x01':  # quoted
            continue
        if op.atom == b'\x02' and rest.pair is not None:  # (a FN ARGS)
            fn, args = rest.pair
            if (fn.pair is not None and fn.pair[0].atom == b'\x03'
                    and args.pair is not None and args.pair[0].atom == b'\x01'):  # (a (i C T E) 1)
                if_args = fn.pair[1]
                if if_args.pair is not None:
                    stack.append(if_args.pair[0])
                    branches = if_args.pair[1]
                    if branches.pair is not None:
                        for branch in (branches.pair[0], branches.pair[1].pair[0] if branches.pair[1].pair else None):
                            if branch is not None:
                                quoted = branch.pair is not None and branch.pair[0].atom == b'\x01'
                                stack.append(branch.pair[1] if quoted else branch)
                continue
            if fn.atom is not None and 0 < len(fn.atom) <= 3 and args.pair is not None:
                path = int.from_bytes(fn.atom, 'big')
                env = args.pair[0]
                if (path >= 2 and path % 2 == 0 and env.pair is not None and env.pair[0].atom == b'\x04'
                        and env.pair[1].pair is not None and env.pair[1].pair[0].atom == b'\x02'):
                    return True
        while rest.pair is not None:
            stack.append(rest.pair[0])
            rest = rest.pair[1]
    return False


def is_compiled_mod(mod: PyProgram) -> bool:
    """True when mod is a compiled mod with a table of functions, not a mod curried with one
    value (the function rule)"""
    form = compiled_form(mod)
    return form is not None and calls_function_table(form[0])


def looks_like_constants_table(table: PyProgram) -> bool:
    """True when table could be the constants of a compiled mod: its atoms are opcodes, small
    numbers or hashes, one at least a condition opcode. Not a list of lists, as curried
    conditions or (puzzle hash, amount) pairs are"""
    items, node = [], table
    while node.pair is not None:
        items.append(node.pair[0])
        node = node.pair[1]
    if node.atom == b'' and items and all(i.pair is not None and _is_proper_list(i) for i in items):
        return False
    opcodes = leaves = 0
    stack = [table]
    while stack:
        node = stack.pop()
        if node.pair is not None:
            if node.pair[0].atom == b'\x01':  # a quoted constant (q . X)
                leaves += 1
            else:
                stack += [node.pair[0], node.pair[1]]
            continue
        if not node.atom:
            continue
        leaves += 1
        if len(node.atom) <= 2:
            opcodes += int.from_bytes(node.atom, 'big', signed=True) in CONDITION_OPCODES
        elif len(node.atom) != 32:
            return False
    return leaves >= 2 and opcodes >= 1


def _is_proper_list(node: PyProgram) -> bool:
    while node.pair is not None:
        node = node.pair[1]
    return node.atom == b''


# the condition opcodes a constants table holds (and RUN_TAIL, NEW_OWNER)
CONDITION_OPCODES = {-10, -2, 1, *range(43, 53), *range(60, 68), *range(70, 77), *range(80, 88)}


def _table_shape(table: PyProgram) -> bytes:
    """The pairs of a table without its atoms: two tables of the same shape differ only in
    their atoms (hashes, keys, numbers, constants), not in their code"""
    out, stack = bytearray(), [table]
    while stack:
        node = stack.pop()
        if node.pair is None:
            out += b'a'
        else:
            out += b'('
            stack += [node.pair[1], node.pair[0]]
    return bytes(out)


def _atom_differences(a: PyProgram, b: PyProgram, found: set):
    """What two tables of the same body differ in: 'a pubkey', 'a hash', 'a number', 'a
    constant' (an atom of 2 bytes or less) or 'code' (not the same shape)"""
    stack = [(a, b)]
    while stack:
        x, y = stack.pop()
        if (x.pair is None) != (y.pair is None):
            found.add('code')
        elif x.pair is not None:
            stack += [(x.pair[0], y.pair[0]), (x.pair[1], y.pair[1])]
        elif x.atom != y.atom:
            n = max(len(x.atom), len(y.atom))
            found.add('a pubkey' if n == 48 else 'a hash' if n == 32 else 'a number' if n > 2 else 'a constant')


DIFFERENCE_ORDER = ('a pubkey', 'a hash', 'a number', 'a constant', 'code')


def compiled_mod_notes(mods: dict, spends: dict = None) -> tuple:
    """(compiled, notes) of the unknown mods of the puzzles DB (mod hash -> program; spends: mod
    hash -> spends, to name a group).
    compiled: mod hash -> its label in the collapsed tree, for the compiled mods
    (is_compiled_mod): its own hash, or for the compiled mods of one body whose tables have the
    same shape (they differ only in atoms: data compiled in, instances of one build) '+' and
    the most spent of them. notes: mod hash -> (short, text): why the answer may be wrong, short enough for a
    column of 30 and as a sentence:
    - a compiled mod whose body is in other mods too: other builds (other constants), or
      values curried in after all; and what their tables differ in ('a pubkey' looks like data);
    - a mod taken for curried that may be compiled: its value looks like a table of constants,
      or its body is in no other mod"""
    forms = {h: f for h, f in ((h, compiled_form(p)) for h, p in mods.items()) if f is not None}
    by_body = {}
    for h, (body, _) in forms.items():
        by_body.setdefault(program_hash(body), []).append(h)
    spends = spends or {}
    compiled = {h: h for h, (body, _) in forms.items() if calls_function_table(body)}
    groups = {}
    for h in compiled:
        body, table = forms[h]
        groups.setdefault((program_hash(body), _table_shape(table)), []).append(h)
    for members in groups.values():
        if len(members) > 1:
            top = max(members, key=lambda h: (spends.get(h, 0), h))
            for h in members:
                compiled[h] = CURRIED_AGAIN + top
    notes = {}
    for h, (body, table) in forms.items():
        others = [o for o in by_body[program_hash(body)] if o != h]
        if h in compiled:
            if others:
                found = set()
                for o in others:
                    _atom_differences(table, forms[o][1], found)
                differ = ', '.join(d for d in DIFFERENCE_ORDER if d in found)
                same = sum(1 for o in others if compiled.get(o) == compiled[h] != h)
                notes[h] = (f"compiled? body in {len(others) + 1} mods",
                            f"compiled, not sure: its body is in {len(others) + 1} mods"
                            + (f", they differ in {differ}" if differ else '')
                            + (f"; one tree with the {same} whose table differs only in atoms" if same else ''))
        elif looks_like_constants_table(table):
            notes[h] = ('curried? constants table', 'curried, maybe compiled: its value is a table of constants')
        elif not others:
            notes[h] = ('curried? body only here', 'curried, maybe compiled: its body is in no other mod')
    return compiled, notes


def tree_distance(a, b) -> int:
    """Edit distance between two layer trees (ordered trees: insert, delete or relabel a node,
    1 each; the position of a child counts as part of its label). The trees have a few nodes,
    so the simple recursion on forests with a memo is enough"""
    memo = {}

    def key(forest):
        return tuple(forest)

    def size(forest):
        return sum(1 + size(tuple(c for c in t[1])) for t in forest)

    def dist(f1, f2):
        if not f1:
            return size(f2)
        if not f2:
            return size(f1)
        k = (f1, f2)
        if k in memo:
            return memo[k]
        t1, t2 = f1[-1], f2[-1]
        d = min(dist(f1[:-1] + t1[1], f2) + 1,   # delete the root of the last tree of f1
                dist(f1, f2[:-1] + t2[1]) + 1,   # insert the root of the last tree of f2
                dist(f1[:-1], f2[:-1]) + dist(t1[1], t2[1]) + (t1[0] != t2[0]))  # match them
        memo[k] = d
        return d

    def frozen(tree, position=None):
        # (label with its position, children as a tuple): hashable
        return ((position, tree[0]), tuple(frozen(c, p) for p, c in tree[1]))

    return dist((frozen(a),), (frozen(b),))


def tree_similarity(a, b) -> float:
    """1 - distance / (nodes of both): 1.0 for the same tree"""
    total = sum(1 for _ in nodes(a)) + sum(1 for _ in nodes(b))
    return 1 - tree_distance(a, b) / total


# --- the code tree of a puzzle mod ------------------------------------------------------------
# EXPLORING: tree system (internal/tree-system.md)

SUBTREE_MIN_NODES = 12  # a smaller subtree says nothing: (c 2 (c 5 ())) is in every mod


def code_subtrees(program: PyProgram) -> tuple:
    """(exact, shape): two sets of subtree hashes of a program's code tree, for the subtrees of
    SUBTREE_MIN_NODES nodes or more. exact: the tree hash of the subtree; shape: the same with
    the data atoms (SHAPE_DATA_ATOM_LENGTH bytes or more: hashes, keys, amounts) replaced by a
    placeholder, so two builds that differ only in their constants share them.
    One pass, bottom up, without recursion (a long list is a deep tree)"""
    exact, shape = set(), set()
    values = []  # (exact hash, shape hash, nodes) of the subtrees done, the last one on top
    stack = [program]  # a node to visit, or None: combine the two values on top into their pair
    while stack:
        node = stack.pop()
        if node is None:
            right, left = values.pop(), values.pop()
            e = hashlib.sha256(b'\x02' + left[0] + right[0]).digest()
            s = hashlib.sha256(b'\x02' + left[1] + right[1]).digest()
            n = 1 + left[2] + right[2]
            values.append((e, s, n))
            if n >= SUBTREE_MIN_NODES:
                exact.add(e)
                shape.add(s)
            continue
        pair = node.pair
        if pair is None:
            atom = node.atom
            e = hashlib.sha256(b'\x01' + atom).digest()
            values.append((e, b'\xfe' * 32 if len(atom) >= SHAPE_DATA_ATOM_LENGTH else e, 1))
        else:
            stack.append(None)
            stack.append(pair[1])
            stack.append(pair[0])
    return exact, shape


class CodeIndex:
    """The subtrees of a set of mods, to compare one mod with all the others. A subtree found
    in many lineages (library code: sha256tree, the curry helpers) weighs little:
    log(lineages / lineages that have it). A lineage is counted once however many builds it
    has (the catalog has every build of a file: 61 builds of one circuit file would make its own
    code look common); a mod without a lineage is its own"""

    def __init__(self):
        self.mods = {}  # mod id -> (exact set, shape set)
        self.lineage = {}  # mod id -> its lineage
        self.owners = [{}, {}]  # subtree -> [mod ids] (exact, shape)
        self.lineages_with = [{}, {}]  # subtree -> {lineages that have it}
        self.all_lineages = set()

    def add(self, mod_id: str, program: PyProgram, lineage: str = None):
        """lineage: the catalog name of a catalog puzzle (its builds share it), None for a mod
        that is its own"""
        if mod_id in self.mods:
            return
        sets = code_subtrees(program)
        self.mods[mod_id] = sets
        self.lineage[mod_id] = lineage or mod_id
        self.all_lineages.add(self.lineage[mod_id])
        for kind in (0, 1):
            for h in sets[kind]:
                self.owners[kind].setdefault(h, []).append(mod_id)
                self.lineages_with[kind].setdefault(h, set()).add(self.lineage[mod_id])

    def weight(self, kind: int, subtree) -> float:
        return math.log(len(self.all_lineages) / len(self.lineages_with[kind][subtree])) + 0.01

    def similar(self, mod_id: str, kind: int = 1, top: int = 3, among=None) -> list:
        """[(other mod, jaccard, share of this mod found in the other)], weighted: the top by
        share, the biggest first, then the top by jaccard not among them (measured on the catalog's own versions: the share tells a new build of a
        puzzle from the rest, 70% against 25%; the jaccard is low when the sizes differ).
        kind: 0 exact subtrees, 1 shapes. among: only these mods (e.g. the known ones)"""
        mine = self.mods[mod_id][kind]
        if not mine:
            return []
        # the sums in a fixed order (a set's order changes between processes, and the last digits
        # of a float sum with it) and the ties by the other mod: a rebuild gives the same matches
        weights = {h: self.weight(kind, h) for h in sorted(mine)}
        total = sum(weights.values())
        shared = {}
        for h, w in weights.items():
            for other in self.owners[kind][h]:
                if other != mod_id and (among is None or other in among):
                    shared[other] = shared.get(other, 0.0) + w
        out = []
        for other, w in shared.items():
            other_total = sum(self.weight(kind, h) for h in sorted(self.mods[other][kind]))
            out.append((other, w / (total + other_total - w), w / total))
        by_share = sorted(out, key=lambda x: (-x[2], x[0]))[:top]
        # and the best by jaccard (the screens show the closest by it), when not among them
        by_jaccard = [m for m in sorted(out, key=lambda x: (-x[1], x[0]))[:top] if m not in by_share]
        return by_share + by_jaccard


# what a code match (CodeIndex.similar, shapes) says. share is one way: a small mod scores 100% in
# any bigger puzzle that has its few pieces (common helpers). Measured 2026-11-17 on the catalog's
# own versions (jaccard 0.37 to 1.0, one 0.27) and on the unknown mods with a 100% share (most at
# 0.01-0.13: helper code found inside a big puzzle):
CODE_MATCH_MIN = 0.05  # a smaller share is code most puzzles have: no match
CODE_MATCH_MIN_SUBTREES = 10  # fewer subtrees: too small to tell (6 subtrees fit in bls_member)
CODE_SAME_SHAPE_JACCARD = 0.9  # a small mod this close is the same code, its constants aside
CODE_INSIDE_JACCARD = 0.25  # below it, the other puzzle only contains the mod's code


def code_match_kind(share: float, jaccard: float, subtrees: int):
    """What a code match is: 'match' (a build of it), 'inside' (its code is found inside a much
    bigger puzzle), 'same shape' (a small mod, the same code with other constants: it can do
    something else, e.g. AGG_SIG_ME against CREATE_COIN), 'too small', or None (no match)"""
    if share < CODE_MATCH_MIN:
        return None
    if subtrees < CODE_MATCH_MIN_SUBTREES:
        return 'same shape' if jaccard >= CODE_SAME_SHAPE_JACCARD else 'too small'
    return 'inside' if jaccard < CODE_INSIDE_JACCARD else 'match'


CODE_MATCH_KIND_ORDER = ['match', 'same shape', 'inside', 'too small']  # the most telling first


def code_matches_ordered(matches, subtrees: int, by: str = 'jaccard') -> list:
    """The matches [(other, share, jaccard, ...)] that are one (code_match_kind not None), the
    most telling kind first (CODE_MATCH_KIND_ORDER), then the biggest jaccard (the closest; the
    share is one way, a small mod has 100% in any bigger puzzle that holds it), or share with
    by='share' (the recognizer's rules were measured on it)"""
    value = 2 if by == 'jaccard' else 1
    kinds = [(code_match_kind(m[1], m[2], subtrees), m) for m in matches]
    return [m for kind, m in sorted(((k, m) for k, m in kinds if k),
                                    key=lambda x: (CODE_MATCH_KIND_ORDER.index(x[0]), -x[1][value]))]


def code_match_text(other: str, share: float, jaccard: float, subtrees: int, by: str = 'jaccard'):
    """A code match as the screens show it, with its jaccard: '72% slot_machine: slot',
    '4% inside circuit: oracle' (its code is found inside a much bigger one), 'same shape as cni:
    secp256k1_member', 'too small', or None (no match). by='share': the share in its place (the
    recognizer's rules read it)"""
    kind = code_match_kind(share, jaccard, subtrees)
    value = jaccard if by == 'jaccard' else share
    if kind == 'match':
        return f"{value:.0%} {label_project_name(other)}"
    if kind == 'inside':
        return f"{value:.0%} inside {label_project_name(other)}"
    if kind == 'same shape':
        return f"same shape as {label_project_name(other)}"
    return kind


def catalog_program(puzzle_hash: str):
    """The program of a catalog puzzle (its bytecode), or None for a hashes_only source"""
    bytecode = CONF.catalog_bytecode(puzzle_hash)
    return PyProgram.from_bytes(bytecode) if bytecode else None


PARTIAL_OFFER_PREFIX = 'partial'  # the bech32m prefix of a partial offer: partial1...


def is_partial_offer(offer: str) -> bool:
    return offer.startswith(PARTIAL_OFFER_PREFIX + '1')


def _curried_hash(mod_hash: str, *arg_hashes) -> bytes32:
    """The tree hash of a mod curried with arguments given by their tree hashes"""
    from chia.wallet.util.curry_and_treehash import calculate_hash_of_quoted_mod_hash, curry_and_treehash
    return curry_and_treehash(calculate_hash_of_quoted_mod_hash(bytes32.fromhex(mod_hash)), *arg_hashes)


def _asset_puzzle_hash(asset: bytes, hidden: bytes, inner_hash: bytes32) -> bytes32:
    """The puzzle hash of a coin of an asset (None: XCH; hidden: the hidden puzzle hash of a revocable
    CAT, else None) with this inner puzzle hash"""
    from chia.wallet.util.curry_and_treehash import shatree_atom
    if asset is None:
        return inner_hash
    if hidden is not None:
        inner_hash = _curried_hash(REVOCATION_LAYER_MOD_HASH, shatree_atom(bytes.fromhex(REVOCATION_LAYER_MOD_HASH)),
                                   shatree_atom(hidden), shatree_atom(inner_hash))
    return _curried_hash(CAT_V2_MOD_HASH, shatree_atom(CAT_MOD_HASH), shatree_atom(asset), inner_hash)


def read_partial_offer(offer: str) -> dict:
    """What a partial offer string (CHIP-0052, `partial1...`) says. It is encoded like an offer, but its
    bundle has one coin that is not real (puzzle hash 0101...): its parent and amount are the ones of
    the offer's coin, its puzzle is the list of the terms, and the puzzle hash of the real coin is
    computed from them. Returns coin_id, puzzle_hash, amount (offered, in mojos), offered and requested
    (the asset id hex, 'xch'), price (offered mojos, for these requested mojos), maker (puzzle hash),
    expires_height, expires_time (None: never)"""
    from chia.util.bech32m import bech32_decode, convertbits
    from chia.wallet.trading.offer import OFFER_MOD_HASH
    from chia.wallet.util.curry_and_treehash import shatree_atom
    from chia.wallet.util.merkle_utils import build_merkle_tree
    from chia.wallet.util.puzzle_compression import decompress_object_with_puzzles
    from chia_rs import Coin, SpendBundle
    prefix, data = bech32_decode(offer, max_length=len(offer))
    if prefix != PARTIAL_OFFER_PREFIX or data is None:
        raise ValueError("not a partial offer")
    bundle = SpendBundle.from_bytes(decompress_object_with_puzzles(bytes(convertbits(list(data), 5, 8, False))))
    hints = [s for s in bundle.coin_spends if bytes(s.coin.puzzle_hash) == b'\x01' * 32]
    if len(hints) != 1:
        raise ValueError(f"a partial offer has one coin with its terms, not {len(hints)}")
    hint = hints[0]
    _, offered, requested, price, maker, conditions, min_minus_one = \
        list(PyProgram.from_bytes(bytes(hint.puzzle_reveal)).as_iter())[:7]
    offered, requested = ([a.atom or None for a in list(side.as_iter())[:2]] for side in (offered, requested))
    maker = bytes32(maker.atom)

    asset, hidden = offered
    cat_mod = shatree_atom(CAT_MOD_HASH)
    if asset is None:
        cat_maker = bytes32.fromhex(XCH_CAT_MAKER_HASH)
    elif hidden is None:
        cat_maker = _curried_hash(DEFAULT_CAT_MAKER_MOD_HASH, cat_mod, shatree_atom(shatree_atom(asset)))
    else:
        struct = PyProgram.to((bytes(CAT_MOD_HASH), (bytes.fromhex(REVOCATION_LAYER_MOD_HASH), bytes(shatree_atom(hidden)))))
        cat_maker = _curried_hash(REVOCABLE_CAT_MAKER_MOD_HASH, struct.get_tree_hash(), shatree_atom(shatree_atom(asset)))
    partial_hash = _curried_hash(
        PARTIAL_OFFER_MOD_HASH, cat_maker, shatree_atom(_asset_puzzle_hash(*requested, OFFER_MOD_HASH)),
        shatree_atom(maker), conditions.get_tree_hash(), min_minus_one.get_tree_hash(), price.get_tree_hash())
    root, _ = build_merkle_tree([partial_hash, maker])
    puzzle_hash = _asset_puzzle_hash(asset, hidden, _curried_hash(P2_1_OF_N_MOD_HASH, shatree_atom(root)))

    ends = {ConditionOpcode.ASSERT_BEFORE_HEIGHT_ABSOLUTE.value: [], ConditionOpcode.ASSERT_BEFORE_SECONDS_ABSOLUTE.value: []}
    if conditions.pair is not None and conditions.first().atom == b'\x01':  # the conditions of every fill, quoted
        for condition in conditions.rest().as_iter():
            if condition.first().atom in ends:
                ends[condition.first().atom].append(condition.at('rf').as_int())
    heights, times = ends.values()
    return {'coin_id': bytes(Coin(hint.coin.parent_coin_info, puzzle_hash, hint.coin.amount).name()),
            'puzzle_hash': bytes(puzzle_hash), 'amount': int(hint.coin.amount),
            'offered': asset.hex() if asset else 'xch', 'requested': requested[0].hex() if requested[0] else 'xch',
            'price': (price.first().as_int(), price.rest().as_int()), 'maker': bytes(maker),
            'expires_height': min(heights, default=None), 'expires_time': min(times, default=None)}


# the puzzles that hold only a hash of what they run: the solution reveals it (docs/glossary.md, revealed puzzle)
# Extractors are chosen by the 'reveals' field in puzzle_overrides.json; names and opcodes live in
# spend_path_overrides.json.
REVEALED_NOT_READ = '?'  # extractor found nothing
REVEALED_QUOTED = 'quoted'  # a quoted list of conditions: its hash changes with every spend
REVEALED_SEARCH = 500  # nodes of a solution looked at
_revealed_rules_cache = (None, None)


def _revealed_rules():
    """Parsed rules from CONF.SOLUTION_ACTION_OVERRIDES:
    (augmented_hashes, hash_rules, opcode_rules, prefix_rules, time_opcodes).
    hash_rules: mod_hash -> (label, is_owner)
    opcode_rules: opcode_int -> label
    prefix_rules: prefix_str -> label
    time_opcodes: opcode_name_or_int_str -> text"""
    global _revealed_rules_cache
    key = (catalog_generation(), id(CONF.SOLUTION_ACTION_OVERRIDES))
    if _revealed_rules_cache[0] != key:
        rp = CONF.SOLUTION_ACTION_OVERRIDES.get('revealed_puzzles', {})
        aug_hashes = frozenset(rp.get('augmented_conditions', ()))
        hash_rules, opcode_rules, prefix_rules = {}, {}, {}
        for entry in rp.get('names', {}).values():
            label = entry.get('label') or ''
            is_owner = bool(entry.get('owner'))
            for h in entry.get('hashes', ()):
                hash_rules[h] = (label, is_owner)
            for op in entry.get('opcodes', ()):
                opcode_rules[int(op)] = label
            if entry.get('prefix'):
                prefix_rules[entry['prefix']] = label
        # Reuse single-group solution_actions rules (clawback_return, partial_offer_fill, etc.)
        # so each hash-based rule is defined once. Explicit revealed_puzzles entries win if both exist.
        for action_id, entry in CONF.SOLUTION_ACTION_OVERRIDES.get('solution_actions', {}).items():
            groups = entry.get('solution_puzzles', ())
            if len(groups) != 1:
                continue
            root = entry.get('root') or ''
            name = entry.get('name') or action_id
            label = f"{root} {name}".lower() if root else name
            for h in groups[0]:
                hash_rules.setdefault(h, (label, False))
        time_opcodes = {str(k): v for k, v in rp.get('time_opcodes', {}).items()}
        _revealed_rules_cache = (key, (aug_hashes, hash_rules, opcode_rules, prefix_rules, time_opcodes))
    return _revealed_rules_cache[1]


def reveals_kind(mod_hash: str):
    """The extractor name ('1_of_n', 'm_of_n', 'revocation') of a catalog puzzle mod, or None"""
    return CONF.KNOWN_PUZZLES.get(mod_hash, {}).get('reveals')


def _revealed_key(puzzle: PyProgram) -> str:
    """What is saved of a revealed puzzle: its mod hash; a condition put before another puzzle
    (augmented_condition) also has the opcode and that puzzle's mod hash, `hash:opcode|hash`: they say
    what the spend is; `quoted` for a quoted list of conditions"""
    if puzzle.pair is not None and puzzle.first().atom == b'\x01':
        return REVEALED_QUOTED
    mod, args = puzzle.uncurry()
    mod_hash = mod.get_tree_hash().hex()
    aug_hashes = _revealed_rules()[0]
    if mod_hash in aug_hashes:
        opcode = args.first().first().as_int()
        inner = args.at('rf')
        inner_hash = REVEALED_QUOTED if (inner.pair is not None and inner.first().atom == b'\x01') \
            else inner.uncurry()[0].get_tree_hash().hex()
        return f"{mod_hash}:{opcode}|{inner_hash}"
    return mod_hash


def _find_curried_args(puzzle_reveal: bytes, mod_hash: str) -> list:
    """The curried argument lists of every layer whose mod has mod_hash, found by walking the
    curried puzzle tree (handles any outer layers and any curried argument layout)."""
    found, todo, seen = [], [PyProgram.from_bytes(puzzle_reveal)], 0
    while todo and seen < REVEALED_SEARCH:
        prog = todo.pop(0)
        seen += 1
        if prog.pair is None:
            continue
        mod, args = prog.uncurry()
        if mod is prog:
            continue
        if mod.get_tree_hash().hex() == mod_hash:
            found.append(args)
            continue
        if args.pair is not None:
            try:
                for arg in args.as_iter():
                    if arg.pair is not None:
                        todo.append(arg)
            except Exception:
                pass
        if mod.pair is not None:
            todo.append(mod)
    return found


def _verify_merkle_1_of_n(proof: PyProgram, puzzle: PyProgram, root: bytes, sha256) -> bool:
    if proof.pair is None:
        return False
    path = proof.first().as_int()
    if path < 0:
        return False
    steps = [s.atom for s in proof.rest().as_iter()]
    if len(steps) > 32 or not all(s is not None and len(s) == 32 for s in steps):
        return False
    value = sha256(b'\x01', puzzle.get_tree_hash())
    for step in steps:
        value = sha256(b'\x02', step, value) if path & 1 else sha256(b'\x02', value, step)
        path >>= 1
    return value == root


def _extract_1_of_n(puzzle_reveal: bytes, solution: bytes, mod_hash: str) -> list:
    """Extract revealed puzzle key(s) from a 1-of-n layer, supporting both (proof, puzzle, ...)
    and (puzzle, proof, ...) argument orders, verified against the curried MERKLE_ROOT."""
    from chia.wallet.util.merkle_utils import sha256
    if solution is None:
        return []
    out = []
    sol_prog = PyProgram.from_bytes(solution)
    for args in _find_curried_args(puzzle_reveal, mod_hash):
        try:
            root = args.first().atom
        except Exception:
            continue
        if root is None or len(root) != 32:
            continue
        nodes, seen = [sol_prog], 0
        while nodes and seen < REVEALED_SEARCH:
            node = nodes.pop(0)
            seen += 1
            if node.pair is None:
                continue
            try:
                first, second = node.first(), node.at('rf')
                if _verify_merkle_1_of_n(first, second, root, sha256):
                    out.append(_revealed_key(second))
                    break
                if _verify_merkle_1_of_n(second, first, root, sha256):
                    out.append(_revealed_key(first))
                    break
            except Exception:
                pass
            nodes += [node.first(), node.rest()]
    return out


def _walk_merkle_proof(tree: PyProgram, sha256, budget: list):
    """Walk a partially revealed m-of-n Merkle proof tree, returning (hash, [member_puzzles]) or None."""
    budget[0] -= 1
    if budget[0] < 0 or tree.pair is None:
        return None
    left, right = tree.first(), tree.rest()
    if left.pair is None and left.atom == b'':
        if right.pair is None:
            return None
        puzzle = right.first()
        return sha256(b'\x01', puzzle.get_tree_hash()), [puzzle]
    branches = []
    for branch in (left, right):
        if branch.pair is not None:
            res = _walk_merkle_proof(branch, sha256, budget)
            if res is None:
                return None
            branches.append(res)
        elif branch.atom is not None and len(branch.atom) == 32:
            branches.append((branch.atom, []))
        else:
            return None
    return sha256(b'\x02', branches[0][0], branches[1][0]), branches[0][1] + branches[1][1]


def _extract_m_of_n(puzzle_reveal: bytes, solution: bytes, mod_hash: str) -> list:
    """Extract revealed member puzzle keys from an m-of-n layer, walking member_proof and verifying
    against the curried (M, MERKLE_ROOT)."""
    from chia.wallet.util.merkle_utils import sha256
    if solution is None:
        return []
    out = []
    sol_prog = PyProgram.from_bytes(solution)
    for args in _find_curried_args(puzzle_reveal, mod_hash):
        try:
            m = args.first().as_int()
            root = args.at('rf').atom
        except Exception:
            continue
        if m < 1 or root is None or len(root) != 32:
            continue
        nodes, seen = [sol_prog], 0
        while nodes and seen < REVEALED_SEARCH:
            node = nodes.pop(0)
            seen += 1
            if node.pair is None:
                continue
            try:
                res = _walk_merkle_proof(node, sha256, [128])
                if res is not None and res[0] == root and len(res[1]) == m:
                    out.extend(_revealed_key(p) for p in res[1])
                    break
            except Exception:
                pass
            nodes += [node.first(), node.rest()]
    return out


def _extract_revocation(puzzle_reveal: bytes, solution: bytes, mod_hash: str) -> list:
    """Extract the revealed puzzle from a revocation layer, reading (hidden_flag, puzzle, ...)
    verified against curried (THIS_MOD_HASH, HIDDEN_PUZZLE_HASH, INNER_PUZZLE_HASH)."""
    if solution is None:
        return []
    out = []
    sol_prog = PyProgram.from_bytes(solution)
    for args in _find_curried_args(puzzle_reveal, mod_hash):
        try:
            hidden_hash = args.at('rf').atom
            inner_hash = args.at('rrf').atom
        except Exception:
            continue
        if hidden_hash is None or len(hidden_hash) != 32 or inner_hash is None or len(inner_hash) != 32:
            continue
        nodes, seen = [sol_prog], 0
        while nodes and seen < REVEALED_SEARCH:
            node = nodes.pop(0)
            seen += 1
            if node.pair is None:
                continue
            try:
                flag_node = node.first()
                if flag_node.pair is None and flag_node.atom is not None and node.rest().pair is not None:
                    flag = bool(flag_node.atom)
                    puzzle = node.at('rf')
                    expected = hidden_hash if flag else inner_hash
                    if puzzle.get_tree_hash() == expected:
                        prefix = 'revoked' if flag else 'normal'
                        out.append(f"{prefix}|{_revealed_key(puzzle)}")
                        break
            except Exception:
                pass
            nodes += [node.first(), node.rest()]
    return out


REVEAL_EXTRACTORS = {
    '1_of_n': _extract_1_of_n,
    'm_of_n': _extract_m_of_n,
    'revocation': _extract_revocation,
}


def hides_puzzle(layered_puzzle_fingerprint: str) -> bool:
    """Whether any layer of the puzzle has a 'reveals' extractor in puzzle_overrides.json"""
    return any(reveals_kind(h) in REVEAL_EXTRACTORS for h in layered_puzzle_fingerprint.split('|'))


def revealed_puzzles(fingerprint: str, puzzle_reveal: bytes, solution: bytes) -> list:
    """All revealed-puzzle keys extracted from a spend's solution across every 'reveals' layer
    of its fingerprint. Returns [REVEALED_NOT_READ] when the puzzle has 'reveals' layers but none
    of them yielded a key"""
    if not fingerprint:
        return []
    reveal_layers, seen = [], set()
    for h in fingerprint.split('|'):
        kind = reveals_kind(h)
        if kind in REVEAL_EXTRACTORS and h not in seen:
            seen.add(h)
            reveal_layers.append((h, kind))
    if not reveal_layers:
        return []
    results = []
    for mod_hash, kind in reveal_layers:
        results.extend(REVEAL_EXTRACTORS[kind](puzzle_reveal, solution, mod_hash))
    return results or [REVEALED_NOT_READ]


def revealed_puzzle(puzzle_reveal: bytes, solution: bytes) -> str:
    """Convenience wrapper: the first revealed puzzle key of a spend, or REVEALED_NOT_READ"""
    try:
        todo, seen, reveal_layers, seen_hashes = [PyProgram.from_bytes(puzzle_reveal)], 0, [], set()
        while todo and seen < REVEALED_SEARCH:
            node = todo.pop(0)
            seen += 1
            if node.pair is None:
                continue
            mod, args = node.uncurry()
            if mod is node:
                continue
            h = mod.get_tree_hash().hex()
            kind = reveals_kind(h)
            if kind in REVEAL_EXTRACTORS and h not in seen_hashes:
                seen_hashes.add(h)
                reveal_layers.append((h, kind))
            if args.pair is not None:
                try:
                    for arg in args.as_iter():
                        if arg.pair is not None:
                            todo.append(arg)
                except Exception:
                    pass
            if mod.pair is not None:
                todo.append(mod)
        for mod_hash, kind in reveal_layers:
            found = REVEAL_EXTRACTORS[kind](puzzle_reveal, solution, mod_hash)
            if found:
                return found[0]
    except Exception:
        pass
    return REVEALED_NOT_READ


def revealed_label(revealed: str) -> str:
    """The name of a revealed puzzle (_revealed_key), from CONF.SOLUTION_ACTION_OVERRIDES,
    the catalog short_name, or ?<hash8> for unknown hashes"""
    if revealed == REVEALED_NOT_READ:
        return 'unreadable'
    if revealed == REVEALED_QUOTED:
        return 'quoted conditions'
    _, hash_rules, opcode_rules, prefix_rules, time_opcodes = _revealed_rules()
    prefix, sep, rest = revealed.partition('|')
    if sep and prefix in prefix_rules:
        return f"{prefix_rules[prefix]}: {revealed_label(rest)}"
    first, _, inner = revealed.partition('|')
    mod_hash, _, opcode = first.partition(':')
    target_hash = inner or mod_hash
    rule = hash_rules.get(target_hash)
    if target_hash == REVEALED_QUOTED:
        name, is_owner, is_named = 'quoted conditions', False, False
    elif rule:
        name, is_owner, is_named = rule[0], rule[1], not rule[1]
    else:
        short_name = CONF.KNOWN_PUZZLES.get(target_hash, {}).get('short_name')
        name = short_name or f"?{target_hash[:8]}"
        is_owner, is_named = False, False
    if not opcode:
        return name
    op_int = int(opcode)
    if op_int in opcode_rules:
        return opcode_rules[op_int]
    if is_named:
        return name
    condition = ConditionOpcode(op_int.to_bytes(1, 'big')).name if op_int in range(1, 256) and \
        op_int.to_bytes(1, 'big') in {o.value for o in ConditionOpcode} else f"opcode {opcode}"
    timed_text = time_opcodes.get(condition) or time_opcodes.get(opcode) or condition
    timed = f"timed: {timed_text}"
    return timed if is_owner else f"{name}, {timed}"


def is_partial_fill(solution: bytes):
    """Whether this solution of the coin of a partial offer fills it: the 1-of-n reveals the puzzle it
    runs in its solution, the partial one for a fill, else the maker's (a claw-back). None when the
    catalog does not have the partial puzzle"""
    code = CONF.catalog_bytecode(PARTIAL_OFFER_MOD_HASH)
    return bytes(code) in solution if code else None


def unroll_puzzle_from_coin_id(coin_record: TYPES.CoinRecordRoto):

    puz = None
    if coin_record.spent_block_index > 0:
        try:
            spent_height = coin_record.spent_block_index
            out = RPC.call_rpc_node('get_puzzle_and_solution', coin_id=coin_record.coin_name.hex(), height=spent_height)
            program = PyProgram.fromhex(out['puzzle_reveal'])
            puzzle_disassembled = py_disassemble(program)
            unroll_puzzles = unroll_puzzle_to_nodes(program)
            puz_names, puz_hashes = puzzle_layers(program)
            layered_puzzle_type, layered_puzzle_name = compare_unrolled_puzzle_to_known_layered_puzzles(puz_hashes, program)

            fingerprint = '|'.join(puz_hashes)
            puz = TYPES.PuzzleRecord(out, puzzle_disassembled, unroll_puzzles, layered_puzzle_type, layered_puzzle_name,
                                     layered_puzzle_status(fingerprint), auto_label(fingerprint, program),
                                     fingerprint, classify_fingerprint(fingerprint, program))

        except Exception as e:
            logging(debug_logger, "DEBUG", f"LOAD program exc {e}")
            UTILS.logging_traceback("decode puzzle")

    else:
        # check teh coin parent
        pass

    return puz


def get_coin_parent(coin_parent_id: bytes32):
    """if now coin are found return the record, if not look into the block for ephemeral coins"""
    pass


def get_coin_type_from_parent(parent_coin_id, confirmed_height):
    out = RPC.call_rpc_node(
        'get_puzzle_and_solution',
        coin_id=parent_coin_id,
        height=confirmed_height
    )
    program = PyProgram.fromhex(out['puzzle_reveal'])
    puz_names, puz_hashes = puzzle_layers(program)
    layered_puzzle_type_str, _ = compare_unrolled_puzzle_to_known_layered_puzzles(puz_hashes)

    # when this is written: decide from the mod hashes of the layers (eg: the CAT layer), not
    # from the family or the puzzle type, which people can rename in the catalog
#    match puzzle_family:
#        case STD:
#            pass
#        case SINGLETON:
#            pass
#        case CAT:
#            pass
#        case _:
#            pass
#
#


def get_type_unspent_coin(coin_record: TYPES.CoinRecordRoto):
    """For an unspent coin, fetch the parent's puzzle reveal and deduce the coin type.

    Args:
        coin_record: A CoinRecordRoto representing an unspent coin.

    Returns:
        The puzzle type text of the catalog (shown only, see TYPES.PuzzleStatus), or None if it
        can not be found.
    """


    # check if there are spent coins with the same puzzle
    fetcher = WDB.FetchMaker.puzzle_hash_fetcher(coin_record.coin.puzzle_hash, 'confirmed_index', 0, max_height, False)
    db_conn = WDB.get_connection(CONF.DB_BLOCKCHAIN_RO)
    all_coins = fetcher(db_conn, 0, 1000)
    spent_coins = [c for c in all_coins if c.spent_block_index > 0]

    if spent_coins:
        pass
        # do on a spent coin
    else:
        pass
        # do on the parent


        confirmed_height = coin_record.confirmed_block_index
        parent_coin_id = coin_record.coin.parent_coin_info.hex()

        try:
            out = RPC.call_rpc_node(
                'get_puzzle_and_solution',
                coin_id=parent_coin_id,
                height=confirmed_height
            )
            program = PyProgram.fromhex(out['puzzle_reveal'])
            puz_names, puz_hashes = puzzle_layers(program)
            layered_puzzle_type_str, _ = compare_unrolled_puzzle_to_known_layered_puzzles(puz_hashes)

            is_parent_same_type_child(layered_puzzle_type_str, out)

            # what kind of puzzle id?
            # cat do this
            # nft / singleton do this
            # unknown do this
            return layered_puzzle_type_str

        except Exception as e:
            logging(debug_logger, "DEBUG", f"get_type_unspent_coin failed: {e}")
            return None


def layered_puzzle_status(layered_puzzle_fingerprint: str) -> TYPES.PuzzleStatus:
    """VERIFIED if a person saved the combination in catalog/overrides/layered_puzzle_overrides.json, RECOGNIZED
    if every layer is in catalog/puzzles/ (the classification comes from the layers),
    UNKNOWN otherwise"""
    if layered_puzzle_fingerprint in CONF.KNOWN_LAYERED_PUZZLES:
        return TYPES.PuzzleStatus.VERIFIED
    if all_layers_known(layered_puzzle_fingerprint):
        return TYPES.PuzzleStatus.RECOGNIZED
    return TYPES.PuzzleStatus.UNKNOWN


# --- Data of a coin, read from its puzzle -------------------------------------------
# One `if` per kind of coin, decided by the mod hashes of its layers (chia's own constants),
# never by the names, puzzle types or families of the catalog, which people can rename. When
# a coin needs its own data on the screens, add an `if`.

STANDARD_MOD_HASH = STANDARD_MOD.get_tree_hash()


def puzzle_data(puzzle: PyProgram) -> list:
    """(key, value) pairs read from a puzzle, for the screens. [] when no `if` knows it."""
    mod, curried_args = puzzle.uncurry()
    mod_hash = mod.get_tree_hash()
    args = list(curried_args.as_iter())

    if mod_hash == CAT_MOD_HASH:
        # (mod hash, tail hash = asset id, inner puzzle)
        return [('asset_id', args[1].as_atom().hex()),
                ('owner', puzzle_hash_to_address(args[2].get_tree_hash()))]

    if mod_hash == SINGLETON_MOD_HASH:
        # ((mod hash . (launcher id . launcher puzzle hash)), inner puzzle)
        inner_mod, inner_args = args[1].uncurry()
        if inner_mod.get_tree_hash() == NFT_STATE_LAYER_MOD_HASH:
            # NFT state layer: (mod hash, metadata, metadata updater hash, inner puzzle)
            p2_puzzle = list(inner_args.as_iter())[3]
            p2_mod, p2_args = p2_puzzle.uncurry()
            if p2_mod.get_tree_hash() == NFT_OWNERSHIP_LAYER_HASH:
                # ownership layer: (mod hash, owner DID, transfer program, inner puzzle)
                p2_puzzle = list(p2_args.as_iter())[3]
            return [('owner', puzzle_hash_to_address(p2_puzzle.get_tree_hash()))]

    if mod_hash == STANDARD_MOD_HASH:
        # the standard transaction: its puzzle hash is the owner's address
        return [('owner', puzzle_hash_to_address(puzzle.get_tree_hash()))]

    return []


# --- What a singleton or a CAT is, read from its puzzle (the DETAILS tab of the address viewer) ---

def outer_facts(puzzle: PyProgram) -> dict:
    """By the mod hash of the outer layer: a singleton {'family': 'SINGLETON', 'launcher_id'},
    a CAT {'family': 'CAT', 'asset_id' (hex), 'inner_puzzle_hash'}, else {}"""
    mod, curried_args = puzzle.uncurry()
    mod_hash = mod.get_tree_hash()
    args = list(curried_args.as_iter())
    if mod_hash == SINGLETON_MOD_HASH and len(args) == 2:
        # ((mod hash . (launcher id . launcher puzzle hash)), inner puzzle)
        return {'family': 'SINGLETON', 'launcher_id': bytes(args[0].rest().first().as_atom())}
    if mod_hash == CAT_MOD_HASH and len(args) == 3:
        # (mod hash, tail hash = asset id, inner puzzle)
        return {'family': 'CAT', 'asset_id': args[1].as_atom().hex(),
                'inner_puzzle_hash': bytes(args[2].get_tree_hash())}
    return {}


# the keys of an NFT's metadata (CHIP-7)
NFT_METADATA_KEYS = {b'u': 'data_uris', b'h': 'data_hash', b'mu': 'meta_uris', b'mh': 'meta_hash',
                     b'lu': 'license_uris', b'lh': 'license_hash', b'sn': 'edition_number',
                     b'st': 'edition_total'}


def nft_metadata(metadata: PyProgram) -> dict:
    """The metadata of an NFT ((key . value) pairs) by name: the uris lists of texts, the hashes in
    hex, the edition numbers ints. A key it does not know is left out"""
    out = {}
    for pair in metadata.as_iter():
        name = NFT_METADATA_KEYS.get(pair.first().as_atom())
        if name is None:
            continue
        value = pair.rest()
        if name.endswith('uris'):
            out[name] = [u.as_atom().decode('utf-8', 'replace') for u in value.as_iter()]
        elif name.endswith('hash'):
            out[name] = value.as_atom().hex()
        else:
            out[name] = value.as_int()
    return out


def singleton_state(puzzle: PyProgram, solution: PyProgram) -> dict:
    """What a singleton is after one of its spends (the puzzle and solution of that spend): its
    puzzle type and what that type keeps in its puzzle. NFT: metadata (nft_metadata, with the
    updates of the spend), owner_did (bytes or None, after the spend), royalty_address,
    royalty_bps. DID: owner (its p2 puzzle hash), recovery (a list of launcher ids, or a hash,
    or None), verifications, metadata (dict of texts, or the clvm). Another singleton:
    {'puzzle_type': None}. state_error: the spend could not be run, the state is the one before it.
    The layers are told by their mod hashes, not by chia's helpers (UncurriedNFT,
    uncurry_innerpuz): those compare with programs chia loaded in the main thread, and a program of
    chia_rs (LazyNode) can not be used in another thread"""
    mod, curried_args = puzzle.uncurry()
    args = list(curried_args.as_iter())
    if mod.get_tree_hash() != SINGLETON_MOD_HASH or len(args) != 2:
        return {'puzzle_type': None}
    inner_mod, inner_args = args[1].uncurry()
    inner_hash = inner_mod.get_tree_hash()
    inner_args = list(inner_args.as_iter())

    if inner_hash == NFT_STATE_LAYER_MOD_HASH and len(inner_args) == 4:
        # NFT state layer: (mod hash, metadata, metadata updater hash, inner puzzle)
        if is_datalayer_store(puzzle):
            return {'puzzle_type': 'DATALAYER'}
        metadata = nft_metadata(inner_args[1])
        state = {'puzzle_type': 'NFT', 'royalty_address': None, 'royalty_bps': None}
        owner_did = None
        p2_puzzle = inner_args[3]
        ownership_mod, ownership_args = p2_puzzle.uncurry()
        ownership_args = list(ownership_args.as_iter())
        has_ownership = ownership_mod.get_tree_hash() == NFT_OWNERSHIP_LAYER_HASH and len(ownership_args) == 4
        if has_ownership:
            # ownership layer: (mod hash, owner DID, transfer program, inner puzzle); the transfer
            # program: (singleton struct, royalty puzzle hash, royalty in basis points)
            owner_did = ownership_args[1].as_atom() or None
            transfer = list(ownership_args[2].uncurry()[1].as_iter())
            if len(transfer) == 3:
                state['royalty_address'] = bytes(transfer[1].as_atom())
                state['royalty_bps'] = transfer[2].as_int()
            p2_puzzle = ownership_args[3]
        try:
            # the metadata updates (-24) and the new owner DID (-10) are conditions of the p2 puzzle
            inner_solution = solution.at('rrff')
            conditions = p2_puzzle.run(inner_solution.first() if has_ownership else inner_solution)
            for condition in conditions.as_iter():
                if condition.list_len() < 2:
                    continue
                code = condition.first().as_int()
                if code == -24:  # (-24 updater (key . uri)): the uri goes first in its list
                    update = condition.at('rrf')
                    name = NFT_METADATA_KEYS.get(update.first().as_atom())
                    uri = update.rest().as_atom()
                    if name and name.endswith('uris') and uri:  # an empty uri changes nothing
                        metadata[name] = [uri.decode('utf-8', 'replace')] + metadata.get(name, [])
                elif code == -10:
                    owner_did = condition.at('rf').as_atom() or None
        except Exception as e:
            state['state_error'] = f"the spend could not be run ({e})"
        state['metadata'] = metadata
        state['owner_did'] = bytes(owner_did) if owner_did else None
        return state

    if inner_hash == DID_INNERPUZ_MOD_HASH and len(inner_args) == 5:
        # DID: (p2 puzzle, recovery list or its hash, verifications needed, singleton struct, metadata)
        p2_puzzle, recovery, verifications, _, metadata = inner_args
        if recovery.atom is None:
            recovery = [bytes(r.as_atom()) for r in recovery.as_iter()]
        else:
            recovery = bytes(recovery.as_atom()) or None
        try:
            metadata = {str(k, 'utf-8'): str(v, 'utf-8') for k, v in metadata.as_python()}
        except Exception:
            metadata = py_disassemble(metadata)
        return {'puzzle_type': 'DID', 'owner': bytes(p2_puzzle.get_tree_hash()), 'recovery': recovery,
                'verifications': verifications.as_int(), 'metadata': metadata}
    return {'puzzle_type': None}


# EXPLORING: TAILs (internal/tails.md)
# The curried arguments of the standard TAILs (chia_puzzles, CAT2), by mod hash: (position, key,
# how to show it). A TAIL of another mod shows no data until it gets a line here.
TAIL_ARGS = {
    '493afb89eed93ab86741b2aa61b8f5de495d33ff9b781dfc8919e602b2afa150': [(0, 'genesis_coin', 'hex')],  # genesis_by_coin_id
    'de5a6e06d41518be97ff6365694f4f89475dda773dede267caa33da63b434e36': [(0, 'genesis_puzzle', 'address')],  # genesis_by_puzzle_hash
    '1720d13250a7c16988eaf530331cefa9dd57a76b2c82236bec8bbbff91499b89': [(0, 'pubkey', 'hex')],  # everything_with_signature
    '999c3696e167f8a79d938adc11feba3a3dcb39ccff69a426d570706e7b8ec399': [(0, 'pubkey', 'hex')],  # delegated_tail
    # everything_with_singleton: (singleton mod hash, singleton struct hash, nonce)
    '0876da2005fe6262d4504c27a1b6379227aba8adbbad3758cb0e329a4e74c6cc': [(1, 'singleton_struct_hash', 'hex')],
    # genesis_by_coin_id_or_singleton: (genesis id, the puzzle hash of the launcher that mints)
    '40170305e3a71c3e7523f37fbcfc3188f9f949da0818a6331f28251e76e8c56f': [(0, 'genesis_coin', 'hex'),
                                                                         (1, 'mint_launcher_puzzle', 'hex')],
}


def tail_data(tail: PyProgram) -> list:
    """(key, value) pairs read from a TAIL's curried arguments (TAIL_ARGS), [] for another mod"""
    mod, curried_args = tail.uncurry()
    wanted = TAIL_ARGS.get(mod.get_tree_hash().hex())
    if not wanted:
        return []
    args = list(curried_args.as_iter())
    out = []
    for position, key, shown in wanted:
        if position >= len(args) or args[position].atom is None:
            continue
        atom = args[position].as_atom()
        out.append((key, puzzle_hash_to_address(bytes32(atom)) if shown == 'address' and len(atom) == 32
                    else atom.hex()))
    return out


def hint_owner(hint: bytes32, coin_puzzle_hash: bytes32, nodes: list = None) -> str:
    """The hint owner check: is the hint the hash of one of the coin's layers (passed, failed)? The hint is a memo the sender
    writes, nothing checks it on chain. nodes: unroll_puzzle_to_nodes of the coin's own
    puzzle, None while the coin is not spent (its puzzle is not on chain yet)."""
    if hint is None:
        return 'no hint'
    if nodes is None:
        if hint == coin_puzzle_hash:
            return "passed: the coin's puzzle hash"
        return 'not checked (unspent)'
    for n, node in enumerate(nodes):
        if node['puzzle_hash'] == hint.hex():
            return f"passed: layer ({n}) {node['puzz_name']}"
    return 'failed'


def coin_puzzle_data(coin: TYPES.CoinRecordRoto, hint: bytes32 = None) -> tuple:
    """(hint owner, puzzle data, source) of a coin. A spent coin is read from its own
    puzzle (source 'coin'); an unspent one from its parent's puzzle (source 'parent'),
    because its own puzzle is not on chain yet: the data are the parent's. An unspent reward coin
    has neither: its parent is not a coin.
    It calls the node: run it in a thread."""
    if coin.spent_block_index > 0:
        source, coin_id, height = 'coin', coin.coin_name, coin.spent_block_index
    elif coin.coinbase:
        return hint_owner(hint, coin.coin.puzzle_hash), [], 'parent'
    else:
        source, coin_id, height = 'parent', coin.coin.parent_coin_info, coin.confirmed_block_index
    out = RPC.call_rpc_node('get_puzzle_and_solution', coin_id=bytes(coin_id).hex(), height=height)
    if not out:
        return hint_owner(hint, coin.coin.puzzle_hash), [], source
    puzzle = PyProgram.fromhex(out['puzzle_reveal'])
    nodes = unroll_puzzle_to_nodes(puzzle) if source == 'coin' else None
    return hint_owner(hint, coin.coin.puzzle_hash, nodes), puzzle_data(puzzle), source




































CLVM_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|[()]|[^\s()]+')


def clvm_tokens(program) -> list:
    """A program as its disassembled text in nested lists, an atom a string (plain data: it can
    leave a thread, a Program can not), for clvm_lines"""
    stack = [[]]
    for token in CLVM_TOKEN.findall(disassemble_puzzle(bytes(program))):
        if token == '(':
            stack.append([])
        elif token == ')' and len(stack) > 1:
            done = stack.pop()
            stack[-1].append(done)
        else:
            stack[-1].append(token)
    while len(stack) > 1:  # not closed: keep what was read
        done = stack.pop()
        stack[-1].append(done)
    return stack[0][0] if len(stack[0]) == 1 else stack[0]


def clvm_lines(tokens, width: int) -> list:
    """clvm_tokens laid out to read: a list that fits in width goes on one line; a longer one
    keeps its first items on its line while they fit, and the rest go one a line under it, 2
    columns in (an atom longer than the width stays whole)"""
    def flat(node):
        return node if isinstance(node, str) else '(' + ' '.join(flat(n) for n in node) + ')'

    # the length of each list on one line, once: the text itself is made only where it fits
    lengths = {}

    def length(node):
        if isinstance(node, str):
            return len(node)
        if id(node) not in lengths:
            lengths[id(node)] = sum(map(length, node)) + max(len(node) - 1, 0) + 2
        return lengths[id(node)]

    def lay(node, indent):
        if isinstance(node, str) or indent + length(node) <= width or not node:
            return [' ' * indent + flat(node)]
        first = lay(node[0], indent + 1)
        lines = [' ' * indent + '(' + first[0][indent + 1:]] + first[1:]
        rest = node[1:]
        # the next items on the line of the first one, while it is one line and they fit
        while rest and len(first) == 1:
            if len(lines[-1]) + 1 + length(rest[0]) + 1 > width:
                break
            lines[-1] += ' ' + flat(rest[0])
            rest = rest[1:]
        for child in rest:
            lines += lay(child, indent + 2)
        lines[-1] += ')'
        return lines
    return lay(tokens, 0)


def format_chia_lisp_level(lisp_code, max_depth_level):
    """
    Attempts to format Chia Lisp code stopping at a certain level

    Args:
        lisp_code: A string containing the Chialisp code.
        max_level: number after stopping splitting code

    Returns:
        A string containing the formatted Chialisp code.
    """

    depth_level = 0
    indent_string = "  "
    current_line_lev = 0
    current_line = ""
    len_current_line = 0
    max_line_len = 90
    formatted_lines = []

    # Add spaces around parentheses for easier splitting
    spaced_code = re.sub(r"(\(|\))", r" \1 ", lisp_code)
    tokens = spaced_code.split()

#    for i, token in enumerate(tokens):
    i = 0
    while i < len(tokens):
        token = tokens[i]

        if token == '(':
            if len(current_line) > 0:
                if depth_level < max_depth_level:
                    formatted_lines.append(indent_string * (current_line_lev) + current_line)
                    current_line = token
                    current_line_lev = depth_level
                    depth_level += 1
                else:
                    depth_level += 1
                    current_line = current_line + ' ' + token
            else:
                current_line = token
                current_line_lev = depth_level
                depth_level += 1

        elif token == ')':
            if depth_level <= max_depth_level:
                if len(current_line) > 0:
                    current_line = current_line + token
                    formatted_lines.append(indent_string * current_line_lev + current_line)
                    current_line = ""
                    depth_level -= 1
                else:
                    depth_level -= 1
                    formatted_lines.append(indent_string * depth_level + token)
            else:
                depth_level -= 1
                current_line = current_line + token
        elif tokens[i - 1] == ')' and tokens[i + 1] == '(' and len(current_line) == 0:
            formatted_lines.append(indent_string * depth_level + token)
        else:
            current_line = current_line + ' ' + token

        i += 1

    return "\n".join(formatted_lines)
