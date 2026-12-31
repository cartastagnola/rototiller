# rototiller documentation

Rototiller is a keyboard-driven ncurses terminal UI for a Chia full node. It reads the
node's own SQLite database (read-only), talks to the node over RPC, and listens to the
Chia daemon's websocket for new blocks.

The project is pre-alpha. The main menu has the **full node** section (block explorer,
mempool, search, address and coin watchlists, reorgs, log heat map, live log), **puzzles** (the puzzles seen on chain and their
classification, the TAILs), **CATs** (every CAT, named or not, and the CAT watchlist), **offers** (the
saved Splash offers), **services** (every job beside the screens, a tab each: the chain scanners, the
puzzle index, the catalog, Splash) and **storage** (the disk use overview, the cache blockchain DB, the spend
bundles DB, the Splash offers DB). Trading, wallet,
DEX and "tabs" screens exist in the code but are not shown: like the test screens they are `dev`
screens ([UI rules](ui-rules.md), rule 23).

## Contents

| Document | What it covers |
| --- | --- |
| [Installation](installation.md) | Requirements, Python packages, first run, files created at runtime |
| [Usage](usage.md) | Screens, navigation, key bindings, the address, coin and CAT watchlists |
| [Architecture](architecture.md) | Startup sequence, main loop, scopes, threads, module map |
| [UI rules](ui-rules.md) | How screens are built: titles, tabs, footer shortcuts, focus, confirmations, threads |
| [Service rules](service-rules.md) | How a job of the service is made: thread or process, owner, status, stop, errors, the agreement of the user |
| [Data and storage](data.md) | Data sources, local databases, cache schema, configuration constants |
| [How puzzles are classified](classification.md) | The approach: what we try to tell, layers, recognized and verified, the review page, the hints |
| [The tree system](tree-system.md) | How a puzzle is peeled into a layer tree, the folds, the code index that names unknown layers, its limits |
| [Glossary](glossary.md) | The words for puzzles: puzzle mod, layered puzzle, fingerprints, status, trees, code match |
| [Puzzle recognition](../resources/puzzles/README.md) (in the puzzle folder) | Puzzle catalogs, layered puzzles, coin type detection, regenerating the catalog |
| [Blockchain milestones](blockchain-milestones.md) | Notable mainnet events (incidents, fixes) with their block heights |

## Repository layout

```
roto                       starts rototiller, makes its virtualenv the first time (bash script)
rototiller                 entry point (python script)
src/                       application modules, all named <AREA>tiller.py
resources/figlet_fonts/    ASCII-art fonts for titles (doom, future, small, ...)
resources/datalayer/       the names of the DataLayer stores, with the source of each (store_sources.json; not read by the screens yet)
tests/                     pytest; tests/speed/ measures the time and the CPU of each screen (its README.md)
resources/puzzles/         puzzle catalog (catalog/puzzles/), the overrides (catalog/overrides/), the generator and its tools
```

Created at runtime: `db/` (with the local puzzle data in `db/puzzles/`), `logs/debug.log`. All of
them are git-ignored.
