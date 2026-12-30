# The tree system

How rototiller peels a puzzle into layers, and how it compares the code of a layer it does not
know with the catalog. What the layers are used for (family, puzzle type, custody, the label)
is in [How puzzles are classified](classification.md); the code, the tables and the commands
are in [Puzzle recognition](../resources/puzzles/README.md), "Unrolling a puzzle into layers"
and "Trees". The words are in the [Glossary](glossary.md), "The tree system".

## The layer tree

A puzzle is a program with data curried into it, and the data can hold other curried programs:
an NFT is a singleton layer around an NFT state layer, around an ownership layer that holds a
transfer program and the owner's puzzle. Rototiller uncurries it step by step and keeps what it
finds as a **tree**: a node per layer (its mod hash), its children the curried arguments that
are layers, each with its position.

```
singleton(2=nft_state(4=nft_ownership(3=transfer_program,4=p2_standard)))
```

- Read in pre-order, the labels of the tree are the **layered puzzle fingerprint**
  (`singleton|nft_state|nft_ownership|transfer_program|p2_standard`): the key of a puzzle
  everywhere in roto. On the whole chain the tree in pre-order gives every fingerprint, and no
  fingerprint has two trees.
- The walk stops at a puzzle the catalog knows. Only the catalog decides what is known, so a
  fingerprint is the same on every machine; a new catalog can change fingerprints, and the
  puzzles DB computes them again (`refingerprint`, see the flow in
  [How puzzles are classified](classification.md)).
- A known puzzle curried in two steps is one level, `+` (`singleton|action|+|finalizer`): its
  data would otherwise give every pool its own fingerprint.

## Folds, at read time

Two cases make one program look like more than one layer. The fingerprint keeps them as they
are (it never changes because of a guess); they are folded only when trees are compared or
shown (`collapse_curried_mods`, the TREE page, `tree_folds`):

- **an unknown mod curried twice** is one node, `+?mod`;
- **a compiled mod**: a mod compiled with functions or constants has the form of a curried one,
  `(a (q . BODY) (c (q . TABLE) 1))`, so the walk cuts it into the mod and its body. Roto tells
  them apart by the **function rule**: the body calls into its table, `(a PATH (c 2 ...))`. It
  holds for 3,816 of the 4,202 compiled catalog mods and is wrong for 2 of the 28 real curries
  with one tree seen on chain, so the TREE page says `not sure` when the answer may be wrong.
  The builds of one body whose tables differ only in atoms (data compiled in) are one node.

The extra layer of a compiled mod is constant (a table never changes) and goes away once the
mod is in the catalog. Folding the fingerprint itself was set aside: a fold that turns out wrong
would merge or split puzzles in the DB.

## The code index

An unknown layer has no name, but its code can be compared with the code of every catalog
puzzle. Every node of a program has a hash, computed like a puzzle hash, so two builds of the
same source share most of their **subtrees** (also with the data atoms blanked: the shape).

- **share**: how much of the unknown mod's code is found in the catalog puzzle (weighted);
- **jaccard**: what the two have in common out of all the code of both, low when the sizes
  differ;
- **match kind**: `match` (a build of it), `inside` (its code is part of a much bigger puzzle,
  usually shared helpers: a share of 100% with a jaccard of 0.07 is common), `same shape` (a
  small mod with the same code and other constants), `too small` (fewer than 10 subtrees).

The screens show the closest catalog puzzle by jaccard, with the jaccard as the percentage
(`72% slot_machine: slot`, `3% inside jdid: julia_did`): the share alone says little, a small
mod has 100% in any bigger puzzle that holds it. The matches saved are the 3 best by share and
the 3 best by jaccard. The recognizer and the code guess still read the share (their rules were
measured on it).

The `tree_index` job builds the index in memory (20 s and 1.9 GB for the catalog, so in its own
process) and saves the results in the puzzles DB; the service runs it when the puzzles have new
unknown mods or the catalog changed. The whole compiled mod is indexed, not only its body: a
body alone is "inside" the catalog puzzle it is a build of. From the same puzzles and catalog it
gives the same result (the sums are made in a fixed order).

The index names an unknown layer in the labels: kind `match` with a share of 0.5 or more,
`~name (guess)` (`singleton + ~julia_did (guess)`). Below that the label keeps the `?hash`;
every match, with its share and jaccard, is on the TREE page and on the CLOSEST page of a mod of
the unknown puzzle mods view (its closest match is in the table of the selected mod).

## The nearest known tree

A tree with an unknown layer is compared with the trees whose layers are all known: the nearest
one 1 or 2 edits away (`tree_distance`), sharing a layer, is saved in the index
(`unknown_tree_matches`). The TREE page lists the 10 closest, at any distance, when the puzzle has an
unknown layer (`SCAN.nearest_known_trees`, computed when the page is read), with the layers that
change; enter opens one. It says what the puzzle looks like around its unknown part: an NFT
with an unknown owner puzzle is next to the NFT with a known one.

## Known limits

- **A small mod says little.** Under 10 subtrees the code match says `too small` or `same
  shape as x`, not what the mod does: the same 25-byte body is `bls_member` with 50
  (AGG_SIG_ME, a key signs) and, with 51 (CREATE_COIN), a puzzle that lets anyone choose where
  the coin goes (315k spends on chain, now in the catalog by hand as
  `create_coin_from_solution`). Naming a small mod by the conditions it outputs is not built.
- **The function rule can be wrong** on a curried program that runs itself (`run_self`) and
  misses compiled mods with a single constant (an atom), 99 in the catalog: their extra layer
  stays.
- **The thresholds of the match kinds** were measured once on the catalog (its builds: jaccard
  0.37 to 1.0; false 100% shares: jaccard 0.01 to 0.13). Measure them again when the catalog
  grows.
