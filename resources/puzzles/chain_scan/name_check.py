"""The labels of the layered puzzles, to check a change of the naming rules: the labels shared by
more than one puzzle, the puzzles with no label, the labels that depend on the example puzzle,
and, against the saved snapshot, the labels that changed and the merges (puzzles with different
labels before and the same one now). A naming rule must not merge puzzles by accident.

Run from the repo root on a copy of a puzzles DB (sqlite3 db/DBiller_puzzles.db ".backup COPY"):
    .venv/bin/python resources/puzzles/chain_scan/name_check.py COPY [--save] [--top N]
--save keeps this run as the snapshot the next runs compare with (name_check.json, git-ignored).
The puzzles are classified again from their example with the current catalog, as export.py does."""
import argparse, collections, json, sqlite3, sys, types
from pathlib import Path
sys.path.insert(0, '.')
import src.CONFtiller as CONF
import src.SCANtiller as SCAN
import src.PUZZLEtiller as PUZ
from chia.types.blockchain_format.program import Program as PyProgram

SNAPSHOT = Path(__file__).parent / 'name_check.json'
NO_LABEL = '(no label)'


def layers_text(subs: list) -> str:
    """The layers by their short names, an unknown one by its hash prefix"""
    out = []
    for h in subs:
        if h == PUZ.CURRIED_AGAIN:
            out.append('+')
        elif h in CONF.KNOWN_PUZZLES:
            out.append(PUZ.catalog_short_name(h, ' '))
        else:
            # a mod hash not in the catalog: its prefix; a shape fingerprint, quoted conditions: their name
            out.append(f"?{h[:8]}" if len(h) == 64 else SCAN.sub_puzzle_name(h))
    return ' | '.join(out)


def puzzles(db: str) -> dict:
    """fingerprint -> (spends, layers, example reveal), the rows that get the same fingerprint
    with the current catalog merged"""
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'unknown_mod_matches'").fetchone():
        SCAN.load_code_guesses(conn)  # the unknown layers the code match names (~slot), as roto does
    out = {}
    for reveal, count in conn.execute("SELECT example_puzzle_reveal, seen_count FROM puzzles"):
        if reveal is None:
            continue
        fp, subs = SCAN.classify_puzzle(PyProgram.from_bytes(reveal))
        if fp is None:
            continue
        spends, _, best_reveal, best = out.get(fp, (0, subs, reveal, -1))
        if (count or 0) > best:
            best_reveal, best = reveal, count or 0
        out[fp] = (spends + (count or 0), subs, best_reveal, best)
    return {fp: (spends, subs, reveal) for fp, (spends, subs, reveal, _) in out.items()}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('db')
    parser.add_argument('--save', action='store_true')
    parser.add_argument('--top', type=int, default=25, help='shared labels listed (by spends)')
    args = parser.parse_args()

    found = puzzles(args.db)
    now = {}
    for fp, (spends, subs, reveal) in found.items():
        label = SCAN.catalog_classification(fp, reveal)['label'] or NO_LABEL
        now[fp] = {'label': label, 'spends': spends, 'layers': layers_text(subs)}
    # the label without an example, as a screen asks it: the catalog of the copy gives the
    # example (SCAN.catalog_classification); a fresh cache, the custody is cached per fingerprint
    PUZ._custody_cache.clear()
    copy = SCAN.PuzzleCatalog(args.db)  # not loaded: load() would harvest into puzzle_harvesting/
    copy.entries = {fp: types.SimpleNamespace(example_puzzle_reveal=reveal) for fp, (_, _, reveal) in found.items()}
    SCAN.CATALOG = copy
    no_example = {fp: SCAN.catalog_classification(fp)['label'] or NO_LABEL for fp in found}

    groups = collections.defaultdict(list)
    for fp, p in now.items():
        groups[p['label']].append(fp)
    shared = {label: fps for label, fps in groups.items() if len(fps) > 1 and label != NO_LABEL}
    total = sum(p['spends'] for p in now.values())

    def spends(fps):
        return sum(now[fp]['spends'] for fp in fps)

    print(f"{len(now):,} layered puzzles, {total:,} spends, {len(groups):,} labels")
    print(f"shared labels: {len(shared):,}, {sum(len(f) for f in shared.values()):,} puzzles, "
          f"{spends([fp for f in shared.values() for fp in f]):,} spends")
    print(f"no label: {len(groups.get(NO_LABEL, [])):,} puzzles, {spends(groups.get(NO_LABEL, [])):,} spends")
    depends = [fp for fp in now if now[fp]['label'] != no_example[fp]]
    print(f"label depends on the example: {len(depends):,} puzzles, {spends(depends):,} spends")

    print(f"\nshared labels, by spends (the first {args.top}):")
    for label, fps in sorted(shared.items(), key=lambda kv: -spends(kv[1]))[:args.top]:
        fps.sort(key=lambda fp: -now[fp]['spends'])
        print(f"  {label}: {len(fps)} puzzles, {spends(fps):,} spends")
        for fp in fps[:5]:
            print(f"    {now[fp]['spends']:>11,}  {now[fp]['layers']}")
        if len(fps) > 5:
            print(f"    ... {len(fps) - 5} more")

    if depends:
        print("\nlabel depends on the example (with -> without), by spends:")
        for fp in sorted(depends, key=lambda fp: -now[fp]['spends'])[:10]:
            print(f"  {now[fp]['spends']:>11,}  {now[fp]['label']} -> {no_example[fp]}   {now[fp]['layers']}")

    if SNAPSHOT.exists():
        before = json.loads(SNAPSHOT.read_text())
        common = [fp for fp in now if fp in before]
        changed = [fp for fp in common if now[fp]['label'] != before[fp]['label']]
        print(f"\nagainst the snapshot ({len(before):,} puzzles, {len(common):,} in both): "
              f"{len(changed):,} labels changed, {spends(changed):,} spends")
        renames = collections.Counter((before[fp]['label'], now[fp]['label']) for fp in changed)
        for (old, new), n in renames.most_common(args.top):
            print(f"  {n:>5}  {old} -> {new}")
        # a merge: one label now for puzzles that had different labels in the snapshot
        merges = []
        for label, fps in groups.items():
            old = {before[fp]['label'] for fp in fps if fp in before}
            if len(old) > 1:
                merges.append((label, old, [fp for fp in fps if fp in before]))
        print(f"merges: {len(merges)}")
        for label, old, fps in sorted(merges, key=lambda m: -spends(m[2])):
            print(f"  {label} <- {' + '.join(sorted(old))}  ({len(fps)} puzzles, {spends(fps):,} spends)")
    else:
        print("\nno snapshot yet: run with --save to keep this one")

    if args.save:
        SNAPSHOT.write_text(json.dumps(now, indent=1, sort_keys=True))
        print(f"saved {SNAPSHOT}")


if __name__ == '__main__':
    main()
