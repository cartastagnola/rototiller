"""Inferred custody: who can spend a puzzle whose layer is not in the catalog, read from its
code (EXPLORING: classification, internal/classification.md).

The code is read statically: the spend paths (every if, the functions of a compiled mod's
table, the paths that raise dropped), on each path the conditions it builds and where their
values come from (a constant, a hash of the code, a curried value, the solution), then rules
decide the custody from what every path needs (a signature, a singleton, another coin, or
nothing). Measured on review answers with resources/puzzles/guess.py score: 134 of
161 mods nobody had used to fix it (2026-11-24).

Entry point: infer_custody(puzzle, parent_layers, behaviour, code_matches). PUZZLEtiller's
walk_custody uses it for an unknown innermost puzzle (origin 'inferred').
"""
from __future__ import annotations

from chia.types.blockchain_format.program import Program as PyProgram
from chia_rs import G1Element

import src.CONFtiller as CONF
import src.PUZZLEtiller as PUZ

# EXPLORING: classification (internal/classification.md)

OP_NAMES = {
    -10: "NEW_OWNER(-10)",
    -2: "RUN_TAIL(-2)",
    1: "REMARK",
    43: "AGG_SIG_PARENT",
    44: "AGG_SIG_PUZZLE",
    45: "AGG_SIG_AMOUNT",
    46: "AGG_SIG_PUZZLE_AMOUNT",
    47: "AGG_SIG_PARENT_AMOUNT",
    48: "AGG_SIG_PARENT_PUZZLE",
    49: "AGG_SIG_UNSAFE",
    50: "AGG_SIG_ME",
    51: "CREATE_COIN",
    52: "RESERVE_FEE",
    60: "CREATE_COIN_ANN",
    61: "ASSERT_COIN_ANN",
    62: "CREATE_PUZ_ANN",
    63: "ASSERT_PUZ_ANN",
    64: "ASSERT_CONCURRENT_SPEND",
    65: "ASSERT_CONCURRENT_PUZ",
    66: "SEND_MESSAGE",
    67: "RECEIVE_MESSAGE",
    70: "ASSERT_MY_COIN_ID",
    71: "ASSERT_MY_PARENT_ID",
    72: "ASSERT_MY_PUZZLEHASH",
    73: "ASSERT_MY_AMOUNT",
    74: "ASSERT_MY_BIRTH_SECONDS",
    75: "ASSERT_MY_BIRTH_HEIGHT",
    76: "ASSERT_EPHEMERAL",
    80: "ASSERT_SECONDS_REL",
    81: "ASSERT_SECONDS_ABS",
    82: "ASSERT_HEIGHT_REL",
    83: "ASSERT_HEIGHT_ABS",
    84: "ASSERT_BEFORE_SECONDS_REL",
    85: "ASSERT_BEFORE_SECONDS_ABS",
    86: "ASSERT_BEFORE_HEIGHT_REL",
    87: "ASSERT_BEFORE_HEIGHT_ABS",
}
AGG_SIG_OPS = {43, 44, 45, 46, 47, 48, 49, 50}
TIMELOCK_OPS = {80, 81, 82, 83, 84, 85, 86, 87}


# --- the compiled mod and its curried values -----------------------------------------------

def resolve_env2(table: PyProgram, path: int) -> PyProgram | None:
    """Resolve an even CLVM environment path (>= 2) inside argument 2 (the table or first arg)."""
    if path < 2 or path % 2 != 0:
        return None
    cur = table
    p = path >> 1
    while p > 1:
        if cur.pair is None:
            return None
        cur = cur.pair[1] if (p & 1) else cur.pair[0]
        p >>= 1
    return cur


def is_compiled(mod: PyProgram) -> bool:
    """True when mod is a compiled mod with a table, not a mod curried with one value: the
    function rule (PUZ.is_compiled_mod), or a table of constants (PUZ.looks_like_constants_table)"""
    if PUZ.is_compiled_mod(mod):
        return True
    form = PUZ.compiled_form(mod)
    return form is not None and PUZ.looks_like_constants_table(form[1])


def uncurry_puzzle_instance(program: PyProgram) -> tuple[PyProgram, PyProgram | None, list[PyProgram]]:
    """Peel the curried values off a puzzle, stopping at a catalog puzzle or at a compiled mod.
    Returns (whole_mod, its table or None, the curried values, outermost first)"""
    levels = []
    cur = program
    for _ in range(8):
        h = PUZ.program_hash(cur).hex()
        if h in CONF.KNOWN_PUZZLES or is_compiled(cur):
            break
        mod, args = cur.uncurry()
        if mod is cur:  # uncurry gives the program itself when it is not curried
            break
        levels.append(list(args.as_iter()))
        cur = mod
    user_args = [a for level in reversed(levels) for a in level]
    body, targs = cur.uncurry()
    tlist = list(targs.as_iter()) if body is not cur else []
    table = tlist[0] if len(tlist) == 1 else None
    return cur, table, user_args


# --- 2a. Spend paths: the conditions of each way to spend ---------------------------------------

PATH_CAP = 512        # more paths than this: give up the paths (None), the rules use the union
SIG_TAG = "sig"       # a signature on the path (an AGG_SIG on a message that is not constant, or secp)
REPLAY_TAG = "replayable sig"  # an AGG_SIG on a constant message: anyone can resend it
DELEGATE_TAG = "delegates"     # the path runs a puzzle of the solution or of a curried value
LOOP_TAG = "loop"              # a function of the table calls itself on this path


class _TooMany(Exception):
    pass


def _product(a: set, b: set) -> set:
    out = {x | y for x in a for y in b}
    if len(out) > PATH_CAP:
        raise _TooMany
    return out


def _args(node: PyProgram) -> list:
    out = []
    while node.pair is not None:
        out.append(node.pair[0])
        node = node.pair[1]
    return out


def _head_opcode(head: PyProgram, env2) -> int | None:
    """The condition opcode a (c HEAD ...) puts first, when HEAD is a constant"""
    if head.pair is not None and head.pair[0].atom == b"\x01" and head.pair[1].pair is None:
        atom = head.pair[1].atom
        if 0 < len(atom) <= 2:
            v = int.from_bytes(atom, "big", signed=True)
            return v if v in OP_NAMES else None
    elif head.pair is None and head.atom and 0 < len(head.atom) <= 3 and env2 is not None:
        path = int.from_bytes(head.atom, "big")
        target = env2 if path == 2 else resolve_env2(env2, path) if path >= 4 and path % 2 == 0 else None
        if target is not None and target.pair is None and 0 < len(target.atom) <= 2:
            v = int.from_bytes(target.atom, "big", signed=True)
            return v if v in OP_NAMES and v != 1 else None
    return None


def _is_constant(node: PyProgram, env2) -> bool:
    """A quoted atom, or a path to an atom of the table"""
    if node.pair is not None:
        return node.pair[0].atom == b"\x01" and node.pair[1].pair is None
    if node.atom and 0 < len(node.atom) <= 3 and env2 is not None:
        path = int.from_bytes(node.atom, "big")
        if path >= 4 and path % 2 == 0:
            target = resolve_env2(env2, path)
            return target is not None and target.pair is None
    return False


# Where a value comes from: the model of the environment. A leaf is a frozenset of labels:
# 'const' (a small constant), 'hash' (a 32 or 48 byte constant of the code, not one of the curry
# hash constants every compiled mod has), 'curried:N' (part of the Nth curried value),
# 'sol:P' (the solution at path P), 'computed' (built by an operator or a function from the
# others). A pair is ('cons', first, rest); the table of a compiled mod is ('table', program).
CONST = frozenset({"const"})
CURRY_CONSTANTS = {bytes.fromhex(h) for h in (
    "4bf5122f344554c53bde2ebb8cd2b7e3d1600ad631c385a5d7cce23c7785459a",
    "9dcf97a184f32623d11a73124ceb99a5709b083721e878a16d78f596718ba7b2",
    "a12871fee210fb8619291eaea194581cbd2531e4b23759d225f6806923f63222",
    "a8d5dd63fba471ebcb1f3e8f7c1e1879b7152a6e7298a91ce119a63400ade7c5",
    "02a12871fee210fb8619291eaea194581cbd2531e4b23759d225f6806923f63222",
    "02a8d5dd63fba471ebcb1f3e8f7c1e1879b7152a6e7298a91ce119a63400ade7c5",
    "02ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff")}
FREE_DEST = "free dest"          # a CREATE_COIN to a puzzle hash chosen in the solution
FIXED_DEST = "fixed dest"        # a CREATE_COIN to a curried puzzle hash or one of the code
COMPUTED_DEST = "computed dest"  # a CREATE_COIN to a puzzle hash computed from curried values (itself, a child)


def _atom_source(atom: bytes) -> frozenset:
    return frozenset({"hash"}) if len(atom) >= 32 and atom not in CURRY_CONSTANTS else CONST


def _code_source(node: PyProgram) -> frozenset:
    """A quoted constant: 'hash' when it holds a hash or a key of its own, else 'const'"""
    stack = [node]
    while stack:
        n = stack.pop()
        if n.pair is not None:
            stack += [n.pair[0], n.pair[1]]
        elif len(n.atom) >= 32 and n.atom not in CURRY_CONSTANTS:
            return frozenset({"hash"})
    return CONST


def _compose(p: int, q: int) -> int:
    """The path of q taken inside the node at path p"""
    k, m = p.bit_length() - 1, q.bit_length() - 1
    return ((q - (1 << m)) << k) | (p - (1 << k)) | (1 << (k + m))


def _extend(leaf: frozenset, path: int) -> frozenset:
    """A part of a leaf: the solution at a deeper path, the same label for the others"""
    return frozenset(f"sol:{_compose(int(x[4:]), path)}" if x.startswith("sol:") else x for x in leaf)


def _lookup(model, path: int):
    if path == 0:
        return CONST
    while path > 1:
        if isinstance(model, tuple) and model[0] == "cons":
            model = model[2] if path & 1 else model[1]
            path >>= 1
        elif isinstance(model, tuple) and model[0] == "table":
            node = model[1]
            while path > 1:
                if node.pair is None:
                    return CONST
                node = node.pair[1] if path & 1 else node.pair[0]
                path >>= 1
            return _atom_source(node.atom) if node.pair is None else CONST
        else:
            return _extend(model, path)
    return model


def _flatten(model) -> frozenset:
    if isinstance(model, tuple):
        return _flatten(model[1]) | _flatten(model[2]) if model[0] == "cons" else frozenset()
    return model


def _model(expr: PyProgram, env, depth: int = 0):
    """Where the value of expr comes from, in the environment model env"""
    if depth > 200:
        return frozenset({"computed"})
    if expr.pair is None:
        return CONST if not expr.atom else _lookup(env, int.from_bytes(expr.atom, "big"))
    op, rest = expr.pair
    if op.pair is not None:
        return frozenset({"computed"})
    if op.atom == b"\x01":
        return _atom_source(rest.atom) if rest.pair is None else _code_source(rest)
    args = _args(rest)
    if op.atom == b"\x04" and len(args) == 2:
        return ("cons", _model(args[0], env, depth + 1), _model(args[1], env, depth + 1))
    if op.atom in (b"\x05", b"\x06") and len(args) == 1:
        return _lookup(_model(args[0], env, depth + 1), 2 if op.atom == b"\x05" else 3)
    if op.atom == b"\x02" and len(args) == 2:  # a function or code: its value from its arguments
        return _flatten(_model(args[1], env, depth + 1)) | {"computed"}
    out = frozenset({"computed"})
    for a in args:
        out |= _flatten(_model(a, env, depth + 1))
    return out


def _sol_paths(labels) -> frozenset:
    return frozenset(int(x[4:]) for x in labels if x.startswith("sol:"))


def _dest_tags(source) -> set:
    """FIXED_DEST or COMPUTED_DEST, or FREE_DEST with ('free', its solution paths)"""
    labels = _flatten(source)
    bound = {x for x in labels if x == "hash" or x.startswith("curried:")}
    if bound:
        return {COMPUTED_DEST if "computed" in labels else FIXED_DEST}
    sol = _sol_paths(labels)
    return {FREE_DEST, ("free", sol)} if sol else {FIXED_DEST}


def _inside(d: int, c: int) -> bool:
    """True when the node at path d is the node at path c or inside it"""
    k = c.bit_length() - 1
    return d == c or (d.bit_length() > k + 1 and (d & ((1 << k) - 1)) == c - (1 << k))


def free_recipients(path: frozenset) -> bool:
    """True when the path pays a recipient chosen in the solution and no check on the path
    binds it to a curried value or a hash of the code ((= X Y), X from the solution)"""
    checked = {c for x in path if isinstance(x, tuple) and x[0] == "checked" for c in x[1]}
    for x in path:
        if isinstance(x, tuple) and x[0] == "free":
            if not all(any(_inside(d, c) for c in checked) for d in x[1]):
                return True
    return False


def _key_id(source, expr: PyProgram):
    labels = frozenset(x for x in _flatten(source) if x not in ("computed", "const"))
    return ("pk", labels or expr.get_tree_hash())


def spend_paths(whole_mod: PyProgram, table: PyProgram | None, user_args: list) -> list | None:
    """The ways to spend a puzzle mod, statically: a frozenset per path of the condition opcodes
    it builds and the tags SIG_TAG, REPLAY_TAG, DELEGATE_TAG, LOOP_TAG, the kind of each
    CREATE_COIN recipient (FREE_DEST, FIXED_DEST, COMPUTED_DEST) and ('pk', where the key comes
    from) for each signature. The code is split at every if (strict, or lazy
    (a (i C (q . T) (q . E)) 1)); a path that raises (x) is dropped; a function of the table,
    (a PATH (c 2 ...)), is followed (not again inside itself: a loop counts once). The values are
    followed in a model of the environment (_model). None when there are more than PATH_CAP paths"""
    env2 = table if table is not None else (user_args[0] if user_args else None)
    empty = {frozenset()}
    env0 = frozenset({"sol:1"})
    for n in range(len(user_args), 0, -1):
        env0 = ("cons", frozenset({f"curried:{n}"}), env0)

    def walk(node: PyProgram, active: frozenset, depth: int, env) -> set:
        if node.pair is None or depth > 400:
            return empty
        op, rest = node.pair
        if op.pair is not None or not op.atom:
            return empty
        opv = op.atom
        args = _args(rest)
        if opv == b"\x01":  # quoted
            return empty
        if opv == b"\x08":  # raise: no path
            return set()
        if opv in (b"\x13\xd6\x1f\x00", b"\x1c\x3a\x8f\x00"):  # secp verify
            return {p | {SIG_TAG} for p in all_args(args, active, depth, env)}
        if opv == b"\x03" and len(args) == 3:  # strict if
            return _product(walk(args[0], active, depth + 1, env),
                            walk(args[1], active, depth + 1, env) | walk(args[2], active, depth + 1, env))
        if opv == b"\x02" and args:  # apply
            fn, env_expr = args[0], (args[1] if len(args) > 1 else None)
            env_paths = walk(env_expr, active, depth + 1, env) if env_expr is not None else empty
            new_env = _model(env_expr, env) if env_expr is not None else env
            if fn.pair is not None and fn.pair[0].atom == b"\x03":  # (a (i C (q . T) (q . E)) ENV)
                c_t_e = _args(fn.pair[1])
                if len(c_t_e) == 3:
                    branches = set()
                    for br in c_t_e[1:]:
                        quoted = br.pair is not None and br.pair[0].atom == b"\x01"
                        branches |= walk(br.pair[1] if quoted else br, active, depth + 1, new_env if quoted else env)
                    return _product(_product(walk(c_t_e[0], active, depth + 1, env), branches), env_paths)
            if fn.pair is not None and fn.pair[0].atom == b"\x01":  # (a (q . CODE) ENV): run the code
                return _product(env_paths, walk(fn.pair[1], active, depth + 1, new_env))
            if fn.pair is None and fn.atom and 0 < len(fn.atom) <= 3:
                path = int.from_bytes(fn.atom, "big")
                if path % 2 == 0 and path >= 2 and env2 is not None:  # a function of the table
                    target = env2 if path == 2 else resolve_env2(env2, path)
                    if path in active:
                        return {p | {LOOP_TAG} for p in env_paths}
                    if target is None or target.pair is None:
                        return env_paths
                    return _product(env_paths, walk(target, active | {path}, depth + 1, new_env))
                if path % 2 == 1 and path >= 3:  # a puzzle of the solution or a curried one
                    return {p | {DELEGATE_TAG} for p in env_paths}
            return _product(walk(fn, active, depth + 1, env), env_paths)
        if opv == b"\x04" and len(args) == 2:  # cons: maybe a condition
            out = _product(walk(args[0], active, depth + 1, env), walk(args[1], active, depth + 1, env))
            code = _head_opcode(args[0], env2)
            if code is None:
                return out
            tags = {code}
            tail = args[1]
            quoted_tail = tail.pair is not None and tail.pair[0].atom == b"\x01"
            cond_args = []
            if tail.pair is not None and tail.pair[0].atom == b"\x04":
                first_rest = _args(tail.pair[1])
                if len(first_rest) == 2:
                    cond_args.append(first_rest[0])
                    if first_rest[1].pair is not None and first_rest[1].pair[0].atom == b"\x04":
                        second = _args(first_rest[1].pair[1])
                        if second:
                            cond_args.append(second[0])
            if code == 51:
                tags |= {FIXED_DEST} if quoted_tail or not cond_args else _dest_tags(_model(cond_args[0], env))
            if code in (70, 71, 72) and cond_args:  # ASSERT_MY_COIN_ID, _PARENT_ID, _PUZZLEHASH bind their value
                bound = _sol_paths(_flatten(_model(cond_args[0], env)))
                if bound:
                    tags.add(("checked", bound))
            if code in AGG_SIG_OPS:
                constant = quoted_tail or (len(cond_args) > 1 and _is_constant(cond_args[1], env2))
                tags.add(REPLAY_TAG if constant else SIG_TAG)
                if not constant and cond_args:
                    tags.add(_key_id(_model(cond_args[0], env), cond_args[0]))
            return {p | tags for p in out}
        if opv == b"\x09" and len(args) == 2:  # (= X Y): a check that binds solution values
            out = all_args(args, active, depth, env)
            sides = [_flatten(_model(a, env)) for a in args]
            for this, other in ((sides[0], sides[1]), (sides[1], sides[0])):
                if any(x == "hash" or x.startswith("curried:") for x in other) and _sol_paths(this):
                    out = {p | {("checked", _sol_paths(this))} for p in out}
            return out
        return all_args(args, active, depth, env)

    def all_args(args, active, depth, env):
        out = empty
        for a in args:
            out = _product(out, walk(a, active, depth + 1, env))
        return out

    try:
        return [frozenset(p) for p in walk(whole_mod, frozenset(), 0, env0)]
    except _TooMany:
        return None


# --- 2. Static bytecode feature & opcode extraction ----------------------------------------------

def extract_static_features(whole_mod: PyProgram, table: PyProgram | None, user_args: list[PyProgram]) -> dict:
    """Extract emitted condition opcodes, cryptographic/arithmetic primitives, delegated apply
    calls, and curried value types from a puzzle mod and its curried arguments."""
    env2_source = table if table is not None else (user_args[0] if user_args else None)
    opcodes = set()
    primitives = set()

    if whole_mod.atom == b"\x01":  # the program 1 (an atom), without serializing a big mod
        primitives.add("identity_passthrough")

    stack = [whole_mod]
    while stack:
        n = stack.pop()
        if n.pair is None:
            continue
        a, b = n.pair
        if a.pair is None and a.atom:
            op_bytes = a.atom
            if op_bytes in (b"\x13\xd6\x1f\x00", b"\x1c\x3a\x8f\x00"):
                primitives.add("secp_verify")
            elif op_bytes == b"\x1d":  # point_add (29)
                primitives.add("point_add")
            elif op_bytes == b"\x1e":  # pubkey_for_exp (30)
                primitives.add("pubkey_for_exp")
            elif op_bytes == b"\x14":  # divmod (20)
                primitives.add("divmod")
            elif op_bytes in (b"\x12", b"\x13"):  # * (18), / (19)
                primitives.add("mul_div")
            elif op_bytes == b"\x24":  # softfork (36)
                primitives.add("softfork")
            elif op_bytes == b"\x09" and b.pair is not None:  # = (9): check if comparing (sha256 ...)
                lhs = b.pair[0]
                rhs = b.pair[1].pair[0] if b.pair[1].pair is not None else None
                for side in (lhs, rhs):
                    if side is not None and side.pair is not None and side.pair[0].atom == b"\x0b":  # sha256 (11)
                        primitives.add("sha256_eq")
            elif op_bytes == b"\x02" and b.pair is not None:
                # (a TARGET ARGS): check if TARGET is a solution/curried path (odd path >= 3) or self-recursion (path 2)
                target = b.pair[0]
                if target.pair is None and target.atom and 0 < len(target.atom) <= 3:
                    tp = int.from_bytes(target.atom, "big")
                    if tp >= 3 and tp % 2 == 1:
                        primitives.add("delegates_puzzle")
                    elif tp == 2:
                        primitives.add("self_recursive")
            elif op_bytes == b"\x04" and b.pair is not None:
                # (c HEAD TAIL): check if HEAD is a condition opcode constant or table path
                head = b.pair[0]
                tail = b.pair[1].pair[0] if b.pair[1].pair is not None else None
                if tail is not None and tail.pair is None and tail.atom and 0 < len(tail.atom) <= 2:
                    tp = int.from_bytes(tail.atom, "big")
                    if tp >= 3 and tp % 2 == 1:
                        primitives.add("returns_solution_conditions")
                val = None
                if head.pair is not None and head.pair[0].atom == b"\x01" and head.pair[1].pair is None:
                    atom = head.pair[1].atom
                    if 0 < len(atom) <= 2:
                        val = int.from_bytes(atom, "big", signed=True)
                        if val == 1:
                            opcodes.add(1)  # literal (q . 1) REMARK opcode
                elif head.pair is None and head.atom and 0 < len(head.atom) <= 3 and env2_source is not None:
                    path = int.from_bytes(head.atom, "big")
                    if path == 2 and env2_source.pair is None and 0 < len(env2_source.atom) <= 2:
                        val = int.from_bytes(env2_source.atom, "big", signed=True)
                    elif path >= 4 and path % 2 == 0:
                        resolved = resolve_env2(env2_source, path)
                        if resolved is not None and resolved.pair is None and 0 < len(resolved.atom) <= 2:
                            val = int.from_bytes(resolved.atom, "big", signed=True)
                if val in OP_NAMES and (val != 1 or head.pair is not None):
                    opcodes.add(val)
        stack.append(b)
        stack.append(a)

    # Inspect curried arguments & table for embedded catalog puzzle hashes
    arg_types = []
    known_mods_in_args = []
    pubkeys = 0
    empty_pubkeys = 0
    timelock_tuples = []

    def scan_atoms(root: PyProgram, is_table: bool = False):
        nonlocal pubkeys, empty_pubkeys
        st = [root]
        while st:
            node = st.pop()
            if node.pair is not None:
                f, r = node.pair
                if not is_table and f.pair is None and 0 < len(f.atom) <= 2 and r.pair is not None and r.pair[1].atom == b"":
                    op_v = int.from_bytes(f.atom, "big", signed=True)
                    if op_v in TIMELOCK_OPS:
                        timelock_tuples.append(OP_NAMES[op_v])
                        opcodes.add(op_v)
                st.append(r)
                st.append(f)
                continue
            atom = node.atom
            if len(atom) == 32:
                h = atom.hex()
                if h in CONF.KNOWN_PUZZLES and not h.startswith("4bf5122f") and not h.startswith("9dcf97a1"):
                    known_mods_in_args.append(CONF.KNOWN_PUZZLES[h]["name"])
            elif not is_table and len(atom) == 48:
                if atom == PUZ.G1_INFINITY:
                    empty_pubkeys += 1
                else:
                    try:
                        G1Element.from_bytes(atom)
                        pubkeys += 1
                    except Exception:
                        pass

    if table is not None:
        scan_atoms(table, is_table=True)
    for a in user_args:
        kind, meaning = PUZ.describe_curried_arg(a)
        arg_types.append(f"{kind} ({meaning})" if meaning else kind)
        scan_atoms(a, is_table=False)

    return {
        "paths": spend_paths(whole_mod, table, user_args),
        "opcodes": sorted(opcodes),
        "opcode_names": [OP_NAMES[o] for o in sorted(opcodes)],
        "primitives": sorted(primitives),
        "arg_types": arg_types,
        "known_mods_in_args": sorted(set(known_mods_in_args)),
        "pubkeys": pubkeys,
        "empty_pubkeys": empty_pubkeys,
        "timelock_tuples": timelock_tuples,
    }


# --- 4. Algorithmic custody & purpose classifier -------------------------------------------------

def recognize_inner_puzzle(puzzle: PyProgram, parent_layers: list[str], features: dict,
                           beh_entry: dict | None = None, code_matches: list[str] | None = None) -> dict:
    """Algorithmically recognize the custody, role, and a short human-readable summary of an
    innermost puzzle from its static bytecode features, curried arguments, outer layers, code
    matches, and optional behaviour.json template."""
    ops = set(features["opcodes"])
    prims = set(features["primitives"])
    known_args = set(features["known_mods_in_args"])
    pubkeys = features["pubkeys"]
    arg_types = features["arg_types"]
    code_matches = code_matches or []
    if beh_entry and "hint" not in beh_entry:  # behaviour.json names it custody_hint
        beh_entry = dict(beh_entry, hint=beh_entry.get("custody_hint"))

    has_agg_sig = bool(ops & AGG_SIG_OPS) or ("secp_verify" in prims)
    reasons = []
    # the spend paths: a key is the custody only when every way to spend needs a signature. A
    # path that runs a puzzle of the solution is delegated (its custody is that puzzle's), not
    # open; a signature on a constant message can be resent by anyone, it does not gate
    paths = features.get("paths")
    signer_keys = {x for p in paths or [] for x in p if isinstance(x, tuple) and x[0] == "pk"}
    open_all = [p for p in paths or [] if SIG_TAG not in p and DELEGATE_TAG not in p
                and any(isinstance(x, int) for x in p)]
    # an open path where the spender chooses a recipient, and no other coin takes part
    free_open = [p for p in open_all if free_recipients(p) and not p & {61, 63, 64, 65, 67}]
    if has_agg_sig and paths:
        signed = [p for p in paths if SIG_TAG in p]
        # an unsigned path that only recreates the coin (its puzzle hash computed from its
        # curried values) leaves the value with the key
        open_paths = [p for p in open_all if not (COMPUTED_DEST in p and FIXED_DEST not in p
                                                  and not free_recipients(p))]
        if open_paths:
            has_agg_sig = False
            ops = {x for p in open_paths for x in p if isinstance(x, int)} - AGG_SIG_OPS
            reasons.append(f"{len(open_paths)} of {len(paths)} spend paths need no signature"
                           + ("" if signed else " (its signatures are on a constant message)"))
    has_settlement_arg = any("settlement_payments" in m for m in known_args)
    has_singleton_arg = any("singleton_top_layer" in m for m in known_args)
    has_launcher_arg = any("singleton_launcher" in m for m in known_args)
    has_nft_state_arg = any("nft_state_layer" in m for m in known_args)
    has_cat_arg = any("cat" in m for m in known_args)
    under_nft_ownership = any("nft_ownership_layer" in l for l in parent_layers)
    under_singleton = any("singleton_top_layer" in l for l in parent_layers)
    under_cat = any("cat" in l for l in parent_layers)
    under_action = any("action" in l for l in parent_layers)

    custody = "UNKNOWN"
    summary = "unknown contract"

    # Rule 0: Identity passthrough (program 1)
    if "identity_passthrough" in prims:
        return {
            "custody": "ANYONE",
            "summary": "identity passthrough (returns solution as conditions)",
            "reasons": ["program is 1 (returns its solution arguments as conditions)"],
        }

    # Rule 0b: High-confidence catalog code match (>= 50% match, not 'inside')
    top_match = next((m for m in code_matches if "%" in m and "inside" not in m), None)
    top_share = int(top_match.split("%")[0]) if top_match and top_match.split("%")[0].isdigit() else 0
    if top_match and top_share >= 50 and "finalizer" in top_match and under_action:
        return {
            "custody": "CONTRACT",
            "summary": f"slot-machine action finalizer ({top_match})",
            "reasons": [f"shares code with catalog finalizer ({top_match}) under slot_machine: action"],
        }

    # Rule 1: On-chain NFT minter / vending machine or multi-layer pool singleton
    if has_launcher_arg and has_nft_state_arg:
        if under_cat:
            custody = "CONTRACT"
            summary = "CAT-paid on-chain NFT minter / vending machine (verifies NFT launcher from CAT payment)"
            reasons.append("inside CAT v2, curries singleton_launcher + nft_state_layer and asserts puzzle announcement")
        else:
            custody = "CONTRACT"
            summary = "on-chain NFT minter / vending machine (builds NFT puzzle hash and launches singleton)"
            reasons.append("curries singleton_launcher + nft_state_layer + nft_ownership_layer and emits CREATE_COIN(51)")
        return {"custody": custody, "summary": summary, "reasons": reasons}

    if under_singleton and has_singleton_arg and has_settlement_arg:
        return {
            "custody": "CONTRACT",
            "summary": "AMM / orderbook pool singleton contract (coordinates singleton state, reserves, and settlement_payments)",
            "reasons": ["inside singleton_top_layer, curries singleton_top_layer + settlement_payments"],
        }

    # Rule 1b: a signature, but every path also needs a singleton it knows (its announcement or
    # message): the singleton decides, the key only confirms
    if (has_agg_sig and has_singleton_arg and paths
            and all(p & {63, 67} for p in paths if any(isinstance(x, int) for x in p))):
        return {
            "custody": "SINGLETON",
            "summary": "signed spend authorized by a known singleton (ASSERT_PUZ_ANN / RECEIVE_MESSAGE + AGG_SIG)",
            "reasons": reasons + ["every spend path asserts the announcement or message of a curried singleton"],
        }

    # Rule 2: Key / signature controlled
    if has_agg_sig:
        if 49 in ops and any("text" in a for a in arg_types):
            custody = "KEY"
            summary = "signed limit-order / trade intent (AGG_SIG_UNSAFE + order parameters)"
            reasons.append("emits AGG_SIG_UNSAFE(49) with curried pubkey and trade/vote text")
        elif has_launcher_arg and pubkeys >= 1:
            custody = "KEY"
            summary = "signed singleton / NFT launcher helper (launches singleton or returns change)"
            reasons.append("emits AGG_SIG_ME(50) + ASSERT_COIN_ANN(61) + CREATE_COIN(51) and curries singleton_launcher + pubkey")
        elif len(signer_keys) > 1 or (pubkeys > 1 and paths is None):
            custody = "KEYS"
            summary = f"multi-signature / channel / threshold puzzle ({pubkeys} curried pubkeys)"
            reasons.append(f"emits signature condition with {pubkeys} curried pubkeys")
        elif pubkeys > 1 and len(signer_keys) == 1:
            custody = "KEY"
            summary = f"single-key signed puzzle ({pubkeys} curried pubkeys, one signs)"
            reasons.append("every signature is by the same key, whatever the other curried pubkeys")
        elif ops & TIMELOCK_OPS:
            custody = "KEY"
            summary = f"timelocked / clawback signed puzzle (AGG_SIG + {[OP_NAMES[o] for o in sorted(ops & TIMELOCK_OPS)]})"
            reasons.append(f"emits signature condition with timelock {[OP_NAMES[o] for o in sorted(ops & TIMELOCK_OPS)]}")
        else:
            custody = "KEY"
            summary = "single-key signed puzzle (AGG_SIG / secp_verify)"
            reasons.append(f"emits {sorted(ops & AGG_SIG_OPS) or ['secp_verify']} with {pubkeys} curried pubkey(s)")

    # Rule 3: Offer / settlement payments controlled
    elif (has_settlement_arg and not has_singleton_arg) or (
            ops == {51, 62} and pubkeys == 0 and not arg_types
            and ("self_recursive" in prims or any(LOOP_TAG in p for p in paths or []))):
        custody = "OFFER"
        if under_nft_ownership or -10 in ops:
            if features["timelock_tuples"]:
                summary = f"expiring NFT offer / listing adapter ({', '.join(features['timelock_tuples'])})"
                reasons.append("emits NEW_OWNER(-10) + ASSERT_PUZ_ANN(63) + CREATE_COIN(51) to curried settlement_payments with timelock")
            else:
                summary = "NFT offer / marketplace listing adapter (transfers NFT on settlement_payments announcement)"
                reasons.append("emits NEW_OWNER(-10) + ASSERT_PUZ_ANN(63) + CREATE_COIN(51) to curried settlement_payments")
        elif "divmod" in prims or "mul_div" in prims:
            summary = "offer settlement / taker fee puzzle (CREATE_COIN + CREATE_PUZ_ANN with fee split)"
            reasons.append("emits CREATE_COIN(51) + CREATE_PUZ_ANN(62) with arithmetic fee calculation")
        else:
            summary = "settlement payments (offer puzzle)"
            reasons.append("emits CREATE_COIN(51) + CREATE_PUZ_ANN(62) with no signature requirement")

    # Rule 4: Singleton / message controlled (RECEIVE_MESSAGE 67, SEND_MESSAGE 66, or p2_singleton announcement handshake)
    elif (67 in ops and not has_singleton_arg and not under_singleton
          and not any("singleton" in m for m in known_args)):
        custody = "CONTRACT"
        summary = "locked on a message from a puzzle (RECEIVE_MESSAGE, no singleton curried)"
        reasons.append("emits RECEIVE_MESSAGE(67) but curries no singleton: the sender is a plain puzzle")

    elif 67 in ops or (63 in ops and (has_singleton_arg or {60, 63, 70} <= ops)) or (66 in ops and 71 in ops):
        if under_singleton and (66 in ops or 67 in ops):
            custody = "CONTRACT"
            summary = "stateful singleton contract communicating via coin messages (SEND_MESSAGE / RECEIVE_MESSAGE)"
            reasons.append(f"inside singleton_top_layer, emits {[OP_NAMES[o] for o in sorted(ops & {66, 67})]}")
        elif 66 in ops and 67 in ops:
            custody = "SINGLETON"
            summary = "bidirectional message coin / pot contract (SEND_MESSAGE + RECEIVE_MESSAGE with singleton)"
            reasons.append("emits both SEND_MESSAGE(66) and RECEIVE_MESSAGE(67) with curried singleton")
        elif 66 in ops:
            custody = "CONTRACT"
            summary = "singleton controller / message sender (SEND_MESSAGE)"
            reasons.append("emits SEND_MESSAGE(66) to delegate or authorize child spends")
        else:
            custody = "SINGLETON"
            summary = "delegated to a controlling singleton (RECEIVE_MESSAGE / p2_singleton announcement handshake)"
            reasons.append(f"emits {[OP_NAMES[o] for o in sorted(ops & {60, 63, 67, 70})]} verifying controlling singleton")

    # Rule 5: Action layer finalizer (under slot_machine: action)
    elif under_action and 51 in ops:
        custody = "CONTRACT"
        summary = "slot-machine action finalizer (recreates state / reserve coin under action layer)"
        reasons.append("runs inside slot_machine: action and emits CREATE_COIN(51) to finalize state")

    # Rule 5a: the spender chooses where the value goes: an open path pays a puzzle hash taken
    # from the solution that no check binds (no signature, no other coin taking part)
    elif free_open:
        custody = "ANYONE"
        summary = "anyone can spend it: the solution chooses the recipients"
        reasons.append("an open spend path pays a puzzle hash from the solution, which no check binds")

    # Rule 5b: Wrapper layer that curries a child puzzle (e.g. custom singleton top layer) or returns solution conditions
    elif any(a.startswith("puzzle ") for a in arg_types) or (ops == {60} and "returns_solution_conditions" in prims):
        if beh_entry and (beh_entry.get("hint") == "signed" or (beh_entry.get("template", {}).get("key") or "").startswith("signed:")):
            custody = "KEY"
            summary = "wrapper / announced-conditions puzzle around a signed inner spend"
            reasons.append("wraps a curried inner puzzle or returns solution conditions, spent with AGG_SIG")
        else:
            custody = "CONTRACT"
            summary = "wrapper / announced-conditions puzzle around an inner spend"
            reasons.append("wraps a curried inner puzzle or returns solution conditions")

    # Rule 5c: committee singleton (many curried pubkeys), before the arithmetic rules
    elif pubkeys > 4 and under_singleton:
        custody = "CONTRACT"
        summary = f"oracle / committee multisig singleton ({pubkeys} curried committee pubkeys)"
        reasons.append(f"inside singleton_top_layer, curries {pubkeys} committee pubkeys")

    # Rule 6: Proportional / fee splitter or arithmetic payout contract (CREATE_COIN + divmod/mul_div)
    elif 51 in ops and ("divmod" in prims or "mul_div" in prims):
        custody = "CONTRACT"
        summary = "proportional royalty / revenue splitter or arithmetic payout contract (CREATE_COIN + divmod/mul_div)"
        reasons.append("emits CREATE_COIN(51) using divmod/mul_div arithmetic across curried parameters")

    # Rule 7: Open / anyone-can-spend coin, launcher, or fixed-destination forwarder
    elif ops and ops <= {1, 51, 52, 60, 62, 70, 71, 72, 73} and not has_agg_sig and not ("divmod" in prims or "mul_div" in prims):
        if ops == {1}:
            custody = "ANYONE"
            summary = "no-op / remark-only puzzle (emits only REMARK)"
            reasons.append("emits only REMARK(1) with no signature or announcement check")
        elif has_launcher_arg:
            custody = "CONTRACT"
            summary = "singleton launcher wrapper (creates and announces singleton_launcher)"
            reasons.append("curries singleton_launcher and emits CREATE_COIN(51) + CREATE_COIN_ANN(60)")
        elif 51 in ops and any(a.startswith("hash 32") or "bridging_puzzle" in a for a in arg_types):
            custody = "CONTRACT"
            summary = "fixed-destination forwarder / claim / bridge deposit puzzle (CREATE_COIN to curried puzzle hash)"
            reasons.append("emits CREATE_COIN(51) with a curried 32-byte destination puzzle hash")
        elif 51 not in ops and ops <= {1, 52, 60, 62, 72, 73}:
            custody = "ANYONE"
            summary = ("anyone-can-spend fee sponsor coin (RESERVE_FEE)" if 52 in ops else
                       f"anyone can spend it: only {[OP_NAMES[o] for o in sorted(ops)]}, which the spender satisfies")
            reasons.append("emits only ASSERT_MY_AMOUNT(73) + RESERVE_FEE(52) with no signature or announcement")
        elif 51 in ops and 60 not in ops and 70 not in ops and (paths is None or free_open):
            custody = "ANYONE"
            summary = "anyone-can-spend coin creator (CREATE_COIN from solution, no signature)"
            reasons.append("emits only CREATE_COIN(51) from solution arguments with no signature or announcement check")
        else:
            custody = "CONTRACT"
            summary = f"state / lineage assertion contract ({[OP_NAMES[o] for o in sorted(ops if 1 not in ops else ops - {1})]})"
            reasons.append(f"emits {[OP_NAMES[o] for o in sorted(ops)]} with curried parameters")

    # Rule 7b: locked on another coin's announcement or a concurrent spend, no singleton, no key
    elif ops & {61, 63, 64, 65} and not has_agg_sig and not ("delegates_puzzle" in prims and 60 in ops):
        custody = "CONTRACT"
        summary = f"locked on another coin ({[OP_NAMES[o] for o in sorted(ops & {61, 63, 64, 65})]}, no key)"
        reasons.append("needs an announcement or a concurrent spend of another coin, and no signature")

    # Rule 8: Announced delegated puzzle wrapper (CREATE_COIN_ANN + delegates_puzzle)
    elif 60 in ops and "delegates_puzzle" in prims:
        custody = "KEY" if (beh_entry and beh_entry.get("hint") == "signed") else "CONTRACT"
        summary = "announced delegated puzzle wrapper (emits CREATE_COIN_ANN and runs delegated puzzle)"
        reasons.append("emits CREATE_COIN_ANN(60) and applies delegated puzzle from solution/args")

    # Rule 9: Hash preimage / self-recursive cost-burner / committee lock
    elif "sha256_eq" in prims and not ops:
        custody = "CONTRACT"
        summary = "SHA256 hash-preimage lock ((= (sha256 preimage) curried_hash))"
        reasons.append("checks (= (sha256 solution_arg) curried_hash) before returning conditions")
    elif "self_recursive" in prims and not ops:
        custody = "ANYONE"
        summary = "self-recursive cost-burner / benchmark puzzle (outputs ())"
        reasons.append("calls (a 2 (c 2 ...)) recursively with no condition constructors")
    elif "delegates_puzzle" in prims and pubkeys > 1:
        custody = "KEYS"
        summary = f"Merkle / multi-key delegated puzzle ({pubkeys} curried pubkeys)"
        reasons.append(f"applies delegated puzzle with {pubkeys} curried pubkeys")
    elif pubkeys > 4 and under_singleton:
        custody = "CONTRACT"
        summary = f"oracle / committee multisig singleton ({pubkeys} curried committee pubkeys)"
        reasons.append(f"inside singleton_top_layer, curries {pubkeys} committee pubkeys")

    # Rule 10: Dynamic behaviour fallback when static opcodes are indirect
    if custody == "UNKNOWN" and beh_entry:
        hint = beh_entry.get("hint")
        tkey = beh_entry.get("template", {}).get("key", "")
        if hint == "signed":
            custody = "KEY"
            summary = f"signed puzzle (from spend behaviour: {tkey})"
            reasons.append(f"runtime spends are signed ({beh_entry.get('runs')} runs: {tkey})")
        elif hint == "by message":
            custody = "SINGLETON"
            summary = f"singleton-controlled via message (from spend behaviour: {tkey})"
            reasons.append(f"runtime spends receive message ({beh_entry.get('runs')} runs: {tkey})")
        elif hint == "by announcement" and has_singleton_arg:
            custody = "SINGLETON"
            summary = f"singleton-controlled via announcement (from spend behaviour: {tkey})"
            reasons.append(f"runtime spends assert announcement with curried singleton ({tkey})")
        elif hint == "open":
            if "RESERVE_FEE" in tkey and "CREATE_COIN" not in tkey:
                custody = "ANYONE"
                summary = "anyone-can-spend fee sponsor coin (ASSERT_MY_AMOUNT + RESERVE_FEE)"
                reasons.append(f"runtime spends are open and only reserve fee ({tkey})")
            elif any(a.startswith("hash 32") for a in arg_types):
                custody = "CONTRACT"
                summary = f"hash-preimage or parameter-locked puzzle (open spend once solution satisfies check: {tkey})"
                reasons.append(f"curries 32-byte hash and outputs {tkey} on valid solution")
            elif not arg_types:
                custody = "ANYONE"
                summary = f"open / anyone-can-spend puzzle ({tkey})"
                reasons.append(f"runtime spends are open ({tkey})")
        elif hint == "nothing":
            custody = "ANYONE"
            summary = "no-condition / cost-burner / stress-test puzzle (outputs ())"
            reasons.append("spends output no conditions")

    return {
        "custody": custody,
        "summary": summary,
        "reasons": reasons,
    }


# --- 5. Deduplicated CodeIndex lookup (best build per catalog lineage) ---------------------------

def top_distinct_lineage_matches(matches: list, subtrees: int, top: int = 3) -> list[str]:
    """Order code matches by kind and share, keeping only the highest-scoring build per catalog
    lineage so 3 builds of the same file do not fill all 3 slots."""
    seen_lineages = set()
    out = []
    for other, share, jaccard in PUZ.code_matches_ordered(matches, subtrees, by='share'):
        lineage = CONF.KNOWN_PUZZLES.get(other, {}).get("name", other)
        if lineage in seen_lineages:
            continue
        seen_lineages.add(lineage)
        txt = PUZ.code_match_text(other, share, jaccard, subtrees, by='share')
        if txt:
            out.append(txt)
        if len(out) >= top:
            break
    return out


# --- 6. Walk to the unknown target inside an example reveal -------------------------------------

def find_mod_instance_in_reveal(reveal: PyProgram, target_mod_hash: str) -> PyProgram | None:
    """Find the curried puzzle instance inside reveal whose whole_mod or body matches target_mod_hash."""
    stack = [reveal]
    while stack:
        p = stack.pop()
        if p.pair is None:
            continue
        if PUZ.program_hash(p).hex() == target_mod_hash:
            return p
        mod, args = p.uncurry()
        if mod is not p:  # uncurry gives the program itself when it is not curried
            mh = PUZ.program_hash(mod).hex()
            if mh == target_mod_hash:
                return p
            body, _ = mod.uncurry()
            if body is not mod and PUZ.program_hash(body).hex() == target_mod_hash:
                return p
            stack.append(mod)
            for a in args.as_iter():
                if a.pair is not None:
                    stack.append(a)
    return None


def infer_custody(puzzle: PyProgram, parent_layers: list[str] = (), behaviour: dict | None = None,
                  code_matches: list[str] | None = None) -> dict:
    """The inferred custody of a puzzle that is not in the catalog: dict of custody (KEY, KEYS,
    SINGLETON, OFFER, ANYONE, CONTRACT or UNKNOWN), summary, reasons, wraps (True when the rule
    that decided is the one of a wrapper around a curried inner puzzle: the walk should go on
    into it). parent_layers: the names of the catalog layers around it; behaviour: its entry of
    chain_scan/behaviour.json (the runtime hint, used when no rule decides); code_matches: its
    best code matches (PUZ.code_match_text), for the slot machine finalizers"""
    whole_mod, table, user_args = uncurry_puzzle_instance(puzzle)
    features = extract_static_features(whole_mod, table, user_args)
    out = recognize_inner_puzzle(puzzle, list(parent_layers), features, behaviour, code_matches)
    out["wraps"] = out["summary"].startswith("wrapper / announced-conditions puzzle")
    return out
