"""Guesses about the unknown puzzle mods: packs for readers (agents or a person), their answers
checked and imported, and the inferred custody scored against them (EXPLORING: classification,
internal/classification.md).

  pack    review sheets of unknown mods for readers, in guesses/todo/<name>/: sheet_N.md (one
          block per mod: layers, code matches, curried values, what the spends output, the
          code), answers_N.json (to fill in), and guesses/todo/schema.json
  submit  check a filled answers file against the schema and its pack, and merge it into the
          file of its reader, guesses/<reader id>.json (a guess per mod hash). The reader is a
          run, named by the agent in the file's `reader` block (id, model, params): two runs of
          one model with other parameters are two readers. `checked` is never taken from a
          reader: only a person sets it
  score   the inferred custody of the day (src/RECOGNIZEtiller.py) against each reader, and
          against the mods where the readers agree; the catalog puzzles with a hand set
          custody; the custodies the runtime behaviour contradicts

Reads db/DBiller_puzzles.db (or --db, e.g. a .backup copy) and chain_scan/behaviour.json
read-only. Run from the repo root:
  .venv/bin/python resources/puzzles/guess.py pack --count 50 --parts 1 --name round_1 --new
  .venv/bin/python resources/puzzles/guess.py submit guesses/todo/round_1/answers_1.opus-high.json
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
TODO_DIR = GUESSES_DIR / "todo"
PUZZLE_OVERRIDES_PATH = PUZZLES_DIR / "catalog" / "overrides" / "puzzle_overrides.json"
BEHAVIOUR_PATH = REPO_ROOT / CONF.BEHAVIOUR_HINTS_PATH
CUSTODIES = ("KEY", "KEYS", "SINGLETON", "OFFER", "ANYONE", "CONTRACT", "UNKNOWN")
FIELDS = ("custody", "branches", "effective", "secret", "sure", "note")
CODE_CHARS = 2500  # longer code is cut in a sheet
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
            "checked": {"type": "null", "description": "only a person sets it, never a reader"},
        }}}},
}

SHEET_HEADER = """# Guess pack `{name}`, sheet {part} of {parts}: unknown puzzle mods {first}-{last} of {count}

Answer in a copy of `answers_{part}.json` named `answers_{part}.<your reader id>.json`, next to it
(its schema: `../schema.json`), one entry per mod, without looking at what any program or any
other reader says about it (see `resources/puzzles/AGENTS.md`). First fill its `reader` block:
`id` (your run: lower case, e.g. `opus-5-5-high-2026-11-24`, the same id only for the same
model and parameters), `model` (your model id), `params` (what makes the run differ, or null).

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

A message or an announcement from a plain puzzle hash (not a singleton) is CONTRACT, not SINGLETON.
A signature on a constant message (no coin id, no amount) can be replayed: it does not gate.

## The fields

- `custody`: one of the values above, as the code intends.
- `branches`: when there is more than one way to spend it, one text per branch with its custody,
  e.g. `["KEY: pubkey 0x95a8... signs", "CONTRACT after ASSERT_SECONDS_ABS: fixed split"]`; else null.
- `effective`: the custody in practice when a flaw changes it (e.g. the amount is never asserted,
  so anyone can take the extra), else null.
- `secret`: true when a hash preimage (a password) gates a spend, else false.
- `sure`: true or false.
- `note`: what it does, in one or two sentences.
- `checked`: leave it null: only a person sets it.

The code of a long mod is cut at {code_chars} characters.
"""


# --- the unknown mods, as the readers see them ---------------------------------------------------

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
    return lines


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
        tfp, lfp, rev = conn.execute(
            "SELECT tree_fingerprint, layered_puzzle_fingerprint, example_puzzle_reveal FROM trees "
            "WHERE tree_fingerprint LIKE ? ORDER BY seen_count DESC LIMIT 1", (f"%{h}%",)).fetchone()
        inst = RECOGNIZE.find_mod_instance_in_reveal(PyProgram.from_bytes(bytes(rev)), h) or codes[h]
        whole_mod, table, user_args = RECOGNIZE.uncurry_puzzle_instance(inst)
        layers = [CONF.KNOWN_PUZZLES[x]["name"] for x in PUZ.layer_hashes(lfp) if x in CONF.KNOWN_PUZZLES]
        entry = beh.get(lfp)
        matches = RECOGNIZE.top_distinct_lineage_matches(m["matches"], m["subtrees"], top=2)
        rows.append(dict(h=h, m=m, tfp=tfp, entry=entry, whole_mod=whole_mod, table=table, user_args=user_args,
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
    if r["table"] is not None:
        body = r["whole_mod"].uncurry()[0]
        md += [f"**Table constants**: {', '.join(table_constants(r['table'])) or '-'}", "",
               "**Body** (paths 4, 6, 10... read the table):", "", "```clvm", disassemble(body)[:CODE_CHARS],
               "```", "", "**Table**:", "", "```clvm", disassemble(r["table"])[:CODE_CHARS], "```", ""]
    else:
        md += ["**Code**:", "", "```clvm", disassemble(r["whole_mod"])[:CODE_CHARS], "```", ""]
    return md


def read_guesses() -> dict:
    """reader -> its file (reader, model, guesses: mod hash -> guess)"""
    return {p.stem: json.loads(p.read_text()) for p in sorted(GUESSES_DIR.glob("*.json"))}


# --- pack ----------------------------------------------------------------------------------------

def cmd_pack(args):
    out_dir = TODO_DIR / args.name
    if out_dir.exists():
        sys.exit(f"{out_dir} exists: choose another --name")
    rows = build_rows(args.db)
    guesses = read_guesses()
    skip = set()
    for reader, data in guesses.items():
        if args.new or reader in args.skip_guessed_by:
            skip |= set(data["guesses"])
    pool = [r for r in rows if r["h"] not in skip
            and (args.since_height is None or (r["m"]["last_height"] or 0) >= args.since_height)]
    picked = random.Random(args.seed).sample(pool, min(args.count, len(pool)))
    out_dir.mkdir(parents=True)
    (TODO_DIR / "schema.json").write_text(json.dumps(SCHEMA, indent=1) + "\n")
    size = -(-len(picked) // args.parts)
    manifest = {"name": args.name, "made": datetime.date.today().isoformat(), "seed": args.seed,
                "since_height": args.since_height, "sheets": {}}
    for part in range(args.parts):
        chunk = picked[part * size:(part + 1) * size]
        if not chunk:
            break
        first = part * size + 1
        md = [SHEET_HEADER.format(name=args.name, part=part + 1, parts=args.parts, first=first,
                                  last=first + len(chunk) - 1, count=len(picked), code_chars=CODE_CHARS)]
        answers = []
        for i, r in enumerate(chunk, first):
            md += mod_block(i, r)
            answers.append(dict(mod_hash=r["h"], custody=None, branches=None, effective=None, secret=None,
                                sure=None, note=None, checked=None))
        (out_dir / f"sheet_{part + 1}.md").write_text("\n".join(md) + "\n")
        (out_dir / f"answers_{part + 1}.json").write_text(json.dumps(
            {"reader": {"id": None, "model": None, "params": None}, "mods": answers}, indent=2) + "\n")
        manifest["sheets"][str(part + 1)] = [r["h"] for r in chunk]
        print(f"sheet_{part + 1}.md: {len(chunk)} mods")
    (out_dir / "pack.json").write_text(json.dumps(manifest, indent=1) + "\n")
    print(f"{len(picked)} of {len(pool)} mods ({len(skip)} skipped) in {out_dir}")


# --- submit --------------------------------------------------------------------------------------

def check_answers(data, expected: set | None) -> list[str]:
    """What is wrong in an answers file (empty when it follows SCHEMA and its pack)"""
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


def cmd_submit(args):
    path = pathlib.Path(args.file)
    data = json.loads(path.read_text())
    # the mods it must answer: one sheet of its pack (pack.json next to it), or the whole pack
    expected = None
    manifest_path = path.parent / "pack.json"
    if manifest_path.exists():
        sheets = [set(v) for v in json.loads(manifest_path.read_text())["sheets"].values()]
        given = {m.get("mod_hash") for m in data.get("mods", []) if isinstance(m, dict)}
        expected = max(sheets + [set().union(*sheets)], key=lambda s: len(s & given) - len(s - given))
    errors = check_answers(data, expected)
    if errors:
        print(f"{path}: {len(errors)} problems, nothing imported")
        for e in errors[:40]:
            print("  " + e)
        sys.exit(1)
    review = args.review or path.parent.name
    run = data["reader"]
    reader_path = GUESSES_DIR / f"{run['id']}.json"
    reader = (json.loads(reader_path.read_text()) if reader_path.exists()
              else {"reader": run["id"], "model": run["model"], "params": run["params"], "guesses": {}})
    if (reader.get("model"), reader.get("params")) != (run["model"], run["params"]) and reader.get("model") is not None:
        sys.exit(f"{reader_path} is the run {reader.get('model')!r} / {reader.get('params')!r}: "
                 f"another model or other parameters need another reader id")
    reader["model"], reader["params"] = run["model"], run["params"]
    today = datetime.date.today().isoformat()
    replaced = 0
    for m in data["mods"]:
        replaced += m["mod_hash"] in reader["guesses"]
        reader["guesses"][m["mod_hash"]] = {**{k: m[k] for k in FIELDS}, "review": review, "date": today, "by": None}
    reader["guesses"] = dict(sorted(reader["guesses"].items()))
    if args.dry_run:
        print(f"{path}: valid, {len(data['mods'])} guesses ({replaced} replaced) for {run['id']} (dry run)")
        return
    GUESSES_DIR.mkdir(exist_ok=True)
    reader_path.write_text(json.dumps(reader, indent=1) + "\n")
    print(f"{path}: {len(data['mods'])} guesses ({replaced} replaced) into {reader_path}")


# --- score ---------------------------------------------------------------------------------------

def cmd_score(args):
    rows = {r["h"]: r for r in build_rows(args.db)}
    readers = {name: {h: g for h, g in data["guesses"].items()
                      if (not args.review or g.get("review") in args.review) and h in rows}
               for name, data in read_guesses().items() if not args.reader or name in args.reader}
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
        print(f"== {len(shared)} mods with 2 readers or more: they agree on {len(agree)}, "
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
    p = sub.add_parser("pack", help="review sheets of unknown mods for readers")
    p.add_argument("--count", type=int, required=True)
    p.add_argument("--parts", type=int, default=1)
    p.add_argument("--name", required=True, help="the pack's folder in guesses/todo/")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--new", action="store_true", help="only mods nobody guessed yet")
    p.add_argument("--since-height", type=int, help="only mods spent from this height on (a time window)")
    p.add_argument("--skip-guessed-by", nargs="*", default=[], metavar="READER")
    p = sub.add_parser("submit", help="check a filled answers file and import it")
    p.add_argument("file")
    p.add_argument("--review", help="the review name (default: the pack's folder)")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("score", help="the inferred custody against the readers")
    p.add_argument("--review", nargs="*", help="only the guesses of these reviews")
    p.add_argument("--reader", nargs="*", help="only these readers")
    p.add_argument("--quiet", action="store_true", help="no list of misses")
    args = ap.parse_args()
    {"pack": cmd_pack, "submit": cmd_submit, "score": cmd_score}[args.cmd](args)


if __name__ == "__main__":
    main()
