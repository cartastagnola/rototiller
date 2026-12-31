# Usage

Rototiller opens on an intro splash. Press `Enter` to reach the main menu. Every screen
shows its own key hints in the footer, on one line: the screen's keys first, then the keys
of every screen; `▶` at the end means more keys than fit. `?` opens the list of all of them.

## Screen map

```
intro
└── main menu
    ├── full node
    │   ├── blocks                          block explorer: node status, block band, block detail
    │   ├── mempool                         the transactions waiting in the mempool, the next block, totals table
    │   ├── spend bundles                   every saved bundle: by pattern, all of them, watch later (being explored)
    │   ├── search                          search by address, puzzle hash, coin id, NFT id or DID id
    │   │   ├── address viewer              coins of one address/puzzle hash; an NFT or DID: its current coin's
    │   │   │   └── coin record             one coin, its puzzle and its type
    │   │   └── coin record                 when the search value is a coin id
    │   ├── watchlist                       the saved addresses and coins
    │   │   ├── addresses                   saved addresses
    │   │   │   └── address viewer
    │   │   └── coins                       saved coins
    │   │       └── coin record
    │   ├── blocks and vdf chains           the blocks with their VDF chains
    │   ├── heat maps                       time heat maps: the forks of the node, the errors and the warnings of the chia log
    │   │   ├── reorgs                      the forks seen by the node
    │   │   │   ├── reorg selector          enter on a cell of a heat map (the heatmap selector): its forks
    │   │   │   │   └── live log            enter on a fork: as below
    │   │   │   └── live log                enter on a fork: the whole chia log and its archive, on its reorg (lines on white)
    │   │   └── errors and warnings         the errors and the warnings of the whole chia log (its files and roto's archive), a tab each (←→)
    │   │       └── event selector          enter on a cell (the heatmap selector, like the reorg selector): its errors or warnings; a row: an event, with the lines without a time after it (a traceback)
    │   │           └── live log            enter on an event: the whole log on it, the events of the cell on white
    │   ├── live log                        the chia log as it is written, like tail -F; enter stops it: the whole log and its archive
    │   └── node scout                      the full nodes of the network, the ones that hear the new blocks first (NODES, FARMERS, BLOCKS, MAP, NETWORK)
    ├── puzzles
    │   ├── all puzzles                     every layered puzzle seen, with its classification and auto name; under a puzzle whose solution says what is done (a 1-of-n, a pool...), its spends by it (enter: spend paths)
    │   │   └── puzzle                      one layered puzzle: structure, tree, spends, example spend; spend paths (only for those: its spends by revealed puzzle or solution actions)
    │   ├── unknown puzzle mods             puzzle mods not in the catalog, by time window; what each way of recognizing the selected one says
    │   │   └── puzzle mod                  its code beside a catalog puzzle, the layered puzzles it is in, what each strategy says
    │   ├── name the unknown                actions: the spends whose action has no name yet; puzzles, TAILs: the analysts and their guesses; create a pack of the unknowns for an LLM; how much of each pack the analysts answered
    │   ├── classification                  read only: the flow from the catalog to the label, the fields, the values of each list
    │   └── tails                           the TAIL kinds of the TAIL scan: KNOWN TAILS (their mod in the catalog), UNKNOWN TAILS (with the analysts' guessed name and issuance)
    │       └── TAIL CATs                   the CATs that use the TAIL, with their name and price; enter: the price screen; an unknown TAIL: the analysts' guesses above
    ├── CATs
    │   ├── all CATs                        KNOWN: the CATs with a name, their prices; UNKNOWN: the CATs of the TAIL scan with no name, their prices; both: their trades against other CATs; enter: the CAT view (detail, pairs); w: save to the CAT watchlist
    │   └── watchlist                       the saved CATs, their ticker and price; enter: the CAT view
    ├── offers                              the Splash offers: status, asset selector, gives/asks, price, fee, bundle; gives:/asks:/pair: filters
    ├── services                            submenu grouping every job beside the screens:
    │   ├── overview                        core background service (start / stop / restart) and status table of all jobs (enter jumps to its screen)
    │   ├── network services                tabs: SPLASH (install / start / stop / restart / uninstall) and NODE SCOUT (start / stop / restart)
    │   ├── chain scanners                  tabs: PUZZLES, TAILS, PRICES (stop / resume / rescan all)
    │   ├── catalog & index                 tabs: CATALOG (refresh / build / assemble / stop), PUZZLE INDEX (start / stop / restart), CATS (refresh)
    │   └── setup wizard                    2-page checkbox wizard (background services + optional historical chain scans); opens automatically on brand-new installs
    └── storage                             the space roto uses, and its maintenance (being explored)
        ├── disk use overview               every DB, folder, and Chia DB: free space, size, 7d growth, reclaimable space, last compacting; sort with s/S (name groups by folder); c compacts a DB
        ├── cache blockchain DB             addresses saved in the cache DB, their size and last opened; keep policy, clear except watchlist, clear the whole DB
        ├── spend bundles DB                the bundles by status, keep policy, delete now, clear except watch later, clear the whole DB
        └── Splash offers DB                the saved offers by status, keep policy, delete now, clear except watchlist, clear the whole DB
```

**services** is a submenu with a screen for each group of jobs (tabbed screens use `←`/`→` to switch
tabs, or move between buttons on a row; `↑` to the table first). Every screen uses uniform verbs
(`start` / `stop` / `restart`, `resume` / `rescan all`, `run now` / `refresh now`):

- **overview**: the background service (`start` / `stop` / `restart` when started by a roto) and
  every job in one table: the service's (its status file, written every 5 s), and this roto's (the
  address cache, the CAT names, the node's block rules, a catalog build); `Enter` opens its screen;
  where it runs (`service`, `this roto`, another roto by its pid) and its status; the first row is
  the service itself: whether it runs, its pid, who started it.
- **PUZZLES**, **PRICES**, **TAILS**: the chain scanners: a table of how much of the chain each
  has read, its live scanner and its full scan, the buttons start, stop and resume under it, and
  its own table (the singletons with an offer, the TAIL kinds) when there is room.
- **CATS**: the new CATs and their names. The TAIL scan finds every CAT in the block that mints
  it (its eve spend runs its TAIL); the names come from the token lists (Dexie, Spacescan),
  asked again after an hour. Its table: the CATs on chain, how many have a name, the new ones of
  the last day and week, each name source (how many CATs, when it was asked, its last error);
  `check names` asks the sources now. Under it, every CAT the newest first: its first TAIL run,
  asset id, name, TAIL and issuance.
- **PUZZLE INDEX**: what keeps the recognition up to date after a new catalog or new unknown
  mods: the fingerprints of the puzzles, the trees and code matches, the fingerprints of the saved
  spend bundles; each with its state (up to date, or to make again and why). The service makes
  them again by itself.
- **CATALOG**: the state of the puzzle catalog: the sources to build again (entry or engine
  changed, new commits in their repo) and whether it is to assemble. The service checks it every
  10 minutes, and the source repos once a day; it never builds. `check now` checks the repos
  too; `build N sources` (after a banner) builds them and assembles the catalog, in its own
  process, its output under the buttons and in `logs/catalog.log`; `assemble` when only that is
  needed. Start roto and the service again after a build, to load the new catalog.
- **NODE SCOUT**: what the [node scout](#node-scout) does now, and the button that starts it (after a
  banner) or stops it.
- **SPLASH**: Splash's state (run by the service) and the saved offers; the buttons open
  **live offers** and **saved offers** side by side (or install it), and **uninstall Splash** is
  alone at the bottom of the tab. **saved offers** (also **offers** in
  the main menu) lists the newest 200 with their status, what each gives and asks (the CAT
  tickers, an NFT by its id), its price (XCH per unit of the other asset, for XCH against one CAT),
  when it ends, the fee and the bundle that takes or ended it (enter opens it); the `status` list
  shows one status only (active, taking, taken, cancelled, closed, expired, unreadable,
  unchecked). The `asset:` selector shows the offers that give or ask one asset: type a ticker, a
  name or an asset id, the list under it shows XCH and the CATs of the saved offers with how many
  use each, enter chooses (`all`: every asset) and goes to the table. The `search:` filters the offer text, a ticker or `xch` what it gives or asks;
  `gives:SBX` and `asks:XCH` one side, `pair:SBX/XCH` both ways round (a ticker, `xch` or an asset
  id), and `after:`/`before:` the dates (UTC like the times shown).

**storage → Splash offers DB** shows the saved offers by status (active, taking, taken, cancelled,
closed, expired, unreadable, unchecked), the size of the file, and the keep policy: keep everything (the default),
keep only the active offers, or delete the ended ones; with a policy by age the `after` list next
to it chooses 1 week, 1 month (the default) or 1 year. The daily maintenance of the service applies
it; `delete now` applies it at once and `clear the whole DB` deletes every offer, the active ones
too, each after a banner; then the file is compacted. `keep`, `after` and `delete now` are one group
on a green panel, side by side, on two rows when the window is narrow; `clear the whole DB` is under
it.

**storage → spend bundles DB** is like it: the bundles by status, full, trimmed and watched, the
size of the file, and the keep policy: keep everything (the default), delete the bundles that never
reached the chain (replaced, expired, conflict), or delete every bundle, `after` 1 week, 1 month or
1 year, on the same green panel. `delete now` applies it at once and `clear the whole DB`
deletes every bundle, each after a banner with the counts; then the file is compacted. A watched bundle (in
watch later) is never deleted: `w` in the bundle view takes it out of watch later.

The main menu also has test screens: menu test (25 items, to try a long menu and the
numbers of its items) and candle test, to be removed, and
**colors**, every color in use with its role, the elements drawn with them and the data colors
(see [UI rules](ui-rules.md), rule 15), and **lists test**, the lists of the classification
(families, puzzle types, custodies, issuances, projects) to edit them (rule 11); the puzzles menu
has them read only, in classification.

The **trading**, **wallet**, **dex** and **tabs** screens are unfinished: like the test screens, they are
`dev` screens ([UI rules](ui-rules.md), rule 23).

## Trading

A `dev` screen for now ([UI rules](ui-rules.md), rule 23). It has a search prompt and, under it, the table of the pairs found in the price
database, the most traded first: the pair (tickers, or the short id of a CAT without a name),
the names, the trades, the last trade and the short ids (the copy, `y`, also has the whole asset
ids). Press `/` to focus the `search:` prompt, then type a ticker, CAT name or asset id: the
table follows the text (see [Filters](#filters)). `Enter` in the prompt goes to the first row of the table; `↑` and `↓` move through
the results, and `Enter` opens the selected pair's candle graph. `Esc` returns to the pair list.

## CATs

The **CATs** menu has every CAT and the CAT watchlist.

CATs → all CATs has two tabs (←→ switches them). **KNOWN**: the CATs with a name from Dexie and
Spacescan, with their last price. The names are downloaded at startup when there are none, and
asked again when they are over an hour old: at startup and each time CATs or trading opens (the
title row says `asking dexie...`); `Enter` on a row opens the CAT view (below). In the `check` column
`2 sources` means both name sources have the CAT with the same ticker (the other rows are gray: `only dexie`,
`differs: ...`, `shared ticker`). **UNKNOWN**: the
CATs the TAIL scan found that have no name in those sources (asset id, CAT1 or CAT2, its TAIL and
issuance, revocable, TAIL runs, mints, melts, the first and last run), the last run first. The `search:` prompt
searches the tab shown and works as in trading ([Filters](#filters)): the table follows the text,
`Enter` in the prompt goes to the table. `w` on a row saves the CAT to the
[CAT watchlist](#cat-watchlist) (a banner for its name, the ticker to start with, and notes).

### CAT view

`Enter` on a CAT (all CATs, the watchlist, the CATs of a TAIL) opens its view, with two tabs (←→): **DETAIL**,
what the name sources say, its TAIL and total supply (from the TAIL scan) and its trading (pairs, trades, last
price, 24 h volume and market cap in XCH, the pools; no market cap, here and in all CATs, without a trade in XCH
in the last 30 days); **PAIRS**, every asset the CAT traded against (XCH or another CAT) with the last
price, the volume of the last 24 hours, 30 days and year, the trades, the last trade and the venues. `Enter` on a pair opens its price graph
(the candles and trades of that pair).

### CAT watchlist

CATs → watchlist: the CSV file `db/user/cat_watchlist.csv`, like the coin watchlist: an asset id, a name and
notes on each line, lines starting with `#` ignored. `w` in all CATs adds one, or edit the file. The
table shows the name, the ticker from the name sources, the last price, the 30-day XCH volume and the 30-day volume of the most traded non-XCH pair;
`Enter` on a row opens the CAT view, `d` deletes the entry (after a confirmation). A line
that is not an asset id is shown in red.

```csv
#asset id, name, 'some notes'
38b75773894844794eb22765bb4d6b0637644d1280c90e9e1f47e731f6ceab10, $, 'a CAT to follow'
```

## Filters

Every `search:` prompt (trading, CATs, the mempool, the spend bundles views, the live log) reads the text the same way,
case-insensitive; the footer reminds it while you type:

| You type | It keeps |
| --- | --- |
| `warn signage` | warn **and** signage |
| `warn \| error` | warn **or** error |
| `full_node warn \| error` | full_node and warn, **or** error |
| `error -timeout` | error, **not** timeout (`-` counts in its group only) |
| `"signage point 5"` | the exact text, spaces included |

## Global keys

Keys depend on the mode of the focused element. Lists and buttons are in *visual* mode;
text prompts switch to *insert* mode when selected.

| Key | Visual mode | Insert mode (prompt) |
| --- | --- | --- |
| `↑ ↓ ← →` or `k j h l` | Move the selection | `← →` move the text cursor |
| `Enter` | Open or confirm | Submit the prompt |
| `Esc` | Go back one level | Leave the prompt |
| `q` | Quit (asks first) | Types `q` |
| `ctrl-q` | Quit (asks first) | Quit (asks first) |
| `y` | Copy the selected value (needs `wl-clipboard`, `xclip` or `xsel` on Linux) | — |
| `p` or `ctrl-v` | Paste | `ctrl-v` pastes |
| `d`, `Delete`, `Backspace` | Delete (where supported) | Delete a character |
| `0` or `Home` | Jump to the chain peak (block band) | — |
| `/` or `ctrl-f` | Go to the filter or search prompt (screens with one, like CATs, trading or the live log) | `/` types `/` |
| `0`–`9` | In a menu: go to the item with that number (`2` for CATs); a menu of more than 10 items waits 0.2 s for a second digit (`12`) | Types the digit |
| `F` | Big (figlet) font in the menus, on or off | Types `F` |
| `?` | The list of all the keys (any key closes it) | Types `?` |

In a table, `← →` show the columns that do not fit the width: `❮` and `❯` in the row of the
column titles say on which side there are more, and the footer says `columns=←→`. Hashes, coin
ids and addresses show whole when the screen is wide enough for every column; otherwise they are
cut with `<...>` (`y` copies them whole).

Quitting asks first: a banner with `quit` and `cancel` (selected). `y` quits, `n` or `Esc`
cancels. If a screen still has a job running (a load, a refresh), the banner names it. When a
roto started the running service (being explored), this one or an earlier one, the banner has a third button, `turn everything off`:
it quits and stops the service, with the Splash and the node scout it runs; `quit` (and `y`) leaves them running. When the
terminal is too small, or there is no node, roto quits without asking. Rototiller turns off the
terminal's flow control (`ctrl-q` and `ctrl-s`) while it runs, so `ctrl-q` reaches it.

`Esc` is set to a 25 ms delay so it feels instant. Under tmux, rototiller tries to set
`escape-time` to 25 as well.

## Blocks

The top bar shows the peak height (the sync progress while the node syncs), the sync status,
the network space and the network, as many as fit, then the chain time and the local time.
Below it:

- **Go to block** prompt: a height (`0` to peak) or a 64-character header hash, with
  or without `0x`.
- **Block band**: recent blocks next to projected mempool blocks, ordered by fee per
  cost. `←`/`→` move along the chain; `0` or `Home` returns to the peak. The band
  follows new blocks only while it sits on the peak. A transaction block is colored by how
  full it is, from light mint (empty) to chia green (full); a block without transactions is
  light mint. A mempool block is colored the same way, from light azure (empty) to dark azure
  (full). On a small terminal (fewer than 21 rows left for the table under the full band) the
  band is compact, 4 rows high: a transaction or mempool block is 2 rows × 4 columns with only
  how full it is (`95%`), a block without transactions 1 row × 2 columns, and the selected one
  keeps its color with a white frame on top and on its right. The line under them, in the color of the selected block with dark text, has what the
  full band writes in it: height, signage point, fee, cost, how full, how long ago (for
  a mempool block its transactions, cost and how full).
- **Node status**: sync state, peak height and hash, previous hashes, estimated
  network space and difficulty.
- **Block detail**: the selected block, in tabs. `Enter` on the band selects the tabs (`←`/`→`
  switch them), `Enter` again goes into the table; `Esc` goes back to the tabs, then to the
  previous menu. In DETAILS the underlined values open something with `Enter`: the farmer
  and pool puzzle hashes the address viewer, the previous transaction block height that block.
  In PUZZLE TYPES, `Enter` on an underlined type opens its puzzle; a type that is several
  puzzles with the same name opens the list of its coins, the puzzles numbered, where `Enter` on
  a coin opens its puzzle (when it is in the catalog).
  SPEND BUNDLES shows the cost and fee of a bundle seen in the mempool, also when it comes from
  the spend bundle DB (`saved`).
- **Mempool block**: one of the next blocks this node would make (the estimated blocks of the
  glossary: the node's minimum fee and order), its transactions in that order, each with its
  cost and how much of a block it takes (`% of block`, of `BLOCK_MAX_COST`).

- **Mempool**: beside the title, in its shape, three labels: the **next transaction block**
  (`next block in ~12s`, or `late 16s`): the last one plus the average gap, green while it is
  far away, white when it is near (within a quarter of the average gap), orange when it is late;
  when the last one came (`last 1m 06s ago`); the average gap between the transaction blocks of
  the last hour before it (`average 50.2s`). Below, a table of the totals, one row: **transactions**
  waiting, **blocks** (the estimated blocks of this node, see the glossary), **under min fee**
  (the transactions under the node's minimum fee: in no block of this node), **total fee**,
  **fee per block** (the fee of the transactions in the estimated blocks over them), **cost**, and
  **validated** (just validated, shown for a while). `Enter` goes into it, `←`/`→` move between
  the totals, `y` copies them. In the transactions table the ones under the node's
  minimum fee are dimmed (mid gray): this node puts them in none of its blocks. Under it a `search:` prompt (`/`) filters the transactions table in
  every column at once (and in the whole tx id), with the and/or/not of every filter, and says
  how many it found; what it found is dark on white in the table, as `/` in vim, or the `<...>`
  of a cell when it is in the part that does not fit; `Enter` in it goes to the table. The transactions table is under it, one row
  per transaction.

The mempool is in the full node menu, and so is **spend bundles**, a submenu of every bundle the mempool
recorder saved:

- **patterns**: groups bundles by pattern (the puzzles they spend, or the pattern's name, then
  ` · ` and their spend paths when they have some; see the glossary), with the count, the share, how many never reached the chain, the median fee and when they were first and
  last seen; `Enter` on a pattern opens the **all spend bundles** view with that pattern filter
  already applied, its table selected: `Enter` goes into it.
- **all spend bundles**: lists the newest 5,000 saved spend bundles that match, with their solution
  actions, each fee in XCH, or in mojos (`ω`) when it is under 0.001 XCH; `Enter` opens a bundle (a
  trimmed bundle is rebuilt from the node).
- **watch later** (titled *spend bundles watch later*): lists the watched bundles, with the name each one was saved with. `w` in a
  bundle view opens a banner that asks the name, already in its text field: type it, `Enter`
  saves (an empty name is allowed), `Esc` cancels. `w` on a watched bundle takes it out.

A `search:` prompt (`/`) over the table on each screen: in **patterns** it filters the patterns, in **all spend
bundles** and **watch later** it searches the bundles (there it finds the names too); **all spend bundles** also has a `filters` button to chain, remove, or clear (`c`) column filters (`pattern`, `status`,
`spend path`, `height`, `hash/tx_id`). The `search:`
also takes a whole `xch1…` address, or 64 hex characters (`0x` or not): a bundle hash, a coin id or a
puzzle hash. It finds the bundles that have the hash, or that spend or create the coin or a coin of
the address, also the coins hinted to the address (CATs, NFTs); a part of one is searched as text.
While a search is slow (a busy address, a text over every bundle) the label at the top right has a
bar, as in the live log. The words the prompt found are highlighted in the
table. Labels on top of the table, as in the live log, say how many bundles it found (top right) and,
when the table is filtered, `search results: <text>` or `filtered: N column filters` (top left).

A single spend bundle view has nine tabs (`←→`):

- **BUNDLE**: its properties: bundle hash/tx_id, where it is (mempool, block, saved copy), the
  saved status and height, first seen, fee, cost, the coins removed and added, watch later and
  its name;
- **ADDED** and **REMOVED**: the coins it creates and the ones it spends; when a spend has a spend
  path, REMOVED has a `spend paths` column beside the puzzle: what that spend does (`swap`,
  `add liquidity, swap x3`: 3 swaps in one spend), `-` for the others;
- **REMOVED ⇄ EPHEMERAL ⇄ ADDED**: one table in three sections: the coins spent that were there
  before the bundle (removed), the coins created and spent in it (ephemeral), the coins created
  that stay (added); the `role` column says which, `spend paths` as in REMOVED. On its right, lines go from the selected coin
  to the coins connected to it, each kind in its color (the legend is above the top right of the table):
  - creation (azure): its parent (the coin that created it) and the coins it creates, `◀` on the
    coin created;
  - announcements (orange): the spends that assert the announcements it creates, `◀` on the one
    that asserts, and the spends that create the announcements it asserts (it comes when the
    spends have run).

  `a` shows all the connections of the bundle at once, a line per coin that creates coins or
  announcements, each line in a lane of its own when they overlap: the creation lines on the left
  of the table (`▶` on the coin created), the announcement lines on its right; the table and the
  tab titles move right to make room for them. `a` again goes back to the selected coin. The connected coins are bold; one scrolled out of view is shown by `▲` or `▼`
  at the edge of the table;
- **ASSETS**: a row per asset (XCH, each CAT): the value of the coins spent (in) and created
  (out), the difference and what it is: the fee for XCH, melted (more in) or minted (more out)
  for a CAT;
- **CONDITIONS**: every spend run with its solution, a section per spend (its puzzle, the start
  of its coin id and its spend paths) with its conditions and their arguments; `Enter` opens the
  coin of the spend;
- **ANNOUNCEMENTS**: under each spend, the coin and puzzle announcements it creates, with the
  spends of the bundle that assert each one (gray when none does) and its message; the ones
  asserted but created by no spend of the bundle in a last section;
- **OPCODES**: the conditions of all the spends counted by opcode: how many conditions and how
  many spends output each one, the spends that did not run in a last row.

- **RELATED**: the other saved bundles that spend some of the same coins: the fee bump that
  replaced it (`replaced this one`), the ones it replaced, a conflict, the version that reached
  the chain; with their status, height, fee and how many coins they share. This bundle is among
  them, in bold (its shared coins: all its coins), the oldest first, to compare them. `Enter`
  opens one.

The spends run once, in the background, the first time CONDITIONS, ANNOUNCEMENTS, OPCODES or
REMOVED ⇄ EPHEMERAL ⇄ ADDED opens.

`Enter` on a coin opens its coin record.

## Search

The **search** item of the full node menu. While the Search field is empty, a gray hint in it says
what it accepts; it goes away when you go into the field.


| Field | Accepts |
| --- | --- |
| Search | An `xch1…` address, a 32-byte hex value (puzzle hash, coin id or launcher id), an NFT id (`nft1…`) or a DID id (`did:chia:1…`) |
| Start height / End height | Integers. Empty means 0 and 2³²−1. |
| `remove_spent_coins` | Toggle: hide spent coins |
| `remove_self_transactions` | Toggle: hide coins sent from the address to itself |
| `search_button` | Run the search: it reads the Search field as `Enter` in it does, and opens the address viewer only on a valid address |

An NFT id or a DID id opens the **address viewer** of the puzzle hash of its current coin, on
its DETAILS tab; so does the launcher id of a singleton. A hex value that matches another coin id
in the node DB opens the **coin record** screen. Anything else is treated as a puzzle hash and
loads its coins below the form. Invalid input, or an NFT or DID id that is not in the node DB,
shows an error next to the search button.

Searching the node DB can take a while for busy addresses. Running background loads show
in the top-right corner as `<task name> - loading...`.

## Address viewer

The title row: the watchlist name (or `address`), then its tags, boxes colored by what they
say: the address (neutral) and its **type** in azure (`type XCH`, `type CAT2`, `type NFT`, `type vault`); the address goes on its
own row when they do not fit. The type comes from any spent coin of the address (or from the
hinted row it was opened from); with no coin spent yet it says `no spent coin`, `...` while it
loads (in gray: not known). A light azure box after it says who holds the coins (**held by** in the glossary, read from the
layers of the spent coin's puzzle): **in vault** for a vault's receive address (the type is that
of the coins: XCH, a CAT or an NFT), **pool contract** for a plot NFT's pool contract address
(the pool rewards, claimed by the plot NFT). A yellow **hinted** box comes last when a coin of the address is hinted to another
address (read from the node DB in the background, or opened from a row of a hinted tab).

Under it, the state in a table of one row: the **balance** (XCH, or mojos with ω below 0.001),
the **unspent** and **total coins**, the **unspent** and **total hinted** coins, the
**custody** (what a spend of its coins needs: KEY, SINGLETON, CONTRACT..., see the glossary;
read from the puzzle of a spent coin, `no spent coin` without one), the **puzzle hash**, the **address** and, when it is hinted, **hinted to**: all the addresses its coins are
hinted to, `...` after them while they are read. Usually one; a wallet that hinted something
wrong can give more, listed with commas, their number in the title (`hinted to (3)`). At a new
block only the coins of the new blocks are read. The columns spread on the whole width; what
does not fit is cut, an id in the middle; the copy (`y`) has it whole.

Six tabs, switched with `←`/`→`: **inbound** and **outbound** coins, **puzzle** (its layers),
and the coins hinted to the address: **CAT**, **NFT** and **other**. A singleton (an NFT, a DID,
a plot NFT...) has two more after **puzzle**, a CAT the first one:

- **details**: what its puzzle and its lineage say, as a table of properties. A singleton: its NFT
  id or DID id (else its launcher id), the launcher and when it was created, who paid for it
  (`created by`), the current coin and who holds it (its hint), the number of spends, and when
  this puzzle hash held it. An NFT adds its owner DID (`Enter` opens the DID), royalty, edition,
  data, metadata and license uris and hashes; a DID its owner puzzle, recovery list,
  verifications needed and metadata. The puzzle of the current coin shows only once it is
  spent, so these are read from the last spend, with what that spend changed (the metadata
  uris added, the new owner DID); `read from` gives its height. A CAT: its asset id, its name
  (the known CATs of CATs → all CATs) and who holds it.
- **lineage** (singletons): the coins of the singleton from its launcher to its current coin,
  who held each (the hint of the coin), the coins of this puzzle hash dark on white. `Enter` on a
  coin opens its coin record.

Whether it is a singleton or a CAT comes from the outer layer of the puzzle of a spent coin
of the address, or of its newest coin's parent when none is spent. The details and the lineage
are read again on every new block. A hinted tab has a row per
puzzle hash the hinted coins use. Its puzzle is read once from the node and kept in the cache
DB; its type and label (the **other** tab) are computed when shown, so they follow the catalog.
Only the rows shown are read: the ones with no unspent coin when `s` (show spent) asks for them.
They can be thousands: a DataLayer store has a new puzzle hash at each update.
A puzzle hash with no spent coin yet (hinted here or not) is read from a coin's parent: only its
type is shown until a coin of it is spent, then its own puzzle is read (a CAT bought in an offer
has an offer CAT as parent).

| Key | Action |
| --- | --- |
| `s` | Toggle hiding spent coins |
| `t` | Toggle hiding self transactions |
| `i` | Outbound tab only: show sibling coins (outputs that did not go to this address) |
| `w` | Save the address to the watchlist: a banner opens with the cursor in its name field, a notes field above it; `Enter` in the name saves the name and the note, `Enter` in the notes goes to the name. `Esc` goes up to the fields: `↑↓` chooses one, `Enter` goes into it, `Esc` again closes the banner (the save and rename banners of the watchlists work so) |
| `Enter` on a coin | Open its coin record |

The viewer reloads automatically when the node reports a new block.

## Watchlist

The **watchlist** menu of full node holds two lists: **addresses** (this section) and
**coins** (the [coin watchlist](#coin-watchlist)).

The address watchlist is the CSV file `db/user/address_watchlist.csv`. Each line holds an address, a
name and notes; lines starting with `#` are ignored. Notes with commas need single quotes.

```csv
#address, name, 'some notes'
xch1lv34uumcyg892zrv35rhrx87hu5nx87em7zcag5nc2vjecupkdzspc9xn6, ACH, 'exchange wallet'
```

You can edit the file directly or add entries with `w` in the address viewer. `Enter`
on a row opens the address viewer; `r` renames it (a banner with its name and its notes, the
name refused when empty or used by another entry); `d` or delete removes it, after a confirmation (only its
line: the coins saved in the cache DB stay).

The watchlist addresses are followed: on every new block the cache brings them up to date in
the background (balance, coin counts, memos). See [Data and storage](data.md).

## Live log

The current chia log (`debug.log`) as it is written, like `tail -F`: time (with its date, as
chia writes it: `2026-12-03T11:02:43.564`, so a search finds a day), service, level and
message, errors in red and warnings in yellow. It opens on the last lines of the file and keeps
the last 2,000. When chia rotates the file, it goes on in the new one.

The table follows the new lines. `Enter` stops it, to scroll and copy (`y`). A label at the top
right of the table says `following` or `stopped`, with the lines written since. Leaving the
table (`Esc`) follows again only from the last line: anywhere else it stays stopped, and the
footer says `follow=0 then esc`; out of the table, with the table still selected, `0` or `Home`
alone goes to the last line and follows again (`follow=0`).

At the top, a search: the `search:` prompt (`/` from anywhere in the screen, see
[Filters](#filters)), then the **column** drop-down, where it looks (`all`, `time`, `service`,
`level`, `message`). `Enter` in the prompt goes into the table, as in trading.

It searches the **whole log and its archive**, so typing stops the table (`Esc` in the empty
prompt follows again). The search runs in background processes, a fraction of a
second after you stop typing: the label at the top right of the
table says what it found, before `stopped`: a bar while the pieces are read, then `N found` (with
`newest 10,000 shown` when there are more). The `all` column looks in the whole line as chia wrote it. The table of the lines found
has the label `search results: <what you typed> | enter: open in the log` at its top left, from
the first key typed (the rows below change when the search starts). The words found are dark on
white in the rows (only in the chosen column, when there is one). The
newest come first in view, at the bottom; `Enter` on one clears the search and opens the log on
that line, on white, and the label becomes `from the search: <what you typed>` until a new search
or until the log follows again.

Opened from a fork (reorgs), the white label at the top left names the fork and its reorg
(`fork at height 9,656,682, depth 5 | reorg at 2026-12-02 15:50:14.615`), the right one says
`stopped`; a fork whose blocks never were the peak of the node
is not in the log, and the table says so.

## Node scout

**full node → node scout** shows what the
node scout found about the full nodes of the network. The service runs the scout, off until you
turn it on in **services → NODE SCOUT**, where you stop it too. While it is on it goes on after roto is closed,
stops with the service and starts again with it. It connects to other nodes as a full node and only
listens: it sends no block and no transaction. `←`/`→` switch the tabs, the `search:` filters the table
shown (see [Filters](#filters)).

- **NODES**: the nodes that answered in the last 30 days. `delay`: how long after the first node it has a new block (the median, without
  the time of the trip to us), so a low one is near the farmers; `first`: the share of the blocks with
  transactions of the last 7 days that it announced first; `doors`: the share of them made by the
  farmers it is the door of. `o` changes the order: best (the delay, with a bonus for `first`), delay, first, ping,
  uptime (the last month first). `uptime`: how much of the last day, week and month the node answered
  (`100 97 80%`), `-` until it was followed for a day. It does not change the order best.
  Gray: not timed yet, or it did not answer lately.
- **FARMERS**: the farmers by the blocks with transactions they made in the last 7 days, and the nodes that
  announced them first most often, with `door` when a node is the farmer's door; enter opens the farmer's address.
- **BLOCKS**: the last blocks: the first node, how long before the second, how many nodes announced it;
  enter opens the block.
- **MAP**: the world with the median delay of the nodes of each part of it (*avg*) and the best one under it
  (*best*; the two words only where there is room), and a table with the fastest node of each. The shortest
  *avg* on the map is azure, the shortest *best* green, the longest of each white: the scales follow the data,
  and the bars over the map show their ends. *sampled nodes* are the ones that answered our scout in the last
  30 days, not all the nodes there. A map of 145 columns or more shows 24 areas (US West, Central Europe,
  Japan, Korea, Taiwan, ...), a smaller one the 5 regions. The place comes from the address, so it is rough. A
  delay without room on the map is only in the table. The map takes all the room over the table; in a low
  terminal it is small, on its left. The places of the addresses: [IP Geolocation by DB-IP](https://db-ip.com).
- **NETWORK**: what the scout does now, then the network: how many nodes answer, on IPv4 and IPv6,
  how many are reliable (up 90% of the last week or more, of the ones followed for a day) and synced, their
  delays and pings, the regions (from the address: roughly) and the versions.

The scout works for 1 hour every 5, a balance between knowing the network and disturbing it. In a
round it looks at every address it knows at most once a day (a few seconds: does it answer, its version,
height and ping) and times only the nodes that are due (12 blocks, about 4 minutes): the quarter with the
shortest delays once a day, the others once a week; an address that never answers waits up to a week, one that no other node
saw in the last 7 days is not tried, and a node that has no place for us is left alone until a later round. The 40 best
nodes stay connected for the whole round, as the others are compared with them. Other times:
`python -m src.LAUNCHtiller scout --round MINUTES --every MINUTES` (`--every 0`: without a pause; `--once`: one
round; `--target`: how many nodes at the same time, 100).

## Coin record

The title is `coin`, then its tags: the coin id (neutral), the name of its puzzle in azure (a
spent coin: its puzzle is on chain), and **in vault** or **pool contract** in light azure when
the coin is held by one (as in the address viewer).
Four tabs (`←`/`→`, `Enter` goes into the table):

- **COIN**: its parent, puzzle hash, amount, confirmed and spent heights, memo, hint, and the
  data of its puzzle (a section; for an unspent coin, its parent's).
  The underlined values open something with `Enter`: a height its block (on COINS ADDED or
  COINS REMOVED, the coin selected), the parent its coin record, a puzzle hash or an address
  (the hint, the owner) the address viewer.
- **CLASSIFICATION**: what the layers of its puzzle make of the coin
  (`PUZ.classify_fingerprint`): the label and status, then **family**, **puzzle type**,
  **custody**, **asset**, **held by**, **project** and its **dependencies** (the words of the
  glossary), each with where its value comes from in brackets (`layer 1`, `walk`, `set` by a
  person, `vault rule`...), and the layered puzzle fingerprint. Unspent: not on chain yet.
- **PUZZLE**: the puzzle type, name and status, its layers and clvm, then each layer as a
  section: its path, its puzzle and its curried arguments. Under the name, **auto name** (for
  debugging): the label the code makes from the layers alone, without the name and the
  overrides a person saved (`PUZ.auto_label`); it differs from the name only when a person
  set them. The all puzzles view has it in its **auto name** column (`=` when it is the name).
- **SOLUTION**: the data given to the puzzle as it is: its clvm, disassembled, and its items
  (`arg 0`, `arg 1`, ...).

An unspent coin has no puzzle or solution on chain yet: the two tabs say so. See
[Puzzle recognition](../resources/puzzles/README.md).

- **Memo**: the memos its parent wrote when it created the coin, interpreted: the first one of
  32 bytes is the hint (as an address), a text is in quotes, anything else in hex, a memo that
  is a list in brackets. Memos meant as a list that are a single value show `not a list, no
  hint`: chia reads no hint from them. **Raw Memo** has each one in hex.
- **Hint** and **Raw Hint**: the hint as an address, and in hex.
- **Hint owner check**: whether the hint is the puzzle hash of one of the coin's layers:
  `passed: layer (1) ...` (the layer it matched, 0 the outer one), so the coin really belongs to
  the hinted address, or `failed`. Nothing checks a hint on chain:
  the sender writes what it wants. An unspent coin's puzzle is not on chain yet, so only a
  hint equal to its puzzle hash can be checked (`not checked (unspent)` otherwise).

The help banner (`?`) shows the notes of the tab shown: on COIN the memo, the hint and the
hint owner check (what is certain, a list or not and the hint, and what is a guess, a text: a short
number can look like one, Raw Memo has the bytes); on CLASSIFICATION two tables, the fields and the
words in brackets (where a value comes from); on PUZZLE the layers; on SOLUTION the solution. `w` saves the coin to the
coin watchlist (a banner for its name and notes, as `w` in the address viewer).

## Coin watchlist

The **coins** item of the watchlist menu: the CSV file `db/user/coin_watchlist.csv`, like the address watchlist: a coin id, a name and notes
on each line, lines starting with `#` ignored. `w` in a coin record adds one, or edit the file;
`Enter` on a row opens its coin record. A line that is not a coin id is shown in red.

```csv
#coin id, name, 'some notes'
0x529a0112935aef795dde6e36e785e89f078f8e4869ce7d6dd3eb11f6857a20ea, memo text, 'a hint and a text memo'
```

The node is read once per coin and new block, in the background: the puzzle and solution
layers appear when they are loaded.
