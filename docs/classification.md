# How puzzles are classified

Every coin on Chia is locked by a puzzle (a program). Rototiller wants to say, for any coin it
shows, **what it is** and **who can spend it**, in words a person understands. This page
explains the approach: what we try to tell, where each answer comes from, and how much we
trust it. The details of the code and the files are in [Puzzle recognition](../resources/puzzles/README.md).

The classification is still being explored: names and values can be changed or reset until
its shape is final.

## What we want to know

Six values, plus a name:

| Value | The question | Examples |
| --- | --- | --- |
| **family** | How does the coin live? | XCH (a plain coin), CAT (every child is the same token), SINGLETON (one coin that goes on, its lineage checked) |
| **asset** | What token does it carry? | XCH, CAT1, CAT2, rCAT (a revocable CAT); none for a singleton. Set by the code only |
| **puzzle type** | What is the coin? | NFT, DID, plot NFT, vault, liquidity pool, launcher; with none, its asset: XCH, CAT1, CAT2, rCAT (a singleton: singleton) |
| **custody** | What does a spend need? | KEY (a signature), KEYS (several: m of n), SINGLETON (a singleton's approval), OFFER (whoever takes the offer), ANYONE, CONTRACT (its own rules) |
| **held by** | Who owns it, when the layers show it? | VAULT (a coin of a vault); none when the layers do not say. Set by the code only |
| **project** | Who wrote it? | chia, TibetSwap, warp, Circuit DAO, forge, slot machine |
| **name** | What does it do, in a few words? | "standard transaction", "pool reward", "XCH reserve" |

An NFT held in a normal wallet is family SINGLETON, puzzle type NFT, custody KEY, project chia.
A CAT2 in a vault is family CAT, asset CAT2, puzzle type CAT2, custody SINGLETON (the vault
singleton approves its spends), held by VAULT. Custody is how a coin is spent, held by is who
owns it: the two differ for the coins of a vault.

## The idea: layers

Chia puzzles are built like onions. A CAT is the CAT layer wrapped around an inner puzzle (often
the standard transaction). An NFT is a singleton layer, around an NFT state layer, around an
ownership layer, around the owner's puzzle. Each layer is a known program with data curried
(baked) into it.

So rototiller does not try to recognize a whole puzzle. It **peels it into layers** and looks up
each layer in a catalog of known programs. The list of layer hashes, joined with `|`, is the
**layered puzzle fingerprint**: two coins with the same layers have the same fingerprint,
whatever their data (owner, amount, token id).

```
   coin's puzzle
        │  peel (uncurry) layer by layer
        ▼
   layer hashes  ──  joined with |  ──▶  layered puzzle fingerprint
        │
        │  look up each layer in catalog/puzzles/
        ▼
   1. values from the layers          → status: recognized
   2. a person checks them            → status: verified
   3. hints where the layers say little (never saved)
```

## Puzzle recognition: the whole flow

From the source code of the projects to the label on a screen. Each box says who runs it and
when; the sections below explain the values (steps 1 to 4).

```
 catalog/puzzles/*.json  (+ catalog/overrides/)
 ┌──────────────────────────────────────────────────────────────────────────┐
 │ 1. BUILD THE CATALOG            by hand, when a source has new code       │
 │    PUZZLECATALOGiller.py: every build of every source, by puzzle hash     │
 └──────────────────────────────────────────────────────────────────────────┘
        │  the catalog says which layers are known
        ▼
 ┌──────────────────────────────────────────────────────────────────────────┐
 │ 2. SCAN THE CHAIN               always: full scan, live scanner, mempool  │
 │    each spend: its puzzle peeled into the layer tree (puzzle_layers)      │
 │    → the layered puzzle fingerprint; one row per fingerprint in           │
 │    db/DBiller_puzzles.db: spends, first and last seen, an example         │
 └──────────────────────────────────────────────────────────────────────────┘
        │  the catalog or the unroll changed: the rows already saved
        │  still have the fingerprints of the old catalog
        ▼
 ┌──────────────────────────────────────────────────────────────────────────┐
 │ 3. REFINGERPRINT                the service, when the catalog changed     │
 │    every row's fingerprint computed again from its example; the rows      │
 │    that now get the same fingerprint are merged (one puzzle, one row)     │
 └──────────────────────────────────────────────────────────────────────────┘
        │
        ▼
 ┌──────────────────────────────────────────────────────────────────────────┐
 │ 4. TREE INDEX                   the service, right after 3, or when new   │
 │                                 puzzles have unknown mods                 │
 │    the tree of each puzzle, the unknown mods and the catalog puzzles      │
 │    whose code they share, the known tree nearest to each unknown one      │
 └──────────────────────────────────────────────────────────────────────────┘
        │
        ▼
 ┌──────────────────────────────────────────────────────────────────────────┐
 │ 5. CLASSIFY AND NAME            when a screen shows a puzzle (not saved)  │
 │    the layers' catalog fields + the overrides → family, puzzle type,      │
 │    custody, project → the label, with (auto) or (guess)                   │
 └──────────────────────────────────────────────────────────────────────────┘
        │
        ▼
 ┌──────────────────────────────────────────────────────────────────────────┐
 │ 6. A PERSON OR LLM CHECKS       by hand: the overrides, `checked`         │
 │    → status verified, no tag                                              │
 └──────────────────────────────────────────────────────────────────────────┘
```

Step 3 waits while a scanner would write the old fingerprints back: while a full scan runs,
or while the live scanner (in roto or in the service) still has the catalog it started with.
Restart roto or the service after a new catalog and it goes on by itself. The spend bundle
DB keeps its own copy of the fingerprints (one per saved spend): the service computes them
again too (`sb_refingerprint`, [Data and storage](data.md)). Where the code
is: [Puzzle recognition](../resources/puzzles/README.md), "Unrolling a puzzle into layers"
(2, 3) and "Trees" (4).

## Step 1: the catalog of known layers

`catalog/puzzles/` (one file per project) holds every known program, compiled from its public source (Chia's
puzzles, TibetSwap, warp, Circuit DAO, ...). A few of them carry a hand-set field that says what that
layer means:

- the CAT and singleton layers have a **family**;
- the purpose layers (NFT state, DID, pool, ...) and the launchers have a **puzzle type**;
- the "pay to" puzzles at the center have a **custody** (the standard transaction: KEY;
  settlement payments: OFFER);
- the layers that wrap an inner puzzle say which argument it is (`inner_arg`), so the walk
  can go in.

A **DataLayer store** has the layers of an NFT with no owner layer, so its fingerprint does not tell them
apart: the code reads the metadata updater inside the NFT state layer of the coin's own puzzle (the
**DataLayer rule**, `PUZ.is_datalayer_store`, the test chia uses). Where only the fingerprint is known (the
puzzles screens, the patterns of the spend bundles) its name is `DataLayer store / NFT`.

The **asset**, the **vault rule** and **held by** are not puzzle overrides: the code reads them from
the mod hashes of a few layers, fixed facts of puzzles deployed on chain (`PUZZLEtiller`:
`CAT_V1_MOD_HASH`, `CAT_V2_MOD_HASH`, `REVOCATION_LAYER_MOD_HASH`, the `MIPS_*` hashes of the
vault's custody).

If a layer is not in the catalog, the fingerprint is **unknown** and that layer shows as
`?abcd1234` (the start of its hash).

## Step 2: values from the layers (recognized)

When every layer is known, the values come from the layers alone, with no person involved:

- **family**: from the outer layer; a known outer layer without a family means a plain XCH
  coin; an outer layer not in the catalog gives UNKNOWN;
- **asset**: from the outer layer: `cat_v1` CAT1, `cat_v2` CAT2, `cat_v2` around the
  revocation layer rCAT; a coin with no family layer XCH; a singleton none;
- **puzzle type**: the outermost purpose layer inside the family layer; else **the vault
  rule**: a singleton whose inner puzzle starts with the MIPS layers (`index_wrapper`,
  `delegated_puzzle_feeder`) is a VAULT, whatever its members; else, for a coin someone holds
  (custody KEY, KEYS, OFFER, SINGLETON, ANYONE, or HIDDEN: someone holds it, its inner puzzle
  is only a hash), its asset (origin `held`), and SINGLETON for a singleton with no purpose;
- **held by**: VAULT when the innermost layers are the vault's MIPS custody around
  `singleton_member` (`index_wrapper | delegated_puzzle_feeder | singleton_member`), wherever
  they are: XCH, a CAT, an NFT inside its NFT layers. It assumes that singleton is a vault (its
  launcher id is not followed). The vault itself ends with its members (`1_of_n`, `m_of_n`),
  so it is not held by itself;
- **custody**: walk from the outside in, through each layer's inner puzzle, to the center; the
  center's custody, else CONTRACT. If the inner puzzle is only a hash (revealed only when
  spent), HIDDEN. If it is a quoted list of conditions (a CAT melt, an NFT spent by a quoted
  program), ANYONE: the layer records it as `quoted_conditions`, the same as a whole puzzle
  made only of conditions. If the center is not in the catalog, its custody is **inferred**
  from its code (origin `inferred`): the ways to spend it, and what each one needs (a
  signature, a singleton, another coin, nothing). This part is still being explored;
- **project**: the project of the layers, an app before a framework before chia itself. A
  layer's project is the one of the source that names it in the catalog (`name_priority`, then
  the source where it appeared first), not the sources that copied it: CAT v2 is chia's, also
  built by `crypto_utils` and `wallet_lib`.

Each value keeps **where it came from** (`layer 2`, `walk`, `held`, ...), so a person can see why.
A combination is then **recognized**: probably right, but nobody checked it.

## Step 3: a person checks (verified)

A person confirms or corrects the values and writes the name, in rototiller (the puzzle detail
screen) or on the **review page**, a local HTML page with one row per variant group (the
fingerprints that differ only in an unknown layer seen once, written `*`):

```
export.py      db/DBiller_puzzles.db  ─▶  db/puzzles/chain_scan/all_puzzles.json (+ .md)
behaviour.py   the node's blocks      ─▶  db/puzzles/chain_scan/behaviour.json     (the hints, step 4)
review/build.py both                  ─▶  db/puzzles/chain_scan/review/layered-names-review.html
  … open the page, set values, OK / Research / Skip, Export ─▶  review/verdicts/*.json
apply_review.py verdicts              ─▶  catalog/overrides/layered_puzzle_overrides.json
```

A value set by hand is a **layered override** in `catalog/overrides/layered_puzzle_overrides.json`. Only a value that
differs from what the layers give is saved. The combination is then **verified**.

## The label

What the screens show for a layered puzzle (`PUZ.classification_label`). Puzzles that are the
same thing for a person can share a label; a label says what tells two puzzles apart when it
matters.

1. **A name set by a person** is the label as it is: `standard transaction`.
2. Else **what it is**: the puzzle type and the custody (`CAT2 offer`); with no type, the first
   known layer inside the family layer (`atom_announcer`); with nothing known, the family
   (`CAT`). After it, the date of an old build (one not in its file's last commit:
   `slot 2025-07-26`; when the source publishes a new build, the one that was current gets its
   date at the next catalog run) and the **subtype** a person set on a layer
   (`plot NFT contract · pool member`).
3. **The project** in front: `cni/CAT2 offer` (chia's project is labelled `cni`). Not when a
   layer is unknown: the unknown layer may be an app's.
4. **The unknown layers** after a `+`, by the start of their hash:
   `NFT offer + ?30b4e407 ?0964de17`; with nothing known, only them: `?1b08dc6c ?f992d595`.
   An unknown layer whose code is a build of a catalog puzzle is named after it with a `~`:
   `singleton + ~julia_did`. Only for the match kind **match** (not too small, not code found
   inside a much bigger puzzle) with at least half of its code found in that puzzle (share
   0.5, `PUZ.CODE_GUESS_MIN_SHARE`); the closer matches are on the TREE page and in the unknown
   puzzle mods view. A compiled mod is two layers (the mod and its body): its body takes the
   same name right after it, so it shows once (`~prelauncher`). The guesses come from the code
   index of the puzzles DB (`tree_index`), loaded again when it is made again.
5. **A trust tag**: `(auto)` when every layer is known and nobody checked it (recognized);
   `(guess)` when the label shows a custody inferred from the code of an unknown puzzle or a
   layer named by its code (`~`); none for a verified puzzle, nor for unknown layers with
   nothing guessed (their `?hash` says it).

The custody needs an example of the puzzle: when a caller has none, the catalog's example is
used, so a puzzle has the same label everywhere. `resources/puzzles/chain_scan/name_check.py`
checks a change of these rules on a copy of the puzzles DB: the labels shared, the puzzles with
no label, and against a saved run the labels that changed and the merges (puzzles with
different labels before and one now).

## Step 4: hints where the layers say little

The layers cannot tell everything: 1,123 of the 1,239 fingerprints seen on the whole chain have
an unknown layer (2026-11-17), and some custodies stay CONTRACT, HIDDEN or UNKNOWN. Hints help a person decide. A hint
is **only shown**, never saved as a value or a name; the inferred custody is the one guess a
label shows, with the `(guess)` trust tag (see "The label").

### Spend output: the behaviour hint (done)

`chain_scan/behaviour.py` runs spends of every fingerprint with their real on-chain solution and
looks at what comes out: the **conditions** (sign this, create that coin, assert that
announcement, ...) and the coins created. Four steps:

1. **Remove the layer's own conditions.** A family layer adds the same conditions to every
   spend: the CAT layer its ring of announcements, the singleton layer its lineage checks. They
   are measured on the chain, not written by hand, and removed. What is left is the custody
   and the action.
2. **A custody class per spend**, from what is left:

   | Class | The spend | Usually means |
   | --- | --- | --- |
   | signed | needs a signature (an `AGG_SIG`) | KEY |
   | by message | receives a message from another coin | SINGLETON (or a vault) |
   | sends messages | sends messages to other coins | KEYS (a vault) |
   | by announcement | asserts another coin's announcement | SINGLETON |
   | open | no signature, asserts nothing | OFFER or ANYONE |

   A fingerprint gets the class of 80% of its spends, else **mixed**.
3. **Behaves like**: the known puzzles whose spends output the most alike.
4. **Template**: all the spends of a puzzle merged into one description. One spend often does
   several things at once (pay, send the change back, pay a fee), and different spends of the
   same puzzle do different things, so a puzzle has many sets of conditions (its **solution
   fingerprints**). The template splits the spends into **modes** by their class, then gives
   each mode a **core** (the kinds output by 95% of its spends: what it always does) and
   **optional** kinds with their share (what the user chose):

   ```
   plot NFT     by announcement 84%: ASSERT_COIN_ANN + ASSERT_MY_COIN_ID + CREATE_COIN x2 + CREATE_PUZ_ANN
                signed 16%:          AGG_SIG_ME + ASSERT_HEIGHT_REL + ASSERT_MY_COIN_ID + CREATE_COIN
   XCH offer    open 83%:            CREATE_COIN x1-15 + CREATE_PUZ_ANN x1-15
                nothing 17%:         outputs no condition
   standard     signed 100%:         AGG_SIG_ME [ASSERT_COIN_ANN 54%] [CREATE_COIN x1-1802 47%] [RESERVE_FEE 35%] ...
   ```

   Modes, not one core: a plot NFT either claims its rewards (signed) or does its other action,
   it never does both. Counts are ranges (`x1-15`), so they do not split a template. Modes under
   1% of the spends and optional kinds under 1% are only counted as rare. Puzzles whose modes of
   10% or more have the same cores have the **same template**: the XCH offer and the CAT offer,
   or a family of unknown puzzles that the layers split into many fingerprints.

On the review page this shows as a line under the fields: the class, a **custody hint** when
the layers give no custody, the known puzzles it behaves like, how many other puzzles have the
same template, the template (a line per mode), and a warning when the class disagrees with the
catalog. In rototiller the same hint is on the puzzle
detail screen, and the all puzzles view has a `spend output` filter (e.g. every unknown
puzzle that is "open"). Both read `db/puzzles/chain_scan/behaviour.json`: run `behaviour.py` again to
update it, rototiller reloads it.

How good it is (measured on 2026-11-09, 121,098 spends run, 1,227 fingerprints):

- the class fits the catalog custody for 37 of 40 known fingerprints whose custody the
  conditions can tell (KEY, KEYS, SINGLETON, OFFER, ANYONE); the 3 others are vaults, "mixed";
- no known fingerprint disagrees with the catalog;
- "behaves like" gives the right custody for 42 of 54 known puzzles, but often not the puzzle
  type: an XCH offer and a CAT offer behave alike, as they should;
- templates: the 198 fingerprints with 5 runs or more have 113 different templates, 37 of them
  with 2 modes or more;
- most unknown puzzles were spent only once or twice, ever: their hint rests on 1 or 2 spends,
  and the page says how many.

### Shared code (being explored)

Two builds of the same source share most of their code, so an unknown puzzle mod can be matched
to the catalog puzzle it contains: the **code match** of the tree system (`72% slot_machine:
slot`, the percentage is its jaccard), shown in the unknown puzzle mods view and on the TREE page of a puzzle. See
[Puzzle recognition](../resources/puzzles/README.md), "Trees", and the [Glossary](glossary.md).

### Comparing the strategies (being explored)

The unknown puzzle mods view has three parts. At the top the **time window** (only the mods
spent in it: their last spend in the window), **curried values** (the mods with values curried in
too) and a **search:**. In the middle, a
table of what every way of recognizing the mod selected below says (`SCAN.unknown_mod_views`),
labelled `the guesses about ?<mod>` (the label style of the live log, ui-rules 2), one row per
**strategy**, its **guess** and **why**:

- **code guess**: the catalog puzzle it is a build of (the `~name` of the labels), from the code
  match, and its closest code match;
- **recognizer**: the custody inferred from its code (`RECOGNIZEtiller`, static, as the walk runs
  it), with its rule, and a `└ why` row for each of its reasons;
- **spend output**: the class of what its spends output, and the custodies it fits;
- **the analysts**: one row per file of `resources/puzzles/guesses/`, `analyst <id>` (an agent's answers,
  `guess.py`): its custody, `?` after it when the analyst was not sure, its note.

Below, the mods, one row each: what was measured (layered puzzles, spends, bytes, first seen, last
spend, hash), then, past the right edge, what the strategies say (closest, also close, code guess,
recognizer and its rule, spend output, the analysts' custodies). They are there for the search, which also finds
the analysts' notes and the recognizer's reasons: `royalty`, `opus key`, `contract?`.
The STRATEGIES page of a mod has the same rows as the middle table, and under them a table of
how each strategy works: what it reads, how it decides, what it guesses.

The **name the unknown** screen (puzzles menu) has a tab for each kind of unknown: **puzzles**
(the custody of the unknown puzzle mods), **TAILs** (the issuance of the TAIL mods of the TAIL
scan that are not in the catalog nor in `tail_overrides.json`) and **actions** (the unknown
actions, below). In the first two:

- the analysts' guess files of that kind, a row each: the analyst, its model, how many guesses
  and how many sure, the custodies (or issuances) it guessed, the packs it answered, its last
  guess, the file. An analyst writes its guess file itself, one per pack, in
  `resources/puzzles/guesses/`: `<analyst id>_<pack>.json`, a copy of the pack's `answers.json`
  with its `pack` field (which pack it answers), and checks it with `guess.py check <file>`
  (a pack copied outside roto: the file one level above the pack's folder, never in it, so the
  next model run on that folder finds no trace of it; a person moves it to `guesses/`);
  there is no import. A guess still `null` (its custody, its issuance) is not answered yet and
  not counted. The files of the import before it (`<model>_<puzzles|tails>_<day>.json`) and the
  older ones (one per analyst, both kinds) are read too;
- **create a pack of unknown puzzles** (or TAILs): only those no analyst guessed yet (on
  by default; off: all of them) and create pack (`guess.py pack [--tails] [--new]`, in its own
  process). What a job does is said on the panel of the buttons, beside them: creating, ready, or
  failed with the line that says why (the whole output in `logs/debug.log`). Each tab has its own
  job and its own messages: a pack of puzzles is never said on the TAILs tab. A pack is a folder of
  `resources/puzzles/guesses/packs/`, named after what it holds and the day,
  `<puzzles|tails>_<day>` (`_2`, `_3` for another one of the same kind that day):
  `INSTRUCTIONS.md` has all an analyst needs (the steps, the rules, the values and the fields),
  `answers.json` the guess file to copy and fill (every mod, its fields null), `schema.json` its
  schema, then a sheet for every 10 puzzle mods (20 TAIL mods). A puzzle mod's block has what its
  spends output (`behaviour.json`, with the known puzzles that output alike) and an example spend
  read from the node DB: its solution, its conditions with their values, the catalog puzzles found
  in the solution and the curried puzzles in it that are not in the catalog;
- **known-unknown packs**: the packs of the tab, the newest first (a pack being created
  shows once it is ready, then is selected), their status from the analysts' guess files (`not
  analysed` in gray: no guess of it yet; `in progress` in yellow: guesses of some of its mods;
  `analysed`: an analyst answered all of it), their analysts with how many of its mods each
  answered (`opus-5-5-high 387/387`), read again when the view opens or comes back, every 10 s,
  after a job and with `r`, so a guess file shows while the analyst writes it, and their prompt
  for an analyst, an LLM (`Read <pack>/INSTRUCTIONS.md and follow it.`; `y` copies a cell).

The **spend paths** tab lists the **unknown spend paths** ([glossary.md](glossary.md)): the spends of the
puzzles split by their solutions whose spend path has no name. Their number comes from the puzzles
DB; what they did is read from the node DB when the tab opens, in worker processes, from up to 40
blocks for each puzzle and spend path (half the newest, half over its history). The spends that output
the same kinds of conditions, without `REMARK` and the checks of the coin itself, are one row:
`in sample` says how many of the spends looked at are in it. Enter opens the block of the row's newest
spend, with its coin selected.
Under it, how many old spends the service has read so far: until it ends there can be more rows. `r`
reads all again; opening the tab again reads only what is new or grew by a fifth. There are no packs
for them yet: a name goes by hand in `spend_path_overrides.json`.

The unknown tails tab of the tails screen shows the analysts' guesses beside each TAIL mod:
guessed name and guessed issuance (`?` when not sure, `/` between analysts that differ).
Enter on an unknown TAIL opens its CATs with, above them, the table of all the guesses of its
mod, one row per analyst (name, issuance, sure, date, pack, note): to compare them. Enter on a
guess shows its whole note in a pop-up (↑↓ the next guess, enter or esc closes it).
A TAIL guess is never applied: a person (or an AI, with `by`) writes what they decide in
`tail_overrides.json`.

## How much to trust each answer

| Source | Status | Trust |
| --- | --- | --- |
| a person set or approved it | verified | sure |
| every layer is known, values from the layers | recognized | probably right, not checked |
| a layer is unknown | unknown | only what the known layers say |
| spend output, shared code, ... | (hints) | a guess to help a person; never saved |

The code decides only from hashes and ids, never from names or labels, so renaming a value or a
puzzle changes nothing in how coins are classified.

## Words

The words of this page (layer, layered puzzle fingerprint, variant group, solution fingerprint,
template, stamp, status, override) and the others are in the [Glossary](glossary.md).
