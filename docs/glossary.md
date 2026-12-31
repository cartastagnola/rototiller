# Glossary

The words we use for puzzles, in the code, the screens and the docs. When a new word is named,
or one changes meaning, update it here (see `AGENTS.md`). When the code still uses an older
name, the entry says so.

## Puzzles and their parts

- **puzzle mod**: the reusable code of a contract, before any values are curried in. The
  singleton top layer, the NFT ownership layer or `slot_machine: action` are puzzle mods. The
  same puzzle mod is in many coins, each with its own curried values. Not a bare "mod".
  Table `puzzle_mods` of the cache DB.
  - **catalog puzzle**: a puzzle mod that is in our catalog (`catalog/puzzles/`, one file per project, loaded as
    `CONF.KNOWN_PUZZLES`), with a name and its source code. The code still calls them "known
    puzzles": the catalog has not been renamed yet.
  - **lineage**: one puzzle file of a source followed through the history of its repo, renames
    included. Its builds share one catalog name, from its newest path. Not the **singleton
    lineage** (below), the coins of one singleton.
  - **short name**: the end of a catalog name, what the screens show: the file stem
    (`genesis-by-coin-id-with-0`), field `short_name`. The catalog name is
    `--<project tag>-<folders>-<short name>`; the **folders** (field `folders`) are the
    subfolders of the file in its source.
  - **build**: one version of a lineage, a puzzle hash: the catalog has every build of every
    lineage (field `build`: date, commit, number). The **current build** is the one in the
    lineage's last commit; the screens show an old build with its date, `slot (2025-07-26)`.
  - **unknown puzzle mod**: a puzzle mod the scan found on chain that is not in the catalog
    (table `unknown_mods` of the puzzles DB; the view `unknown puzzle mods`). On the screens it shows as
    `?` and the first 8 characters of its hash, e.g. `?58006121`.
- **curried**: values put into a puzzle mod to make one coin's puzzle (`(mod, args)`). A
  puzzle mod curried again with more values is written `+` in front of it.
- **layer**: one program of the onion, with or without data curried in (the identity puzzle
  inside a CAT is a layer too).
- **layered puzzle**: the whole puzzle of a coin, as a stack of puzzle mods, one inside
  another. For example, singleton → NFT state → NFT ownership → standard transaction. These
  are the rows of the current system (`full_scan`, the all puzzles view).
- **layered puzzle fingerprint**: the hashes of the layers of a layered puzzle joined by `|`.
  Not "key", and not a bare "puzzle fingerprint". Two coins with the same layers have the
  same fingerprint.
- **spend paths**: the spends of one layered puzzle split by what their solutions say, in square brackets:
  the **solution actions** of the spend (including any **revealed puzzle** of a `1_of_n`, `m_of_n` or
  `revocation` layer, composed together when a puzzle has both). This is the name used across the UI
  (`all puzzles`, `puzzle detail`, `name the unknown`, and the `spend paths` column/filter of spend bundles).
  A spend with more than one action
  counts once, under all of them: `[collect fees + swap]`. When a puzzle with solution-action rules has
  no explicit match and its solution holds a known catalog puzzle (at least 32 bytes, excluding
  `ignored_solution_puzzles`), it shows as `[<short_name> (auto)]`. `[no known action]`: no rule matches.
  `[unreadable]`: a solution could not be parsed or failed verification. `not yet scanned` (on the
  `spend paths` page): spends from blocks not yet backfilled into `puzzle_reveals_blocks`.

## The classification

- **family**: how the coin lives, its coin type, from its outer layer: XCH (a plain coin), CAT,
  SINGLETON, UNKNOWN (the outer layer is not in the catalog). Never the project. A contract that
  keeps its own lineage is SINGLETON too.
- **asset**: the token a coin carries, from the mod hash of its outer layer: XCH, CAT1, CAT2,
  rCAT (a revocable CAT); none for a singleton. Set by the code only (list `assets` of the
  **taxonomy**, its labels).
- **puzzle type**: what the coin is: NFT, DID, plot NFT, vault, liquidity pool, launcher; with
  none, its asset (a singleton with no purpose: singleton). Not "kind": the screens say puzzle
  type (the block view tab is PUZZLE TYPES).
  - **singleton lineage**: the coins of one singleton, from its launcher coin to its current
    coin (each the child with an odd amount of the one before). The LINEAGE tab of the address
    viewer; "lineage" alone there, where no puzzle file is meant.
  - **launcher id**: the coin id of the launcher coin of a singleton, its id for life. An
    **NFT id** (`nft1…`) and a **DID id** (`did:chia:1…`) are the launcher id in bech32m.
  - **vault rule**: a singleton whose inner puzzle starts with the MIPS layers
    (`index_wrapper`, `delegated_puzzle_feeder`) is a vault, whatever its members.
- **custody**: what a spend needs: KEY (a signature), KEYS (several), SINGLETON (a singleton's
  approval), OFFER, ANYONE, CONTRACT, HIDDEN (the inner puzzle is only a hash), UNKNOWN. How a
  coin is spent, not who owns it (see **held by**).
- **held by**: who owns a coin, when its layers show it: VAULT (the vault's MIPS custody around
  `singleton_member`: XCH, a CAT, an NFT of a vault), POOL (a plot NFT's pool contract,
  `p2_singleton_or_delayed_puzhash`: the pool rewards, claimed by the plot NFT singleton or by
  its owner after a delay); none otherwise. The address viewer shows it in a box: `in vault`,
  `pool contract`. Set by the code only (list
  `holders` of the **taxonomy**). Not "owner": an NFT has its own owner field. "Held by a
  key" and "held by a contract" below say it in words for custody KEY and CONTRACT, where how
  it is spent and who owns it are the same: the value is set only where they differ.
  - **held by a key**: custody KEY. An ordinary wallet coin: spending it needs a signature from
    one public key, which the standard puzzle checks. "XCH held by a key" is plain XCH in a wallet
    (the standard transaction); "CAT held by a key" is a token in a wallet (the CAT standard
    transaction).
  - **held by a contract**: no key owns the coin; the contract's own rules spend it (a Forge
    reserve, a Circuit vault). Its solution says what the spend does (see **solution action**).
- **project**: who wrote it: chia, TibetSwap, warp, Circuit DAO, slot machine, solslot.
  - **source**: one entry of `resources/puzzles/puzzle_sources.json`, a folder of a repo the
    builder reads (`cni`, `chia_blockchain`, `slot_machine_rue`), or the source of a hardcoded
    puzzle (`clvm`, `sdk`). A source is its own project unless a project of the
    **taxonomy** groups it with others (`cni` and `chia_blockchain` are `chia`).
  - **project tag**: the source at the start of a catalog puzzle's name:
    `--slot_machine-singleton-slot` has the project tag `slot_machine`. The screens write a
    catalog puzzle as `<project tag>: <name>`, e.g. `slot_machine: slot`, because many short
    names are used by more than one project.
  - **puzzle tag**: a value of the `tags` list of a **layered override** entry.
    Not the project tag. Never write a bare "tag".
- **status** of a layered puzzle (`TYPES.PuzzleStatus`):
  - **unknown**: a layer is not in the catalog;
  - **recognized**: every layer is in the catalog, and the classification comes from the
    layers (nobody checked it);
  - **verified**: a person saved the combination in the **layered overrides** (named it
    in roto, or approved it on the review page) and is sure of its values.
- **inferred** (origin of a custody): read from the code of a puzzle that is not in the
  catalog (`RECOGNIZEtiller.infer_custody`): its spend paths, and what each one needs. Not
  "recognized", which is a status (every layer in the catalog).
- **overrides** (`resources/puzzles/catalog/overrides/`): every value a person decides, none
  computed by the code (an AI can write one too, until a person checks it). Next to
  `catalog/puzzles/`, which the builder makes and nobody edits; the builder never writes the
  overrides. Each entry says who wrote it (`by`: a person, an AI's model id, or `unknown`) and,
  once a person confirmed it, when (`checked`). One file each, named `<subject>_overrides.json`:
  - **puzzle overrides** (`puzzle_overrides.json`): the fields set on a catalog puzzle
    (`family`, `puzzle_type`, `custody`, `issuance`, `project`, `inner_arg`, `subtype`, `reveals`), by
    lineage (the catalog name: every build) and by puzzle hash (one build).
  - **layered overrides** (`layered_puzzle_overrides.json`): the name of a layered puzzle and
    the values that win over what its layers give (family, puzzle type, custody, ...). An
    "override" alone in the code (`overrides=`) is a layered override.
  - **taxonomy** (`taxonomy_overrides.json`): the values each classification field can take, id
    → label and description: `families`, `types`, `custodies`, `assets`, `holders`,
    `issuances`, `projects` (with the sources each one groups) and `project_roles`. The code
    decides from the ids only (some of them it sets itself, like `CAT2`); a label can be
    renamed freely. Not "puzzle types": the puzzle types are one list of it.
  - the solution actions and revealed puzzle rules (`spend_path_overrides.json`), and the
    pattern names (`spend_bundle_overrides.json`): see **solution action** and **pattern name**.
- **label** (of a layered puzzle): what the screens show for it: its name set by a person, or
  made from its classification, `cni/CAT2 offer (auto)` (see `docs/classification.md`, "The
  label"). Several puzzles can share a label.
- **trust tag**: the end of a label that says how sure it is: `(auto)` (recognized, nobody
  checked it) or `(guess)` (it shows a custody inferred from code, or an unknown layer named by
  its code match); none for a verified puzzle.
- **code guess** (`~name` in a label, `PUZ.CODE_GUESSES`): an unknown puzzle mod named after the
  catalog puzzle of its code match, when the match kind is match and the share 0.5 or more.
- **auto name** (`PUZ.auto_label`): the label a layered puzzle gets from its layers alone,
  without the name and the overrides a person saved.
- **strategy** (of recognition): one way of saying what an unknown puzzle mod is: the code
  guess, the **recognizer** (the custody inferred from its code, `RECOGNIZEtiller`), the
  spend output, an analyst's guess. The unknown puzzle mods view compares them.
- **spend output** (the behaviour hint, `chain_scan/behaviour.json`): what the spends of a
  layered puzzle output when they are run again with their on-chain solution, as a class of
  conditions (signed, by message, sends messages, by announcement, open, mixed) and the custodies
  it fits. What a puzzle did, not what its code allows. The screens call it spend output; the
  files and the code keep the name behaviour.
- **analyst**: who answered a guess pack about the unknown mods (an agent run, or a person); its
  guesses are in `resources/puzzles/guesses/`, a file per analyst and pack that it writes
  itself (`<analyst id>_<pack>.json`, its `pack` field naming the pack; older files are a file
  per model, kind and day of import): a custody per mod, sure or not, and a note; for the
  unknown TAILs (its `tails`), an issuance, a name and a project per TAIL mod. A hint, never
  applied on its own. Formerly reader: the code and the files keep that name (`reader_files`,
  the `reader` block of an answers file).
- **pack** (known-unknown pack, guess pack): a folder of unknowns for an analyst
  (`resources/puzzles/guesses/packs/<pack>/`, `<puzzles|tails>_<day>`, then `_2`, `_3`, when
  the name the unknown screen makes it): `INSTRUCTIONS.md` (all the analyst needs; the prompt
  is to read it), the sheets (`sheet_N.md`, 10 puzzle mods or 20 TAIL mods each) and
  `answers.json`, the guess file the analyst copies to `guesses/<analyst id>_<pack>.json` and
  fills. Made by `guess.py pack`, or the name the unknown screen; nothing is imported. A **TAIL
  pack** (`guess.py pack --tails`, the TAILs tab) has the unknown TAIL mods in place of the puzzle
  mods. Known unknowns: their analysts' answers are guesses, so they stay unknown until a person
  decides (an override).
- **subtype** (puzzle override of a catalog puzzle): a word shown after a label to tell apart puzzles
  of the same type and custody, `plot NFT contract · pool member`.
- **variant group**: layered puzzle fingerprints that differ only in an unknown layer seen
  once (written `*`).

## CATs and their TAILs

Being explored (the TAIL scan): these words can still change.

- **TAIL**: the program a CAT runs to mint or melt (Token and Asset Issuance Limitations). Its
  tree hash is the **asset id**, curried in the CAT layer; the TAIL itself shows on chain only
  when a spend runs it. Written in capitals.
  - **TAIL run**: a CAT spend whose inner puzzle outputs `(51 () -113 tail_reveal solution)`:
    the CAT layer runs the TAIL (the first mint, a later mint or a melt). Table `tail_runs` of
    the TAIL DB. The column "TAIL runs" counts them.
  - **eve spend**: the first spend of a CAT's lineage, whose parent is no CAT (its lineage
    proof is `()`): it must run the TAIL. A mint is an eve spend; a melt is a TAIL run with
    `extra_delta` not 0.
  - **TAIL kind**: the TAILs that share their mod (`genesis_by_coin_id`, `TibetSwap/liquidity_tail`),
    a row of the TAILS tab and of puzzles → tails (its two tabs). An **unknown CAT** is a CAT the
    TAIL scan found that has no name in the name sources (CATs → all CATs, UNKNOWN). A **known tail** has its mod in the catalog,
    an **unknown tail** not. Not "TAIL family": family is the coin type.
  - **issuance**: who can mint and melt the CATs of a TAIL kind: single mint, key, singleton,
    genesis or singleton, contract, unknown. A puzzle override of the TAIL mod (`issuance`,
    list `issuances` of the taxonomy), or the TAIL override of a mod not in the catalog.
  - **TAIL override**: a name, an issuance and a project set on a TAIL mod that is not in the
    catalog, keyed by its TAIL mod (`catalog/overrides/tail_overrides.json`). Its name shows with
    `~` in front (`~multi_mint`): decided by a person or an AI, not read from code. The kind stays
    an unknown tail (its mod is not in the catalog).
  - **new CAT**: a CAT whose first TAIL run is in the last day or week (services, CATS): the TAIL
    scan finds it in the block that mints it, before any token list names it.
- **revocable CAT**: a CAT whose inner puzzle is wrapped in the revocation layer, curried with
  a hidden puzzle hash: the issuer can spend it with the hidden puzzle (revoke it). The TAIL
  knows nothing of it: the same asset id can have plain and revocable coins.

## DataLayer

- **store** (DataLayer store): a singleton that keeps the root hash of a set of data; the data itself is
  not on chain. Each change of the data is an update: a spend of the singleton.
  - **store id**: the launcher id of the store's singleton, its id for life. The coins of the store and its
    mirrors are hinted with it.
  - **root hash**: the hash of all the data of the store after an update.
  - **mirror**: a coin that says at which urls the data of a store can be downloaded. Anyone can make one
    for any store, so it does not say who owns the store. Its puzzle is `p2_parent` (the coin that
    created it can spend it), the same for every mirror: they all have one puzzle hash.
  - **DataLayer rule**: a singleton around the NFT state layer is a store when its metadata updater lets the
    owner write any root, else an NFT. Only the coin's own puzzle tells, not its fingerprint.
  - **store source**: the page a store's name was read from, with the day
    (`resources/datalayer/store_sources.json`). Not a catalog **source** (a folder of a repo).

## Spends

- **solution fingerprint**: what one spend of a puzzle outputs: its conditions by kind.
- **template**: all the solution fingerprints of a puzzle merged: modes, each with a core and
  optional kinds.
- **stamp**: the conditions a family layer adds to every spend.
- **pattern** (of a spend bundle): the names of the puzzles it spends (their labels without the
  `(auto)` trust tag), sorted, joined by `&`, a name spent more than once with `xN` (the count
  varies: fee and change coins), e.g. `CAT2 standard transaction & standard transaction xN`
  (`SCAN.bundle_pattern`). The mempool table shows each bundle's real counts (`standard
  transaction x12`); the spend bundles view stores the pattern without them (`SCAN.pattern_key`)
  and shows the number of spends beside it. It groups the bundles that spend the same puzzles;
  it is not the name of what they do: that is its pattern name, when it has one. A fee spend is
  `standard transaction / fee`. The spend bundles view adds ` · ` and the solution actions of the
  bundles (`Forge campaign + fee · post root`), so one pattern is a group per set of actions; a
  puzzle's name never carries its action. Being explored.
- **fee spend**: the standard transaction that pays a bundle's fee. The fee is what the whole
  bundle spends and does not create again (no coin receives it, the farmer of the block takes it),
  so it is read from the bundle: a bundle with a fee, other puzzles and one standard transaction
  has that one as its fee spend (`SCAN.mark_fee_spend`). With more standard transactions it is not
  told which one pays.
- **pattern name**: the name given to a pattern for what its bundles do (`XKV8 mine` is
  `XKV8 miner`), in the `patterns` of
  `catalog/overrides/spend_bundle_overrides.json` (`SCAN.pattern_names`). The screens show it in
  place of the pattern. It is given once, to the pattern without its fee spend: with one, the code
  adds ` + fee` (`XKV8 miner + fee`). A name given to the pattern with its fee spend is shown as
  it is (none today). A name can hold `xN` (`pool reward claim xN`: several claims in one bundle;
  `CAT transaction xN`: several CAT coins spent);
  the mempool table shows the real count (`pool reward claim x3`).
- **solution action**: what one spend does when its solution chooses it among the things its
  puzzle can do (a Forge swap, a Circuit vault borrow), recognized from the hashes of its layers
  and of the solution puzzles its solution reveals (`catalog/overrides/spend_path_overrides.json`).
  Its root is the puzzle whose spend path it is, its name what the path does: `Circuit announcer` +
  `price update`; after a pattern holding the root only the name is shown.
  Only for a puzzle with more than one spend path: a puzzle that always does the same thing (the
  XKV8 mine, the Warp `locker`) is named in the layered overrides instead. A
  spend can run more than one, and the same one more than once (`add liquidity, swap x3`): under an
  action layer its solution is a list of runs (`SCAN.spend_action_times`). The solution actions of a
  bundle are those of its spends, with their times summed (`SCAN.classify_saved_bundles` stores
  both); the patterns view shows them after the pattern, without the times, the bundle view shows
  those of each spend. Not "operation" (in CLVM an
  operator). Being explored.
  - **revealed puzzle**: a subcategory of solution action: the puzzle(s) that a layer marked with
    `"reveals"` in `puzzle_overrides.json` (`1_of_n`, `m_of_n`, `revocation`) runs. The coin holds
    only a hash (or Merkle root) of its alternatives, and the solution reveals the one(s) used. It
    says how a coin was spent, not what the coin is, so it is never in the fingerprint. Its name is
    in square brackets, `[partial offer fill]`, under **spend paths**: `clawback claim` (the receiver,
    after the wait), `clawback return` (the sender takes it back), `partial offer fill`, `pot potato`,
    `timed: after a date` / `before a date` (the owner's puzzle, with a time condition), `owner's
    direct spend` (without one), `revoked: ...` / `normal: ...` (revocation layer), `quoted
    conditions`, `?` and the first 8 characters of its hash for an unknown revealed puzzle (e.g.
    `?58006121`), or `unreadable` when extraction or verification fails.
  - **unknown spend path** (called *unknown action* in code): spends of a puzzle split by its solutions whose **spend path** has no name: `no known
    action`, a revealed puzzle not in the catalog (`?58006121`) or `unreadable`. Grouped by the kinds of
    conditions the spends output (`SCAN.group_unknown_actions`): a group is probably one action. It can
    be the normal path of the puzzle.
- **solution puzzle**: a program a spend's solution reveals whole, found by its tree hash (a
  Forge action, given in the solution as a merkle leaf).
- **bundle hash/tx_id**: the id of a spend bundle (the node's `spend_bundle_name`), as the
  screens label it; not "tx id", "transaction id" or "bundle id".

## The service

Being explored: these words can still change.

- **service**: the headless process (`python -m src.LAUNCHtiller services`) that runs the live
  scanners, the mempool recorder and the chia log archive while roto is closed. Not "daemon",
  which is chia's.
- **owner** (of a job): the one process that does a live job on the DBs, by its owner lock
  (`db/runtime/<job>.lock`); the others show who it is.
- **mempool recorder**: the mempool scanner while it owns `mempool_record`: it saves every
  bundle it sees to the spend bundle DB.
- **event**: what a live scanner saw confirmed at the tip (`trade`, `tail_run`, `cat_minted`),
  a `reverted` one when a reorg took its block away, or the `reorg` itself (its fork height and
  depth); one row of `DBiller_events.db`, with an
  id that only grows.
- **event socket**: the local TCP port where the service pushes the events as JSON lines.

## Storage

Being explored: these words can still change.

- **storage**: the menu of the space roto uses (the disk use overview, the cache blockchain DB, the spend bundles DB, the Splash offers DB).
- **waste** (of a DB): the space of the file that holds no data, free pages and empty space
  inside the pages; it goes only with a compacting.
- **compact**: rewrite a DB without its waste (SQLite's VACUUM). Not "vacuum" or "shrink" in
  the screens.
- **watched bundle**: a spend bundle in a group, such as watch later (`keep`): never trimmed,
  never deleted until the user takes it out.
- **never confirmed**: a spend bundle that did not reach the chain: replaced, expired or conflict.
- **condition**: what a spend outputs when its puzzle runs with its solution, an opcode and its
  arguments (`CREATE_COIN`, `AGG_SIG_ME`, `RESERVE_FEE`); the **opcode** is its name.
- **announcement**: a condition that publishes a message for the other spends of the same block:
  a **coin announcement** is tied to the coin id of the spend that creates it, a **puzzle
  announcement** to its puzzle hash. A spend **asserts** an announcement (`ASSERT_COIN_ANNOUNCEMENT`,
  `ASSERT_PUZZLE_ANNOUNCEMENT`, by its id: the sha256 of the coin id or puzzle hash and the
  message) to be valid only together with the spend that creates it. A block is checked as a
  whole, so its spends may assert announcements of another bundle of the block; but the mempool
  checks each bundle alone and refuses one that asserts an announcement it does not create, so a
  bundle that needs one (the price of an oracle) spends its creator in the same bundle.

## Offers and Splash

- **offer**: a Chia trade offer, received from Splash as its encoded offer string. Rototiller
  stores the string and a local SHA-256 digest for deduplication; the digest is not the Chia
  offer name.
- **Splash**: the peer-to-peer network for sharing Chia offers, and its command-line node. It
  forwards incoming offers to Rototiller's local HTTP hook; Rototiller keeps the searchable
  history because Splash itself does not index offers.
- **offer status**: the state of a saved offer, checked on chain by the service when it arrives and at each block:
  **active** (it can be taken), **taking** (a bundle in the mempool takes it, not in a block yet),
  **taken** (the taker paid it: its nonce is in a spend of the block
  that spent its coins), **cancelled** (its coins were spent without it, also by another offer of
  the same coins), **closed** (a coin spent, taken or cancelled not found), **expired** (its height
  or time has passed), **unreadable** (not an offer that can be read), **unchecked** (not
  read yet). **Ended**: taken, cancelled, closed or expired.
- **partial offer**: an offer that can be taken in parts (CHIP-0052, its text starts with
  `partial1`): one asset for one other, at a fixed price, locked in a coin on chain. A **fill**
  takes a part and makes the coin again with the rest, the **amount left**; a **claw-back** is the
  maker taking back what is left. It is active until its last coin is spent: taken (a fill took all
  that was left) or cancelled (a claw-back).
- **hint**: the gray text inside an empty text field that says what it accepts (the search of the
  full node); it goes away when you go into the field.
- **asset selector**: the `asset:` field of the offers view: type a ticker, a name or an asset id
  and choose XCH or a CAT in the list under it; the view shows the offers that give or ask it.
- **keep policy**: what the daily maintenance keeps of a DB of the storage menu. The saved offers:
  everything, only the active ones, or the ended ones for a time; the spend bundles: everything,
  or the never confirmed ones or every bundle for a time. The time (**after**): 1 week, 1 month
  or 1 year.

## The tree system

How roto peels a puzzle into layers and compares unknown code with the catalog (see [The tree system](tree-system.md)).

- **tree**: a layered puzzle as the tree system sees it. Every node is a puzzle mod, and its
  children are its curried arguments that are programs, not only the inner puzzle, each with
  its position.
  - **tree fingerprint**: the tree as text, `label(position=child,...)` with hashes as labels.
    Read in order, it is the layered puzzle fingerprint.
  - **collapsed tree**: a tree where a puzzle mod curried twice or more counts as one node
    (`+?mod`). Layered puzzles that differ only in that become the same collapsed tree.
    A compiled mod counts as one node too, with its own label; the compiled mods of one body
    whose tables differ only in their atoms (data compiled in) are one node, `+` and the most
    spent of them.
  - **compiled mod**: an unknown puzzle mod that has the form of a curried one,
    `(a (q . BODY) (c (q . TABLE) 1))`, but that the compiler made: TABLE holds its functions
    and constants. The walk cuts it in two (its body is the child `m`). Told from a curried mod
    by the function rule: BODY calls a function of TABLE (`PUZ.is_compiled_mod`).
  - **known tree**: every node is a catalog puzzle.
  - **edits**: how many nodes must be added, removed or changed to turn one tree into another
    (`PUZ.tree_distance`).
  - **near**: at most 2 edits away from a known tree, with at least one layer in common. The
    closest one is the **nearest known tree**.
- **code tree** of a puzzle mod: the hashes of the subtrees of its code, exact and with the
  data atoms blanked (shapes). A subtree that many puzzle mods have (library code) weighs
  little.
- **code match**: the catalog puzzle that shares the most code with an unknown puzzle mod, by
  its code tree (`unknown_mod_matches`: the 3 best by share and the 3 best by jaccard). The
  screens show the closest first, by jaccard, with its jaccard as the percentage.
  - **share**: how much of the unknown puzzle mod's code is in the catalog puzzle, weighted.
    One way only: a small mod has a share of 100% in any bigger puzzle that holds its few
    pieces. Under 5% it is code most puzzles have: no match.
  - **jaccard**: the code the two have in common over all the code of either, weighted. It is
    low when their sizes differ, even if one is inside the other.
  - **match kind** (`PUZ.code_match_kind`), from the share, the jaccard and the number of
    subtrees of the mod; each is shown its own way:
    - **match** (`72% slot_machine: slot`): a build of it;
    - **inside** (`13% inside solslot: mint_offer_delegate`, jaccard under 0.25): the mod's
      code is found in a much bigger puzzle, usually shared helpers;
    - **same shape** (`same shape as cni: secp256k1_member`, fewer than 10 subtrees, jaccard
      0.9 or more): a small mod with the same code and other constants; it can do something
      else;
    - **too small** (fewer than 10 subtrees otherwise): too little code to tell.

## The services screen

Being explored: these words can still change.

- **services**: the screen of every job that runs beside the screens (the service's, roto's, the
  jobs in their own process), a tab each: OVERVIEW, the scanners (PUZZLES, TAILS, CATS, PRICES),
  PUZZLE INDEX, CATALOG, SPLASH, NODE SCOUT.
  Not "background" or "jobs" in the UI.
- **puzzle index**: what keeps the recognition of the puzzles up to date after a new catalog or
  new unknown mods: the fingerprints of the puzzles (`refingerprint`), the trees and code matches
  (`tree_index`), the fingerprints of the saved spend bundles (`sb_refingerprint`). Not "code
  index" in the UI (the code index is one part of it, in `PUZ.CodeIndex`).
- **puzzle cache**: the results that take seconds to compute, saved in `db/DBiller_puzzle_cache.db`:
  the classification of each puzzle seen and what each strategy says of each unknown puzzle mod,
  with a stamp of what they depend on, the disassembled text of the long codes (no stamp: the
  text of a code never changes), and exact `zstd`-compressed per-block spend series for busy puzzles
  (`spend_series`). The service keeps it full (`puzzle_cache` job); a row
  with another stamp is computed again. Not "index" (that is the puzzle index).
- **catalog state**: what the puzzle catalog needs: the sources to build again (**entry or engine
  changed**, **new commits upstream**, **never built**) and whether it is **to assemble**
  (`PUZ.check_catalog`).

## The mempool screen

Being explored: these words can still change.

- **next transaction block**: when the next block with transactions should come: the last one
  plus the average gap between the transaction blocks of the last hour before it
  (`CONF.NEXT_BLOCK_AVERAGE_WINDOW`). Its background is green while it is far, white when it
  is near (within a quarter of the gap, `CONF.NEXT_BLOCK_SOON`), orange when it is late.
- **estimated blocks**: the next blocks this node would make from the mempool, the way the node
  makes one (`SCAN.mempool_blocks`): without the transactions under the minimum fee, the others by
  **fee per virtual cost** (the fee over the cost plus a penalty per spend), a transaction that
  does not fit skipped (up to a number) and a smaller one taken. The rules are the user's node's
  (`SCAN.node_block_rules`, asked again every 10 minutes): the constants of its code, asked to its
  own python; its `config.yaml`; the block cost of its RPC. When it can not be asked (a packaged
  node), those of chia-blockchain 2.7.6 (500,000 per spend, 10 skipped, 6,000 spends). In the
  totals, the full blocks and the share of the last one. A little conservative: the node also
  compresses a block. Another farmer, with other settings, makes other blocks.
- **minimum fee** (of a block): `minimum_block_fee_per_cost` of the node's `config.yaml` (the
  node's default when it is not set: 4 mojos per cost in 2.7.6; 0 turns it off; it ends on
  2027-11-03): a transaction that pays less stays in the mempool but in no block of this node
  (**under min fee**). A node older than this rule has none.
- **fee per block**: the fee of the transactions in the estimated blocks over the estimated blocks.

## The node scout

- **node scout**: the process, run by the service while it is on, that connects to the full nodes of the network, listens, and saves which
  are up and which hear the new blocks first. It works in **rounds** (1 hour every 5).
- **look**: a short connection to an address: does it answer, its version, height and ping.
- **timing**: a connection that lasts 12 new blocks, to know the node's delay. A node is **timed** when it had one.
- **delay** of a node: how long after the first node it announces a new block: the median, each arrival less
  half of the node's ping. Not the ping: a node far from us can have the block first.
- **useful block**: a block with transactions that paid a fee. Some big farmers make empty ones: being
  near them says nothing about where the transactions go. Useful blocks decide `first` and the doors.
- **first**: the node that announced a block before the others the scout was connected to; the real first
  one can be a node it was not connected to.
- **door** of a farmer: a node that announces first 40% or more of the farmer's useful blocks (of at
  least 3) in the last 7 days: it is probably the farmer's own node, or next to it.
- **uptime** of a node: the share of the time it answered, over a day, a week and a month: each dial counts for
  the time since the one before (at most a day and a half), and the older it is the less it counts.
- **region**, **area** (of a node): where its address is: 5 regions (North America, ...), each split in areas
  (US West, Canada, ...; `SCOUT.AREAS`): countries near each other, or a part of a big one.
- **reliable** node: its uptime of the last week is 90% or more.
- **reference** (nodes): the 40 best nodes, the doors first, connected for the whole round: the
  delays of the others are measured against them.
