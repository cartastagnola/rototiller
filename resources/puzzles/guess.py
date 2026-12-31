"""Guesses about the unknown puzzle mods: packs for analysts (agents or a person), the guess
files they write checked, and the inferred custody scored against them (EXPLORING:
classification, internal/classification.md).

  pack    a pack of the unknown mods for analysts, in guesses/packs/<name>/: INSTRUCTIONS.md
          (all an analyst needs: the steps, the rules, the custodies and the fields; the prompt is
          "Read <folder>/INSTRUCTIONS.md and follow it."), schema.json, answers.json (the guess
          file to fill in: its mods, every field null) and per MODS_PER_SHEET mods a sheet_N.md
          (one block per mod: layers, code matches, curried values, what the spends output, an
          example spend read from the node DB with the puzzles in its solution, the code). Every unknown mod, or --count of them at random; --new: only those no analyst
          guessed yet. The analyst copies answers.json to guesses/<analyst id>_<pack>.json and
          fills it: its `pack` field tells roto which pack it answered (SCAN.guess_files), no
          import. The analyst is a run, named by the agent (analyst, model, params): two runs of
          one model with other parameters are two analysts. `checked` is never taken from an
          analyst: only a person sets it
  check   check a guess file against the schema and its pack: the analyst runs it before it says
          it is done
  pack --tails
          the same for the TAIL mods that are not in the catalog (the TAIL scan, db/DBiller_tails.db):
          one block per TAIL mod (its CATs, mints and melts, curried values, the code), its
          guesses name the mod and its issuance (schema.json of the pack), a guess per TAIL mod key
  score   the inferred custody of the day (src/RECOGNIZEtiller.py) against each analyst, and
          against the mods where the analysts agree; the catalog puzzles with a hand set
          custody; the custodies the runtime behaviour contradicts

Reads db/DBiller_puzzles.db (or --db, e.g. a .backup copy) and chain_scan/behaviour.json
read-only. Run from the repo root:
  .venv/bin/python resources/puzzles/guess.py pack --name round_1 --new [--tails]
  .venv/bin/python resources/puzzles/guess.py check resources/puzzles/guesses/opus-high_round_1.json
  .venv/bin/python resources/puzzles/guess.py score [--review round_1] [--quiet]
"""
from __future__ import annotations
import argparse
import collections
import datetime
import json
import pathlib
import random
import re
import sqlite3
import sys

PUZZLES_DIR = pathlib.Path(__file__).resolve().parent
REPO_ROOT = PUZZLES_DIR.parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.setrecursionlimit(20000)  # disassemble is recursive: a long list is a deep tree

from chia.types.blockchain_format.program import Program as PyProgram
from clvm_tools.binutils import disassemble

import src.CONFtiller as CONF
import src.PUZZLEtiller as PUZ
import src.RECOGNIZEtiller as RECOGNIZE
import src.SCANtiller as SCAN

GUESSES_DIR = PUZZLES_DIR / "guesses"
PACKS_DIR = GUESSES_DIR / "packs"  # CONF.GUESS_PACKS_DIR
PUZZLE_OVERRIDES_PATH = PUZZLES_DIR / "catalog" / "overrides" / "puzzle_overrides.json"
BEHAVIOUR_PATH = REPO_ROOT / CONF.BEHAVIOUR_HINTS_PATH
CUSTODIES = ("KEY", "KEYS", "SINGLETON", "OFFER", "ANYONE", "CONTRACT", "UNKNOWN")
FIELDS = ("custody", "branches", "effective", "secret", "sure", "note")
CODE_CHARS = 2500  # longer code is cut in a sheet
SOLUTION_CHARS = 1500  # a longer solution of an example spend is cut in a sheet
CONDITIONS_SHOWN = 20  # the conditions of an example spend shown in a sheet
# what each runtime custody hint fits, of the custodies it can tell (score)
FITS = {"signed": {"KEY", "KEYS"}, "by message": {"SINGLETON", "KEYS", "CONTRACT"},
        "by announcement": {"SINGLETON", "CONTRACT", "OFFER"}, "open": {"OFFER", "ANYONE", "CONTRACT"}}
TOLD = {"KEY", "KEYS", "SINGLETON", "OFFER", "ANYONE"}

SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "answers to a guess pack (resources/puzzles/guess.py)",
    "type": "object",
    "required": ["reader", "mods"],
    "properties": {
     "reader": {
        "type": "object",
        "required": ["id", "model", "params"],
        "additionalProperties": False,
        "properties": {
            "id": {"type": "string", "pattern": "^[a-z0-9][a-z0-9._-]{0,63}$",
                   "description": "the run, chosen by the agent: one id for one model with one set of parameters"},
            "model": {"type": "string", "minLength": 1, "description": "the model id"},
            "params": {"type": ["string", "null"], "description": "what makes this run differ: effort, tools, prompt..."},
        }},
     "mods": {"type": "array", "items": {
        "type": "object",
        "required": ["mod_hash", *FIELDS, "checked"],
        "additionalProperties": False,
        "properties": {
            "mod_hash": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            "custody": {"enum": list(CUSTODIES)},
            "branches": {"type": ["array", "null"], "items": {"type": "string"}},
            "effective": {"type": ["string", "null"]},
            "secret": {"type": "boolean"},
            "sure": {"type": "boolean"},
            "note": {"type": "string", "minLength": 1},
            "checked": {"type": "null", "description": "only a person sets it, never an analyst"},
        }}}},
}

TAIL_KEY_PATTERN = "^([0-9a-f]{64}|shape_[0-9a-f]+|quoted_conditions)$"  # a TAIL mod hash, the shape of a TAIL not curried, or PUZ.QUOTED_CONDITIONS_FINGERPRINT
TAIL_FIELDS = ("issuance", "name", "project", "sure", "note")
TAIL_EXAMPLE_CATS = 5  # the CATs of a TAIL shown in its block, the most run first

TAIL_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "answers to a TAIL guess pack (resources/puzzles/guess.py pack --tails)",
    "type": "object",
    "required": ["reader", "tails"],
    "properties": {
     "reader": SCHEMA["properties"]["reader"],
     "tails": {"type": "array", "items": {
        "type": "object",
        "required": ["tail_mod", *TAIL_FIELDS, "checked"],
        "additionalProperties": False,
        "properties": {
            "tail_mod": {"type": "string", "pattern": TAIL_KEY_PATTERN},
            "issuance": {"enum": list(CONF.TAXONOMY["issuances"])},
            "name": {"type": "string", "pattern": "^[a-z0-9][a-z0-9_]{0,47}$",
                     "description": "a short name for the TAIL kind, snake_case, e.g. multi_issuance_with_did"},
            "project": {"type": ["string", "null"], "description": "the app or team that wrote it, when the code or the CATs tell, else null"},
            "sure": {"type": "boolean"},
            "note": {"type": "string", "minLength": 1},
            "checked": {"type": "null", "description": "only a person sets it, never an analyst"},
        }}}},
}


def guess_file_schema(kind: str) -> dict:
    """The schema of the guess file an analyst writes for a pack (schema.json of the pack): the
    run (analyst, model, params), the pack and its kind, the day, a guess per mod hash (TAIL mod
    key)"""
    base = TAIL_SCHEMA if kind == "tails" else SCHEMA
    items = base["properties"]["tails" if kind == "tails" else "mods"]["items"]
    key_field = "tail_mod" if kind == "tails" else "mod_hash"
    entry = {**items, "required": [k for k in items["required"] if k != key_field],
             "properties": {k: v for k, v in items["properties"].items() if k != key_field}}
    reader = SCHEMA["properties"]["reader"]["properties"]
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": f"the guess file of an analyst for a {'TAIL ' if kind == 'tails' else ''}guess pack "
                 "(resources/puzzles/guess.py), resources/puzzles/guesses/<analyst>_<pack>.json",
        "type": "object",
        "required": list(GUESS_FILE_FIELDS),
        "additionalProperties": False,
        "properties": {
            "pack": {"type": "string", "description": "the pack answered: the name of its folder"},
            "analyst": {**reader["id"], "description": "your analyst id: the run, one id for one model with one set of parameters"},
            "model": reader["model"],
            "params": reader["params"],
            "kind": {"const": kind},
            "date": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$", "description": "the day you answered"},
            "guesses": {"type": "object", "propertyNames": items["properties"][key_field],
                        "additionalProperties": entry},
        }}


GUESS_FILE_FIELDS = ("pack", "analyst", "model", "params", "kind", "date", "guesses")
ANSWERS_TEMPLATE = "answers.json"  # in a pack's folder: the guess file to copy and fill in

MODS_PER_SHEET = 10  # unknown puzzle mods in a sheet: a block can hold two pieces of code of CODE_CHARS
TAILS_PER_SHEET = 20  # unknown TAIL mods in a sheet: shorter blocks
INSTRUCTIONS = "INSTRUCTIONS.md"  # in a pack's folder: all an analyst needs to know

# the instructions of a pack (INSTRUCTIONS.md in its folder): the steps, then the rules and the
# fields of its kind. Paths are from the repo root
INSTRUCTIONS_STEPS = """# Pack `{name}`: {count} unknown {what}

You are an **analyst**: {goal}.

This file has everything you need. The {what} are in {sheets_text}, in this folder.
Paths are from the repo root, `{root}`.

## What to do

1. Choose your **analyst id**: your run, lower case, e.g. `opus-5-5-high-2026-12-16`. One id for
   one model with one set of parameters: another model, or other parameters, is another id.
2. **Make your guess file**: copy `answers.json` of this folder to
   `resources/puzzles/guesses/<your analyst id>_{name}.json` (that folder, that name: roto finds
   your answers by it). Set its fields about you first: `analyst` (your analyst id), `model`
   (your model id), `params` (what makes your run differ: effort, tools, prompt..., or null),
   `date` (today, YYYY-MM-DD). Leave `pack` (`{name}`: it tells roto which pack you answered)
   and `kind` as they are. Its schema is `schema.json` in this folder.
   **Without the roto folder** (this pack copied elsewhere: `{root}/resources/puzzles/guesses/`
   does not exist where you run): save your guess file, with that same name, in the folder one
   level above this one (the parent of the pack's folder), never in this folder. Another model
   may be run on this folder after you: it must find no trace of your work.
3. **Read each sheet** `sheet_N.md` and fill the entries of its {item}s in `guesses`, every field
   set. Save as you go: roto shows how many {item}s of the pack you answered.
4. **Check it**: run `.venv/bin/python resources/puzzles/guess.py check <your guess file>` from
   the repo root. It lists what does not follow the schema and the {item}s not answered yet:
   fix them and run it again until it says the file is valid. Then say you are done. Without
   the roto folder you can not run it: check your file against `schema.json` yourself (every
   field set, no entry left null), then say you are done and where your file is.

## Rules

- **Read alone.** Do not open the other files of `resources/puzzles/guesses/` (what other
  analysts said), nor the folders of other packs in `resources/puzzles/guesses/packs/`: only
  this folder and your own guess file. Nor the other files one level above this folder: the
  guess files of the analysts that worked on a copy of this pack before you.{read_alone}
  Your answers are used to measure the analysts{measure}, so they must be your own.
- **Use the developers' sources.** `resources/puzzles/catalog/puzzles/*.json` has every known
  puzzle, keyed by puzzle hash; each entry's `clvm` is the source as its developers wrote it,
  with their comments.{sources}
- **Every {item} is your own reading of it.** Do not fill entries with a text that says
  nothing (e.g. "analysis in progress"): an {item} you could not read is UNKNOWN with `sure:
  false` and a note on what is missing.
- **Not sure: say so** (`sure: false`) and explain in `note`. `checked`: leave it null, only a
  person sets it.

## Good to know
"""

PUZZLE_INSTRUCTIONS = """- A sheet's "code matches" name the closest catalog puzzles: find them by name in the catalog
  and read their `clvm`, to see what a similar puzzle was written to do. A match is a hint, not
  the answer.
- "What the spends output": a hint `open` only says that no guard shows in the output (no signature,
  message or announcement). The code can still check something, e.g. a password in the solution:
  read it. "Outputs like the known puzzles" compares the kinds of conditions only, not the code.
- "An example spend" is one real spend: follow its solution through the code. The solution is the
  one of the whole layered puzzle: the outer layers take their part first. A puzzle in the solution
  is code the spender brought: look for what checks it (e.g. its hash against a curried value).
  Another spend can take another branch.
- **ANYONE or CONTRACT: who chooses where the value goes?** The spender (a recipient or an amount
  from the solution, or no CREATE_COIN, so the value goes to the spend bundle): ANYONE. The code
  (fixed or curried recipients, the coin recreating itself): CONTRACT. Example: CREATE_COIN to
  any puzzle hash of the solution is ANYONE. "Anyone can trigger it" alone does not make it
  CONTRACT.
- A message or an announcement from a plain puzzle hash (not a singleton) is CONTRACT, not
  SINGLETON. A signature on a constant message (no coin id, no amount) can be resent by anyone:
  it does not gate.
- A password (a hash preimage) that gates a spend: the custody as the code intends, and `secret`
  true. A flaw that changes who can spend (e.g. the amount is never asserted): the custody as
  intended, the custody in practice in `effective`.
- UNKNOWN only when the code shown does not tell.

## custody: who can spend the coin (as the code intends)

| custody | when |
|---|---|
| KEY | one signature is needed on every way to spend it (AGG_SIG_* by a pubkey curried, in the table, or given in the solution and checked) |
| KEYS | several keys: multisig, m of n, a channel or escrow where each party signs |
| SINGLETON | a singleton must take part: the coin checks a message or an announcement from a singleton it knows (its launcher id, or its singleton struct) |
| OFFER | it is paid out when an offer settles (settlement_payments, or a puzzle that pays through it) |
| ANYONE | anyone can spend it and choose where the value goes |
| CONTRACT | anyone (or any coin) can trigger it, but the code fixes the outcome: fixed recipients, a state machine, a lock on another puzzle's message or announcement |
| UNKNOWN | you can not tell from what is shown |

## The fields of an entry

- the key of an entry (its mod hash): already set, do not change it.
- `custody`: one of the values above, as the code intends.
- `branches`: when there is more than one way to spend it, one text per branch with its custody,
  e.g. `["KEY: pubkey 0x95a8... signs", "CONTRACT after ASSERT_SECONDS_ABS: fixed split"]`; else null.
- `effective`: the custody in practice when a flaw changes it, else null.
- `secret`: true when a hash preimage (a password) gates a spend, else false.
- `sure`: true or false.
- `note`: what it does, in one or two sentences.
- `checked`: null.

The code of a long mod is cut at {code_chars} characters.
"""

TAIL_INSTRUCTIONS = """- A TAIL (token and asset issuance limitations) is the program a CAT runs when it is minted or
  melted: it decides who can change the supply. It runs with (Truths parent_is_cat lineage_proof
  delta inner_conditions tail_solution): `delta` is the amount minted (positive) or melted
  (negative).
- The counts of a sheet help. An eve spend is a spend with no CAT parent (its lineage proof is
  `()`): the first mint, and every later mint made from outside the CAT. A TAIL whose CATs each
  ran it once, with no melt, is likely SINGLE; CATs minted again (several eve spends, or mints
  from a CAT coin) need a key, a singleton or a contract that allows it.
- The CAT names are what the token lists say (Dexie, Spacescan), not checked: a hint, not the
  answer.

## issuance: who can mint and melt the CATs of the TAIL

| issuance | when |
|---|---|
{issuances}

## The fields of an entry

- the key of an entry (its TAIL mod): already set, do not change it.
- `issuance`: one of the values above, as the code intends.
- `name`: a short name for the TAIL kind, snake_case (`genesis_by_coin_id`, `everything_with_did`).
- `project`: the app or team that wrote it when the code or the CATs tell it, else null.
- `sure`: true or false.
- `note`: what it checks, in one or two sentences.
- `checked`: null.

The code of a long TAIL is cut at {code_chars} characters.
"""

# the top of a sheet: the rest is in the pack's INSTRUCTIONS.md
SHEET_TOP = """# Pack `{name}`, sheet {part} of {parts}: unknown {what} {first}-{last} of {count}

How to answer: `{instructions}` in this folder. Your answers: the entries of these {what} in
your guess file, `resources/puzzles/guesses/<your analyst id>_{name}.json`.
"""


# --- the unknown mods, as the analysts see them ---------------------------------------------------

def table_constants(table) -> list[str]:
    """The condition opcodes among the atoms of a compiled table, with their names"""
    out, stack = [], [table]
    while stack:
        n = stack.pop()
        if n.pair is not None:
            stack += [n.pair[1], n.pair[0]]
        elif 0 < len(n.atom) <= 2:
            v = int.from_bytes(n.atom, "big", signed=True)
            if v in RECOGNIZE.OP_NAMES and f"{v}={RECOGNIZE.OP_NAMES[v]}" not in out:
                out.append(f"{v}={RECOGNIZE.OP_NAMES[v]}")
    return out


def behaviour_lines(entry: dict | None) -> list[str]:
    if not entry:
        return ["(no spend run in behaviour.json)"]
    lines = [f"{entry.get('runs')} spends run, hint `{entry.get('custody_hint')}` "
             f"{entry.get('custody_classes')}"]
    for m in entry.get("template", {}).get("modes", []):
        core = " + ".join(k for k, *_ in m.get("core", [])) or "-"
        opt = ", ".join(f"{k} {s:.0%}" for k, s, *_ in m.get("optional", [])[:5])
        lines.append(f"- mode `{m['mode']}` {m['share']:.0%}: always {core}" + (f"; sometimes {opt}" if opt else ""))
    for shape, n in entry.get("shapes", [])[:3]:
        lines.append(f"- seen {n}x: {shape}")
    like = [f"{label} {share:.0%} ({custody})" for label, share, custody in entry.get("behaves_like") or []]
    if like:
        lines.append(f"- outputs like the known puzzles: {', '.join(like)}")
    return lines


def solution_puzzles(solution) -> tuple[list, list]:
    """The puzzles in a solution, at any depth: (names of the catalog puzzles, the mod hashes of the
    curried programs that are not in the catalog). Every catalog puzzle of SCAN.SOLUTION_PUZZLE_MIN
    bytes or more counts, also the helpers the spend paths ignore: a key or a member tells who signs"""
    known = sorted(CONF.KNOWN_PUZZLES[h]["name"] for h in {x.hex() for x in SCAN.program_node_hashes(bytes(solution))}
                   if h in CONF.KNOWN_PUZZLES and len(CONF.catalog_bytecode(h) or b"") >= SCAN.SOLUTION_PUZZLE_MIN)
    unknown, stack = set(), [solution]
    while stack:
        node = stack.pop()
        if node.pair is None:
            continue
        if node.pair[0].atom == b"\x02":  # (a ...): only a curried puzzle or a compiled mod starts so
            mod, table, args = RECOGNIZE.uncurry_puzzle_instance(node)
            if args or table is not None:
                h = mod.get_tree_hash().hex()
                if h not in CONF.KNOWN_PUZZLES and len(bytes(mod)) >= SCAN.SOLUTION_PUZZLE_MIN:
                    unknown.add(h)
                stack += args  # not the code of the mod: its functions look like curried puzzles
                continue
        stack += [PyProgram.to(node.pair[0]), PyProgram.to(node.pair[1])]
    return known, sorted(unknown)


def cut(text: str, chars: int) -> str:
    return text if len(text) <= chars else f"{text[:chars]} ... (cut, {len(text):,} characters)"


def condition_value(value) -> str:
    """A value of a condition: a short atom as a number, a longer one as hex, a list as clvm"""
    if value.pair is not None:
        return disassemble(value)
    return "()" if not value.atom else str(value.as_int()) if len(value.atom) <= 8 else f"0x{value.atom.hex()}"


def spend_lines(spend) -> list[str]:
    """The markdown lines of an example spend: the coin, the puzzles in its solution, the solution of
    the whole layered puzzle, the conditions with their values"""
    if spend is None:
        return ["(the example spend could not be read from the node DB)"]
    puzzle, solution = PyProgram.from_bytes(bytes(spend.puzzle_reveal)), PyProgram.from_bytes(bytes(spend.solution))
    known, unknown = solution_puzzles(solution)
    lines = [f"- coin `{bytes(spend.coin.name()).hex()}`: {spend.coin.amount:,} mojos, puzzle hash "
             f"`{bytes(spend.coin.puzzle_hash).hex()}`, parent `{bytes(spend.coin.parent_coin_info).hex()}`",
             f"- catalog puzzles in the solution: {', '.join(known) or '-'}",
             f"- curried puzzles in the solution, not in the catalog: {', '.join(f'`?{h[:8]}`' for h in unknown) or '-'}",
             "", "Solution:", "", "```clvm", cut(disassemble(solution), SOLUTION_CHARS), "```", "", "Conditions:", ""]
    try:
        conditions = list(puzzle.run(solution).as_iter())
    except Exception as e:
        return lines + [f"(the spend does not run: {e})"]
    for c in conditions[:CONDITIONS_SHOWN]:
        op, args = c.pair if c.pair is not None else (c, None)
        op = PyProgram.to(op)
        name = RECOGNIZE.OP_NAMES.get(op.as_int(), disassemble(op)) if op.atom is not None else disassemble(op)
        # value by value: disassembled as one list, the first one would be read as an operator
        values = " ".join(condition_value(a) for a in PyProgram.to(args).as_iter()) if args is not None else ""
        lines.append(f"- {name} `{cut(values, 300) or '()'}`")
    if len(conditions) > CONDITIONS_SHOWN:
        lines.append(f"- ... {len(conditions) - CONDITIONS_SHOWN} more")
    return lines if conditions else lines + ["(none)"]


def read_example_spends(rows: list):
    """Set `spend` of each row: its example spend, from the node DB (None when it can not be read)"""
    node, refs = None, {}
    for r in rows:
        r["spend"] = None
        try:
            node = node or SCAN.node_connection()
            coin_id, height = r["example"]
            r["spend"] = SCAN.spends_at_height(node, height, refs).get(bytes.fromhex(coin_id.removeprefix("0x")))
        except Exception as e:
            print(f"example spend of ?{r['h'][:8]} not read: {e}", file=sys.stderr)
    if node is not None:
        node.close()


def build_rows(db) -> list[dict]:
    """A row per whole unknown mod of the puzzles DB, the most spent first (a compiled mod's body,
    cut by the walk, is folded into its mod): h, m (SCAN.unknown_mods), tfp, entry (behaviour),
    whole_mod, table, user_args, matches, rec (infer_custody of the day, with the behaviour),
    hint"""
    beh = json.loads(BEHAVIOUR_PATH.read_text())["fingerprints"] if BEHAVIOUR_PATH.exists() else {}
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    mods_info = SCAN.unknown_mods(db)["mods"]
    codes = {h: PyProgram.from_bytes(bytes(c)) for h, c in conn.execute("SELECT mod_hash, code FROM unknown_mods")}
    bodies = {codes[m["mod_hash"]].uncurry()[0].get_tree_hash().hex()
              for m in mods_info if m["curried"] == "one tree" and RECOGNIZE.is_compiled(codes[m["mod_hash"]])}
    rows = []
    for m in mods_info:
        h = m["mod_hash"]
        if m["curried"] == "values" or h in bodies:
            continue
        tfp, lfp, rev, *example = conn.execute(
            "SELECT tree_fingerprint, layered_puzzle_fingerprint, example_puzzle_reveal, example_coin_id, "
            "example_height FROM trees "
            "WHERE tree_fingerprint LIKE ? ORDER BY seen_count DESC LIMIT 1", (f"%{h}%",)).fetchone()
        inst = RECOGNIZE.find_mod_instance_in_reveal(PyProgram.from_bytes(bytes(rev)), h) or codes[h]
        whole_mod, table, user_args = RECOGNIZE.uncurry_puzzle_instance(inst)
        layers = [CONF.KNOWN_PUZZLES[x]["name"] for x in PUZ.layer_hashes(lfp) if x in CONF.KNOWN_PUZZLES]
        entry = beh.get(lfp)
        matches = RECOGNIZE.top_distinct_lineage_matches(m["matches"], m["subtrees"], top=2)
        rows.append(dict(h=h, m=m, tfp=tfp, example=example, entry=entry, whole_mod=whole_mod, table=table, user_args=user_args,
                         matches=matches, rec=RECOGNIZE.infer_custody(inst, layers, entry, matches),
                         hint=entry.get("custody_hint") if entry else None))
    conn.close()
    return rows


def mod_block(i: int, r: dict) -> list[str]:
    """The markdown block of one mod in a sheet"""
    h, m = r["h"], r["m"]
    md = [f"## {i}. `?{h[:8]}`", "",
          f"- mod `{h}`, {m['spends']:,} spends in {m['trees']} trees, {m['size']} bytes",
          f"- layers: `{PUZ.tree_text(PUZ.parse_tree_fingerprint(r['tfp']))}`",
          f"- code matches: {', '.join(r['matches']) or '-'}", "",
          "**Curried values** (one example spend):", ""]
    for n, a in enumerate(r["user_args"], 1):
        kind, meaning = PUZ.describe_curried_arg(a)
        md.append(f"{n}. {kind}{': ' + meaning if meaning else ''} `{disassemble(a)[:90]}`")
    if not r["user_args"]:
        md.append("(none)")
    md += ["", "**What the spends output** (`behaviour.json`, the whole layered puzzle):", ""]
    md += behaviour_lines(r["entry"]) + [""]
    md += ["**An example spend** (the whole layered puzzle, read from the chain):", ""] + spend_lines(r.get("spend")) + [""]
    if r["table"] is not None:
        body = r["whole_mod"].uncurry()[0]
        md += [f"**Table constants**: {', '.join(table_constants(r['table'])) or '-'}", "",
               "**Body** (paths 4, 6, 10... read the table):", "", "```clvm", disassemble(body)[:CODE_CHARS],
               "```", "", "**Table**:", "", "```clvm", disassemble(r["table"])[:CODE_CHARS], "```", ""]
    else:
        md += ["**Code**:", "", "```clvm", disassemble(r["whole_mod"])[:CODE_CHARS], "```", ""]
    return md


def read_guesses() -> dict:
    """analyst -> model, guesses (mod hash -> guess), from every guess file (SCAN.guess_files)"""
    models = {f["analyst"]: f["model"] for f in SCAN.guess_files()}
    return {a: {"model": models.get(a), "guesses": g} for a, g in SCAN.read_guesses("mods").items()}


def read_tail_guesses() -> dict:
    """analyst -> its TAIL guesses (TAIL mod key -> guess)"""
    return SCAN.read_guesses("tails")


def build_tail_rows(tails_db) -> list[dict]:
    """A row per TAIL mod of the TAIL scan that is not in the catalog nor in tail_overrides.json,
    the most CATs first: key (SCAN.tail_mod), again (curried again), cats, cat1, cat2, revocable,
    runs, eve (the runs of an eve spend: no CAT parent), eve_again (the CATs with more than one eve
    spend: minted again from outside the CAT), mints, melts, first, last, examples [(asset id, runs)],
    program (the TAIL reveal of the most run CAT)"""
    conn = sqlite3.connect(f"file:{tails_db}?mode=ro", uri=True)
    rows = conn.execute("""
        SELECT t.tail_fingerprint, r.asset_id, r.cat_version, MAX(r.hidden_puzzle_hash IS NOT NULL), COUNT(*),
               SUM(r.eve), SUM(r.extra_delta > 0 AND NOT r.eve), SUM(r.extra_delta < 0), MIN(r.height), MAX(r.height)
        FROM tail_runs r JOIN tails t USING (cat_version, asset_id)
        GROUP BY t.tail_fingerprint, r.asset_id, r.cat_version""").fetchall()
    by_key = {}
    for fp, asset_id, version, revocable, runs, eve, mints, melts, first, last in rows:
        key, again = SCAN.tail_mod(fp)
        if key in CONF.KNOWN_PUZZLES or SCAN.tail_override(key):
            continue
        k = by_key.setdefault(key, dict(key=key, again=again, cats=set(), cat1=0, cat2=0, revocable=0, runs=0, eve=0,
                                        eve_again=0, mints=0, melts=0, first=first, last=last, examples={}))
        k["eve_again"] += (eve or 0) > 1
        k["cats"].add(asset_id)
        k[f"cat{version}"] += 1
        k["revocable"] += revocable
        for field, n in (("runs", runs), ("eve", eve), ("mints", mints), ("melts", melts)):
            k[field] += n or 0
        k["first"], k["last"] = min(k["first"], first), max(k["last"], last)
        k["examples"][(asset_id, version)] = k["examples"].get((asset_id, version), 0) + runs
    out = []
    for k in by_key.values():
        examples = sorted(k["examples"].items(), key=lambda x: -x[1])
        (asset_id, version), _ = examples[0]
        reveal = conn.execute("SELECT tail_reveal FROM tails WHERE asset_id = ? AND cat_version = ?",
                              (asset_id, version)).fetchone()[0]
        k.update(cats=len(k["cats"]), program=PyProgram.from_bytes(bytes(reveal)),
                 examples=[(a, n) for (a, _), n in examples[:TAIL_EXAMPLE_CATS]])
        out.append(k)
    conn.close()
    return sorted(out, key=lambda k: (-k["cats"], k["key"]))


def tail_block(i: int, r: dict, names: dict) -> list[str]:
    """The markdown block of one TAIL mod in a sheet"""
    key = r["key"]
    program = r["program"]
    for _ in range(r["again"]):  # a mod curried again (PUZ.CURRIED_AGAIN): its first layer
        program = program.uncurry()[0]
    mod, args = program.uncurry()
    curried = mod.get_tree_hash() != program.get_tree_hash()
    md = [f"## {i}. `?{key.removeprefix(SCAN.SHAPE_FINGERPRINT_PREFIX)[:8]}`", "",
          f"- TAIL mod `{key}`" + (" (code not curried, grouped by shape)" if key.startswith(SCAN.SHAPE_FINGERPRINT_PREFIX) else "")
          + (f", curried {r['again'] + 1} times" if r["again"] else ""),
          f"- {r['cats']:,} CATs ({r['cat2']:,} CAT2, {r['cat1']:,} CAT1, {r['revocable']:,} revocable), "
          f"{r['runs']:,} TAIL runs: {r['eve']:,} eve spends (no CAT parent: a mint from outside the CAT), "
          f"{r['mints']:,} mints from a CAT coin, {r['melts']:,} melts",
          f"- {r['eve_again']:,} of its CATs were minted from outside more than once (more than one eve spend)",
          f"- heights {r['first']:,} to {r['last']:,}",
          "- CATs, the most run first: " + ", ".join(
              f"`{a[:8]}` {names.get(a) or '(no name)'} ({n} runs)" for a, n in r["examples"]), "",
          "**Curried values** (the most run CAT):", ""]
    user_args = list(args.as_iter()) if curried else []
    for n, a in enumerate(user_args, 1):
        kind, meaning = PUZ.describe_curried_arg(a)
        md.append(f"{n}. {kind}{': ' + meaning if meaning else ''} `{disassemble(a)[:90]}`")
    if not user_args:
        md.append("(none)")
    md += ["", "**Code**:", "", "```clvm", disassemble(mod if curried else program)[:CODE_CHARS], "```", ""]
    return md


def write_pack(args, kind: str, rows: list, key, block, empty_answer, instructions: str,
               what: str, skipped: int):
    """A pack in guesses/packs/<name>/: INSTRUCTIONS.md (all an analyst needs), schema.json (of the
    guess file), answers.json (the guess file to copy and fill in: every row, its fields null), a
    sheet_N.md for every per_sheet rows, pack.json (the keys of each sheet). rows: every row that
    can go in it, in their order; --count picks that many at random"""
    out_dir = PACKS_DIR / args.name
    if out_dir.exists():
        sys.exit(f"{out_dir} exists: choose another --name")
    picked = rows
    if args.count is not None and args.count < len(rows):
        chosen = {key(r) for r in random.Random(args.seed).sample(rows, args.count)}
        picked = [r for r in rows if key(r) in chosen]
    if not picked:
        sys.exit(f"no {what} to put in a pack ({skipped} skipped)")
    per_sheet = args.per_sheet or (TAILS_PER_SHEET if kind == "tails" else MODS_PER_SHEET)
    chunks = [picked[i:i + per_sheet] for i in range(0, len(picked), per_sheet)]
    out_dir.mkdir(parents=True)
    (out_dir / "schema.json").write_text(json.dumps(guess_file_schema(kind), indent=1) + "\n")
    sheets_text = ("one sheet, `sheet_1.md`" if len(chunks) == 1 else
                   f"{len(chunks)} sheets, `sheet_1.md` to `sheet_{len(chunks)}.md`, up to {per_sheet} each")
    (out_dir / INSTRUCTIONS).write_text(instructions.replace("{sheets_text}", sheets_text) + "\n")
    manifest = {"name": args.name, "kind": kind, "made": datetime.date.today().isoformat(), "seed": args.seed,
                "since_height": args.since_height, "per_sheet": per_sheet, "instructions": INSTRUCTIONS, "sheets": {}}
    key_field = "tail_mod" if kind == "tails" else "mod_hash"
    guesses = {}
    for part, chunk in enumerate(chunks, 1):
        first = (part - 1) * per_sheet + 1
        md = [SHEET_TOP.format(name=args.name, part=part, parts=len(chunks), what=what, first=first,
                               last=first + len(chunk) - 1, count=len(picked), instructions=INSTRUCTIONS)]
        for i, r in enumerate(chunk, first):
            md += block(i, r)
        (out_dir / f"sheet_{part}.md").write_text("\n".join(md) + "\n")
        for r in chunk:
            guesses[key(r)] = {k: v for k, v in empty_answer(r).items() if k != key_field}
        manifest["sheets"][str(part)] = [key(r) for r in chunk]
    (out_dir / ANSWERS_TEMPLATE).write_text(json.dumps(
        {"pack": args.name, "analyst": None, "model": None, "params": None, "kind": kind, "date": None,
         "guesses": guesses}, indent=1) + "\n")
    (out_dir / "pack.json").write_text(json.dumps(manifest, indent=1) + "\n")
    print(f"{len(picked)} {what} ({skipped} skipped) in {sheets_text.split(',')[0]}: {out_dir}")
    print(f"the prompt: Read {out_dir / INSTRUCTIONS} and follow it.")


def cmd_pack_tails(args):
    rows = build_tail_rows(args.tails_db)
    skip = set()
    for reader, guesses in read_tail_guesses().items():
        if args.new or reader in args.skip_guessed_by:
            skip |= set(guesses)
    pool = [r for r in rows if r["key"] not in skip
            and (args.since_height is None or r["last"] >= args.since_height)]
    try:
        import src.CATNAMEStiller as CATNAME
        names = CATNAME.display_names()
    except Exception:
        names = {}
    issuances = "\n".join(f"| {k} | {v.get('description', v.get('label', ''))} |"
                          for k, v in CONF.TAXONOMY["issuances"].items())
    count = min(args.count, len(pool)) if args.count is not None else len(pool)
    text = INSTRUCTIONS_STEPS.format(
        name=args.name, count=count, what="TAIL mods", root=REPO_ROOT, item="TAIL mod",
        goal="you guess who can mint and melt the CATs of TAIL mods\nthat are not in the catalog, and name them",
        sheets_text="{sheets_text}",
        read_alone="\n  Nor `resources/puzzles/catalog/overrides/tail_overrides.json`: the names already given.", measure="",
        sources="\n  The known TAILs have `tail` or `genesis` in their names (`genesis_by_coin_id`,\n"
                "  `everything_with_signature`, `delegated_tail`): an unknown TAIL is often one of them\n"
                "  with a change.")
    text += TAIL_INSTRUCTIONS.format(issuances=issuances, code_chars=CODE_CHARS)
    write_pack(args, "tails", pool, lambda r: r["key"], lambda i, r: tail_block(i, r, names),
               lambda r: dict(tail_mod=r["key"], issuance=None, name=None, project=None, sure=None, note=None,
                              checked=None),
               text, "TAIL mods", len(rows) - len(pool))


# --- pack ----------------------------------------------------------------------------------------

def cmd_pack(args):
    if args.tails:
        return cmd_pack_tails(args)
    rows = build_rows(args.db)
    skip = set()
    for reader, data in read_guesses().items():
        if args.new or reader in args.skip_guessed_by:
            skip |= set(data.get("guesses") or {})
    pool = [r for r in rows if r["h"] not in skip
            and (args.since_height is None or (r["m"]["last_height"] or 0) >= args.since_height)]
    read_example_spends(pool)
    count = min(args.count, len(pool)) if args.count is not None else len(pool)
    text = INSTRUCTIONS_STEPS.format(
        name=args.name, count=count, what="puzzle mods", root=REPO_ROOT, item="mod",
        goal="you guess who can spend the coins of puzzle mods seen on chain\nthat are not in the catalog (their custody)",
        sheets_text="{sheets_text}",
        read_alone="\n  Nor anything that prints the custody roto infers: `src/RECOGNIZEtiller.py`, `guess.py score`.",
        measure=" and roto's recognizer", sources="")
    text += PUZZLE_INSTRUCTIONS.format(code_chars=CODE_CHARS)
    write_pack(args, "mods", pool, lambda r: r["h"], mod_block,
               lambda r: dict(mod_hash=r["h"], custody=None, branches=None, effective=None, secret=None, sure=None,
                              note=None, checked=None),
               text, "puzzle mods", len(rows) - len(pool))


# --- check --------------------------------------------------------------------------------------

def check_reader(data) -> list[str]:
    """What is wrong in the run of a guess file (analyst, model, params), as a `reader` block"""
    errors = []
    reader = data.get("reader") if isinstance(data, dict) else None
    rprops = SCHEMA["properties"]["reader"]["properties"]
    if not isinstance(reader, dict):
        errors.append("no `reader` block (id, model, params)")
    else:
        if set(reader) != set(rprops):
            errors.append(f"`reader` must have exactly {sorted(rprops)}")
        if not (isinstance(reader.get("id"), str) and re.fullmatch(rprops["id"]["pattern"].strip("^$"), reader["id"])):
            errors.append("`reader.id` must be lower case letters, digits, '.', '_' or '-' (at most 64)")
        if not (isinstance(reader.get("model"), str) and reader["model"].strip()):
            errors.append("`reader.model` is empty")
        if reader.get("params") is not None and not isinstance(reader.get("params"), str):
            errors.append("`reader.params` is not a text or null")
    return errors


def check_tail_answers(data, expected: set | None) -> list[str]:
    """What is wrong in the TAIL guesses of a guess file, as a list (empty when they follow
    TAIL_SCHEMA and its pack; the run is checked by check_reader)"""
    errors = []
    tails = data.get("tails")
    if not isinstance(tails, list):
        return errors + ["no `tails` list"]
    props = TAIL_SCHEMA["properties"]["tails"]["items"]["properties"]
    seen = set()
    for n, t in enumerate(tails, 1):
        where = f"TAIL {n} ({str(t.get('tail_mod'))[:14] if isinstance(t, dict) else '?'})"
        if not isinstance(t, dict):
            errors.append(f"{where}: not an object")
            continue
        extra = set(t) - set(props)
        if extra:
            errors.append(f"{where}: unknown fields {sorted(extra)}")
        for k in props:
            if k not in t:
                errors.append(f"{where}: no `{k}`")
        key = t.get("tail_mod")
        if not (isinstance(key, str) and re.fullmatch(TAIL_KEY_PATTERN.strip("^$"), key)):
            errors.append(f"{where}: `tail_mod` is not a TAIL mod key (64 hex characters, shape_..., quoted_conditions)")
        elif key in seen:
            errors.append(f"{where}: answered twice")
        seen.add(key)
        if t.get("issuance") not in props["issuance"]["enum"]:
            errors.append(f"{where}: `issuance` {t.get('issuance')!r} not one of {', '.join(props['issuance']['enum'])}")
        if not (isinstance(t.get("name"), str) and re.fullmatch(props["name"]["pattern"].strip("^$"), t["name"])):
            errors.append(f"{where}: `name` is not snake_case (a-z, 0-9, _; at most 48)")
        if t.get("project") is not None and not (isinstance(t["project"], str) and t["project"].strip()):
            errors.append(f"{where}: `project` is not a text or null")
        if not isinstance(t.get("sure"), bool):
            errors.append(f"{where}: `sure` is not true or false")
        if not (isinstance(t.get("note"), str) and t["note"].strip()):
            errors.append(f"{where}: no `note`")
        if t.get("checked") is not None:
            errors.append(f"{where}: `checked` is set: only a person sets it")
    if expected is not None and seen != expected:
        if expected - seen:
            errors.append(f"{len(expected - seen)} TAIL mods of the pack not answered")
        if seen - expected:
            errors.append(f"{len(seen - expected)} TAIL mods not in the pack")
    return errors


def check_answers(data, expected: set | None) -> list[str]:
    """What is wrong in the guesses of a guess file, as a list (empty when they follow SCHEMA and
    its pack; the run is checked by check_reader)"""
    errors = []
    mods = data.get("mods") if isinstance(data, dict) else None
    if not isinstance(mods, list):
        return ["no `mods` list"]
    props = SCHEMA["properties"]["mods"]["items"]["properties"]
    seen = set()
    for n, m in enumerate(mods, 1):
        where = f"mod {n} ({str(m.get('mod_hash'))[:8] if isinstance(m, dict) else '?'})"
        if not isinstance(m, dict):
            errors.append(f"{where}: not an object")
            continue
        extra = set(m) - set(props)
        if extra:
            errors.append(f"{where}: unknown fields {sorted(extra)}")
        for k in props:
            if k not in m:
                errors.append(f"{where}: no `{k}`")
        h = m.get("mod_hash")
        if not (isinstance(h, str) and re.fullmatch("[0-9a-f]{64}", h)):
            errors.append(f"{where}: `mod_hash` is not 64 hex characters")
        elif h in seen:
            errors.append(f"{where}: answered twice")
        seen.add(h)
        if m.get("custody") not in CUSTODIES:
            errors.append(f"{where}: `custody` {m.get('custody')!r} not one of {', '.join(CUSTODIES)}")
        b = m.get("branches")
        if b is not None and not (isinstance(b, list) and all(isinstance(x, str) for x in b)):
            errors.append(f"{where}: `branches` is not a list of texts or null")
        if m.get("effective") is not None and not isinstance(m.get("effective"), str):
            errors.append(f"{where}: `effective` is not a text or null")
        for k in ("secret", "sure"):
            if not isinstance(m.get(k), bool):
                errors.append(f"{where}: `{k}` is not true or false")
        if not (isinstance(m.get("note"), str) and m["note"].strip()):
            errors.append(f"{where}: no `note`")
        if m.get("checked") is not None:
            errors.append(f"{where}: `checked` is set: only a person sets it")
    if expected is not None and seen != expected:
        if expected - seen:
            errors.append(f"{len(expected - seen)} mods of the pack not answered")
        if seen - expected:
            errors.append(f"{len(seen - expected)} mods not in the pack")
    return errors


def cmd_check(args):
    """A guess file an analyst wrote for a pack (guesses/<analyst>_<pack>.json): valid, or the list
    of what is wrong (the schema, the name and folder of the file, the entries of the pack not
    answered). Exit 1 when it is not valid"""
    path = pathlib.Path(args.file).resolve()
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        sys.exit(f"{path}: not read ({e})")
    if not isinstance(data, dict):
        sys.exit(f"{path}: not a guess file (a json object)")
    errors = []
    if set(data) != set(GUESS_FILE_FIELDS):
        errors.append(f"the file must have exactly the fields {list(GUESS_FILE_FIELDS)}")
    pack = data.get("pack")
    manifest_path = PACKS_DIR / str(pack) / "pack.json" if isinstance(pack, str) and pack else None
    manifest = json.loads(manifest_path.read_text()) if manifest_path and manifest_path.exists() else None
    if manifest is None:
        errors.append(f"`pack` {pack!r} is not a pack of {PACKS_DIR.relative_to(REPO_ROOT)}")
    kind = data.get("kind")
    if kind not in ("mods", "tails"):
        errors.append(f"`kind` {kind!r} not mods or tails")
    elif manifest is not None and kind != (manifest.get("kind") or "mods"):
        errors.append(f"`kind` {kind!r}: the pack is of kind {manifest.get('kind') or 'mods'}")
    if not (isinstance(data.get("date"), str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", data["date"])):
        errors.append("`date` is not a day, YYYY-MM-DD")
    run = {"id": data.get("analyst"), "model": data.get("model"), "params": data.get("params")}
    errors += [e.replace("`reader.id`", "`analyst`").replace("`reader.", "`")
               for e in check_reader({"reader": run}) if not e.startswith("`reader` must have")]
    if isinstance(run["id"], str) and isinstance(pack, str):
        want = GUESSES_DIR / f"{run['id']}_{pack}.json"
        if path != want:
            errors.append(f"the file must be {want.relative_to(REPO_ROOT)}")
    guesses = data.get("guesses")
    if not isinstance(guesses, dict):
        errors.append("no `guesses` object")
    elif kind in ("mods", "tails"):
        key_field, items = ("tail_mod", "tails") if kind == "tails" else ("mod_hash", "mods")
        expected = set().union(*map(set, manifest["sheets"].values())) if manifest else None
        # an entry still as in answers.json (its custody, its issuance null): not answered yet
        main = "issuance" if kind == "tails" else "custody"
        todo = {k for k, v in guesses.items() if isinstance(v, dict) and v.get(main) is None}
        entries = [{key_field: k, **v} if isinstance(v, dict) else v for k, v in guesses.items() if k not in todo]
        errors += (check_tail_answers if kind == "tails" else check_answers)(
            {items: entries}, expected - todo if expected is not None else None)
        if todo:
            sheets = [n for n, keys in (manifest or {}).get("sheets", {}).items() if todo & set(keys)]
            errors.append(f"{len(todo)} {'TAIL mods' if kind == 'tails' else 'mods'} not answered yet "
                          f"(`{main}` null)" + (f": sheets {', '.join(sheets)}" if sheets else ""))
    for f in SCAN.guess_files():
        if (f["analyst"] == run["id"] and f["file"].resolve() != path and f["model"] is not None
                and (f["model"], f["params"]) != (run["model"], run["params"])):
            errors.append(f"{f['file'].name}: the analyst {run['id']} is the run {f['model']!r} / {f['params']!r}: "
                          f"another model or other parameters need another analyst id")
    if errors:
        print(f"{path}: {len(errors)} problems")
        for e in errors[:60]:
            print("  " + e)
        if len(errors) > 60:
            print(f"  ... and {len(errors) - 60} more")
        sys.exit(1)
    print(f"{path}: valid, {len(guesses)} {'TAIL ' if kind == 'tails' else ''}guesses of the pack {pack}")


# --- score ---------------------------------------------------------------------------------------

def cmd_score(args):
    rows = {r["h"]: r for r in build_rows(args.db)}
    readers = {name: {h: g for h, g in data["guesses"].items()
                      if (not args.review or g.get("review") in args.review) and h in rows}
               for name, data in read_guesses().items() if not args.analyst or name in args.analyst}
    readers = {k: v for k, v in readers.items() if v}
    models = {name: data.get("model") for name, data in read_guesses().items()}
    for name, guesses in readers.items():
        ok = sum(rows[h]["rec"]["custody"] == g["custody"] for h, g in guesses.items())
        print(f"== inferred = {name} ({models.get(name) or 'model unknown'}): {ok}/{len(guesses)}")
    by_mod = collections.defaultdict(dict)
    for name, guesses in readers.items():
        for h, g in guesses.items():
            by_mod[h][name] = g["custody"]
    shared = {h: v for h, v in by_mod.items() if len(v) > 1}
    if shared:
        agree = {h: next(iter(v.values())) for h, v in shared.items() if len(set(v.values())) == 1}
        ok = [h for h, c in agree.items() if rows[h]["rec"]["custody"] == c]
        print(f"== {len(shared)} mods with 2 analysts or more: they agree on {len(agree)}, "
              f"the inferred custody on {len(ok)} of those")
    if not args.quiet:
        for name, guesses in readers.items():
            for h, g in sorted(guesses.items(), key=lambda x: x[1]["custody"]):
                got = rows[h]["rec"]
                if got["custody"] != g["custody"]:
                    print(f"   MISS {name} ?{h[:8]}: {g['custody']:9s} inferred {got['custody']:9s} {got['summary'][:60]}")
    catalog_check(args.db)
    bad = [r for r in rows.values() if r["hint"] in FITS and r["rec"]["custody"] in TOLD
           and r["rec"]["custody"] not in FITS[r["hint"]]]
    counts = collections.Counter(r["rec"]["custody"] for r in rows.values())
    print(f"== all {len(rows)} unknown mods: {len(bad)} custodies the spends contradict; {dict(counts.most_common())}")


def catalog_check(db):
    """The catalog puzzles with a hand set custody, each as spent on chain (its curried values
    and outer layers from the most spent tree that has it), or bare when no puzzle seen has
    it ('bare': no curried values, a weaker test)"""
    hand = {h: dict(fields, name=CONF.KNOWN_PUZZLES[h]["name"])
            for h, fields in CONF.puzzle_overrides_by_hash(CONF.KNOWN_PUZZLES, PUZZLE_OVERRIDES_PATH).items()}
    beh = json.loads(BEHAVIOUR_PATH.read_text())["fingerprints"] if BEHAVIOUR_PATH.exists() else {}
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    ok = tested = 0
    misses = []
    for h, fields in sorted(hand.items(), key=lambda x: x[1]["name"]):
        program = PUZ.catalog_program(h)
        if "custody" not in fields or program is None:
            continue
        row = conn.execute("SELECT layered_puzzle_fingerprint, example_puzzle_reveal FROM trees "
                           "WHERE tree_fingerprint LIKE ? ORDER BY seen_count DESC LIMIT 1", (f"%{h}%",)).fetchone()
        inst, layers, entry, how = program, [], None, "bare"
        if row:
            found = RECOGNIZE.find_mod_instance_in_reveal(PyProgram.from_bytes(bytes(row[1])), h)
            if found is not None:
                inst, how, entry = found, "on chain", beh.get(row[0])
                layers = [CONF.KNOWN_PUZZLES[x]["name"] for x in PUZ.layer_hashes(row[0])
                          if x in CONF.KNOWN_PUZZLES and x != h]
        got = RECOGNIZE.infer_custody(inst, layers, entry)["custody"]
        tested += 1
        ok += got == fields["custody"]
        if got != fields["custody"]:
            misses.append(f"   MISS {fields['name']} ({how}): {fields['custody']}, inferred {got}")
    conn.close()
    print(f"== catalog puzzles with a hand set custody: {ok}/{tested}")
    if misses:
        print("\n".join(misses))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--db", default=str(CONF.DB_PUZZLES), help="the puzzles DB with the trees (default: db/DBiller_puzzles.db)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pack", help="review sheets of unknown mods for analysts")
    p.add_argument("--count", type=int, help="that many, picked at random (default: all of them)")
    p.add_argument("--per-sheet", type=int, help=f"mods in a sheet (default: {MODS_PER_SHEET}, TAIL mods {TAILS_PER_SHEET})")
    p.add_argument("--name", required=True, help="the pack's folder in guesses/packs/")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--new", action="store_true", help="only mods (TAIL mods) nobody guessed yet")
    p.add_argument("--since-height", type=int, help="only mods spent (TAILs run) from this height on (a time window)")
    p.add_argument("--skip-guessed-by", nargs="*", default=[], metavar="ANALYST")
    p.add_argument("--tails", action="store_true", help="the unknown TAIL mods (the TAIL scan) in place of the puzzle mods")
    p.add_argument("--tails-db", default=str(CONF.DB_TAILS), help="the TAIL DB (default: db/DBiller_tails.db)")
    p = sub.add_parser("check", help="check a guess file of an analyst against the schema and its pack")
    p.add_argument("file")
    p = sub.add_parser("score", help="the inferred custody against the analysts")
    p.add_argument("--review", nargs="*", help="only the guesses of these reviews")
    p.add_argument("--analyst", nargs="*", help="only these analysts")
    p.add_argument("--quiet", action="store_true", help="no list of misses")
    args = ap.parse_args()
    {"pack": cmd_pack, "check": cmd_check, "score": cmd_score}[args.cmd](args)


if __name__ == "__main__":
    main()
