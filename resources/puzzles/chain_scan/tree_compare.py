"""Compare the tree system (PUZZLEtiller "Trees", db/DBiller_trees.db filled by the tree_scan job)
with the current one (the layered puzzle fingerprint, db/DBiller_puzzles.db). Reads the DBs,
writes tree_compare.md and tree_compare.json beside this file.
Run from the repo root: .venv/bin/python resources/puzzles/chain_scan/tree_compare.py [DB_TREES]"""
import sys, json, sqlite3, collections, os
sys.path.insert(0, '.')
import src.CONFtiller as CONF
import src.SCANtiller as SCAN
import src.PUZZLEtiller as PUZ
from chia.types.blockchain_format.program import Program as PyProgram

D = os.path.dirname(os.path.abspath(__file__))
out = []
def say(text=''):
    print(text)
    out.append(text)

conn = sqlite3.connect(f"file:{sys.argv[1] if len(sys.argv) > 1 else SCAN.DB_TREES}?mode=ro", uri=True)
lo, hi, spends_scanned = conn.execute("SELECT min(start), max(end), sum(spends) FROM scan_chunks").fetchone()
rows = conn.execute("SELECT tree_fingerprint, layered_puzzle_fingerprint, flat_matches, seen_count FROM trees").fetchall()
trees = {tfp: (PUZ.parse_tree_fingerprint(tfp), fp, ok, seen) for tfp, fp, ok, seen in rows}
total = sum(v[3] for v in trees.values())
say(f"# Tree system against the current one\n")
say(f"Heights {lo:,} to {hi:,}: {total:,} spends, {len(trees):,} layer trees.\n")

# --- 1. the layer tree against the layered puzzle fingerprint ---------------------------------
say("## 1. Layer trees against layered puzzle fingerprints\n")
by_flat = collections.defaultdict(list)
for tfp, (tree, fp, ok, seen) in trees.items():
    by_flat['|'.join(PUZ.flat(tree))].append(tfp)
bad = [(tfp, v) for tfp, v in trees.items() if not v[2]]
say(f"- trees whose labels in pre-order are not what the current walk gives: {len(bad)} "
    f"({sum(v[3] for _, v in bad):,} spends)")
for tfp, (tree, fp, ok, seen) in bad[:10]:
    say(f"  - {seen:,}: tree `{PUZ.tree_text(tree)}`, current `{' | '.join(SCAN.sub_puzzle_name(h) for h in fp.split('|'))}`")
collide = {fp: ts for fp, ts in by_flat.items() if len(ts) > 1}
say(f"- layered puzzle fingerprints: {len(by_flat):,}; with more than one tree (what the flat list hides): "
    f"{len(collide)} ({sum(trees[t][3] for ts in collide.values() for t in ts):,} spends)")
for fp, ts in sorted(collide.items(), key=lambda kv: -sum(trees[t][3] for t in kv[1]))[:20]:
    say(f"  - `{' | '.join(PUZ.label_name(l) for l in fp.split('|'))}`")
    for t in sorted(ts, key=lambda t: -trees[t][3]):
        say(f"    - {trees[t][3]:,}: `{PUZ.tree_text(trees[t][0])}`")
multi = [v for v in trees.values() if len(PUZ.flat(v[0])) > 1]
branching = [v for v in multi if any(len(n[1]) > 1 for n in PUZ.nodes(v[0]))]
say(f"- trees of 2+ layers: {len(multi):,}; branching (a layer with 2+ child layers): {len(branching):,} trees, "
    f"{sum(v[3] for v in branching):,} spends of {sum(v[3] for v in multi):,}")
off = collections.Counter()
for tree, fp, ok, seen in trees.values():
    for label, children in PUZ.nodes(tree):
        if label in CONF.KNOWN_PUZZLES:
            inner_arg = CONF.KNOWN_PUZZLES[label].get('inner_arg')
            for pos, child in children:
                if pos != inner_arg:
                    off[(PUZ.label_name(label), pos, inner_arg)] += 1
say(f"- child layers of a known layer that are not at its `inner_arg` (data beside the inner puzzle, or a missing "
    f"`inner_arg`): {sum(off.values())}")
for (name, pos, inner_arg), n in off.most_common(12):
    say(f"  - {n} trees: `{name}` argument {pos} (inner_arg: {inner_arg})")

# the counts of the current DB on the same heights
try:
    cur = sqlite3.connect(f"file:{CONF.DB_PUZZLES}?mode=ro", uri=True)
    current = dict(cur.execute("""SELECT p.layered_puzzle_fingerprint, sum(b.spends) FROM puzzle_spends_blocks b
        JOIN puzzles p ON p.id = b.puzzle_id WHERE b.height >= ? AND b.height < ? GROUP BY 1""", (lo, hi)).fetchall())
    mine = {fp: sum(trees[t][3] for t in ts) for fp, ts in by_flat.items()}
    same = sum(1 for fp, n in mine.items() if current.get(fp) == n)
    say(f"- against `db/DBiller_puzzles.db` on the same heights: {sum(current.values()):,} spends there, {total:,} here; "
        f"{same:,} of {len(mine):,} fingerprints have the same count")
    diff = sorted(((fp, current.get(fp, 0), mine.get(fp, 0)) for fp in set(current) | set(mine)
                   if current.get(fp, 0) != mine.get(fp, 0)), key=lambda x: -abs(x[1] - x[2]))
    for fp, a, b in diff[:12]:
        say(f"  - current {a:,}, trees {b:,}: `{' | '.join(PUZ.label_name(l) for l in fp.split('|'))}`")
    if diff:
        say("  (the current DB still has the fingerprints from before the not-curried inner puzzle change, "
            "until `refingerprint` and a rescan)")
except sqlite3.Error as e:
    say(f"- the current DB could not be read: {e}")

# --- 2. similar layered puzzles ----------------------------------------------------------------
say("\n## 2. Layered puzzles one or two edits from a known one\n")
# an unknown mod curried twice is one node ('+?mod'), or every instance of a contract is its own tree
collapsed = {tfp: PUZ.collapse_curried_mods(v[0]) for tfp, v in trees.items()}
groups = collections.defaultdict(list)
for tfp, t in collapsed.items():
    groups[PUZ.tree_fingerprint(t)].append(tfp)
say(f"With an unknown mod curried twice collapsed into one node (`+?mod`, as `+` for a known puzzle): "
    f"{len(trees):,} trees become {len(groups):,}.\n")
def is_known(tree):
    return all(l in CONF.KNOWN_PUZZLES or l in (PUZ.CURRIED_AGAIN, PUZ.QUOTED_CONDITIONS_FINGERPRINT) for l in PUZ.flat(tree))
seen_of = {g: sum(trees[t][3] for t in ts) for g, ts in groups.items()}
tree_of = {g: collapsed[ts[0]] for g, ts in groups.items()}
known = {g: t for g, t in tree_of.items() if is_known(t)}
unknown = {g: t for g, t in tree_of.items() if not is_known(t) and len(PUZ.flat(t)) > 1}
similar = {}
for g, tree in unknown.items():
    best = None
    size = sum(1 for _ in PUZ.nodes(tree))
    for k, ktree in known.items():
        d = PUZ.tree_distance(tree, ktree)
        # at least one node in common: fewer edits than the nodes of the smaller tree
        if d <= 2 and d < min(size, sum(1 for _ in PUZ.nodes(ktree))) and (best is None or (d, -seen_of[k]) < (best[0], -seen_of[best[1]])):
            best = (d, k)
    if best:
        similar[g] = best
say(f"Trees with an unknown layer (2+ layers): {len(unknown):,} ({sum(seen_of[g] for g in unknown):,} spends); "
    f"{len(similar):,} of them ({sum(seen_of[g] for g in similar):,} spends) are 1 or 2 edits from a tree whose layers "
    f"are all known and share a layer with it (1 edit: {sum(1 for b in similar.values() if b[0] == 1):,}).\n")
def label_of(g):
    reveal = conn.execute("SELECT example_puzzle_reveal FROM trees WHERE tree_fingerprint = ?", (groups[g][0],)).fetchone()[0]
    fp = '|'.join(PUZ.flat(trees[groups[g][0]][0]))
    return PUZ.classification_label(PUZ.classify_fingerprint(fp, PyProgram.from_bytes(bytes(reveal))), fp)
say("| spends | edits | unknown tree | nearest known | its label |\n|---:|---:|---|---|---|")
for g in sorted(similar, key=lambda g: -seen_of[g])[:25]:
    d, k = similar[g]
    say(f"| {seen_of[g]:,} | {d} | `{PUZ.tree_text(unknown[g])}` | `{PUZ.tree_text(known[k])}` | {label_of(k)} |")

# --- 3. the code trees of the puzzle mods ---------------------------------------------------------
say("\n## 3. Puzzle mods: shared code\n")
index = PUZ.CodeIndex()
catalog = set()
for h in CONF.KNOWN_PUZZLES:
    program = PUZ.catalog_program(h)
    if program is not None:
        index.add(h, program)
        catalog.add(h)
mods = conn.execute(f"SELECT mod_hash, code FROM {SCAN.unknown_mods_table(conn)}").fetchall()
for h, code in mods:
    index.add(h, PyProgram.from_bytes(bytes(code)))
scanned = [h for h, _ in mods if h not in catalog]
# how many spends each unknown mod is in
mod_spends = collections.Counter()
for tree, fp, ok, seen in trees.values():
    for l in set(PUZ.flat(tree)):
        mod_spends[l] += seen
say(f"Index: {len(catalog):,} catalog puzzles with code, {len(scanned):,} unknown mods met by the scan; subtrees of "
    f"{PUZ.SUBTREE_MIN_NODES}+ nodes, each weighted by how few mods have it.\n")

# the check: a catalog puzzle that changed (same file, another hash) must find its other version
changed = [h for h in catalog if '_CHANGED_FOUND_ON_' in CONF.KNOWN_PUZZLES[h]['name']]
def stem(h):
    return CONF.KNOWN_PUZZLES[h]['name'].split('_CHANGED_FOUND_ON_')[0]
hits, same_file, shares = {0: 0, 1: 0}, {0: 0, 1: 0}, {0: [], 1: []}
file_of = lambda h: CONF.KNOWN_PUZZLES[h].get('file_name')
for kind in (0, 1):
    for h in changed:
        best = index.similar(h, kind, top=1, among=catalog)
        hits[kind] += bool(best) and stem(best[0][0]) == stem(h)
        same_file[kind] += bool(best) and (stem(best[0][0]) == stem(h) or file_of(best[0][0]) == file_of(h))
        shares[kind].append(best[0][2] if best else 0.0)
median = lambda xs: sorted(xs)[len(xs) // 2]
say(f"- check on the catalog's own versions ({len(changed)} puzzles named `_CHANGED_FOUND_ON_`): the best match is "
    f"another version of the same puzzle for {hits[1]} (the same file name, also in another project: {same_file[1]}); "
    f"median share of the code found in the best match: {median(shares[1]):.0%} (exact subtrees: {hits[0]}, {median(shares[0]):.0%})")
results = {}
for h in scanned:
    shape, exact = index.similar(h, 1, among=catalog), index.similar(h, 0, among=catalog)
    results[h] = dict(spends=mod_spends.get(h, 0),
                      shape=[(CONF.KNOWN_PUZZLES[o]['name'], round(j, 3), round(c, 3)) for o, j, c in shape],
                      exact=[(CONF.KNOWN_PUZZLES[o]['name'], round(j, 3), round(c, 3)) for o, j, c in exact])
def best(h, kind='shape'):
    return results[h][kind][0][2] if results[h][kind] else 0.0
bands = collections.Counter('90%+' if best(h) >= .9 else '60-90%' if best(h) >= .6 else '30-60%' if best(h) >= .3 else 'under 30%' for h in scanned)
say(f"- unknown mods by the share of their code found in a catalog puzzle (shapes): " + ', '.join(f"{k}: {bands[k]}" for k in ('90%+', '60-90%', '30-60%', 'under 30%')))
say(f"- with exact subtrees the best match is 60%+ for {sum(1 for h in scanned if best(h, 'exact') >= .6)}, with shapes for {sum(1 for h in scanned if best(h) >= .6)}\n")
say("| spends | unknown mod | best matches by shape: share of the mod found in it (jaccard) | best exact |\n|---:|---|---|---|")
for h in sorted(scanned, key=lambda h: -results[h]['spends'])[:30]:
    r = results[h]
    fmt = lambda xs: ', '.join(f"{n.lstrip('-')[-34:]} {c:.0%} ({j:.0%})" for n, j, c in xs[:2]) or '-'
    say(f"| {r['spends']:,} | `?{h[:8]}` | {fmt(r['shape'])} | {fmt(r['exact'][:1])} |")

open(f"{D}/tree_compare.md", 'w').write('\n'.join(out) + '\n')
json.dump(dict(heights=[lo, hi], spends=total,
               collisions={fp: {t: trees[t][3] for t in ts} for fp, ts in collide.items()},
               similar_trees={g: dict(edits=b[0], known=b[1], spends=seen_of[g]) for g, b in similar.items()},
               similar_mods=results), open(f"{D}/tree_compare.json", 'w'), indent=1)
