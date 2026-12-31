# Architecture

Rototiller is one Python process: a 30 fps curses render loop on the main thread, plus
background threads that pull data from the Chia node into shared state objects.

```mermaid
flowchart LR
    subgraph node[Chia node]
        RPC[Full node RPC :8555]
        WS[Daemon websocket :55400]
        DB[(blockchain_v2 SQLite)]
    end

    subgraph roto[rototiller process]
        LOOP[Main loop<br/>UItiller.interFace]
        FNS[FullNodeState<br/>update thread, every 10 s]
        DISP[SocketDispatcher<br/>2 worker threads]
        LOAD[Loader threads<br/>address / coin queries]
        CACHE[(db/ cache + CSV)]
        SPLASH[Splash child + localhost offer hook]
        OFFERS[(db/ Splash offers)]
    end

    RPC --> FNS
    DB --> FNS
    WS --> DISP
    DISP -->|new block| CACHE
    DISP -->|new block| LOAD
    DB --> LOAD
    RPC --> LOAD
    LOAD --> CACHE
    SPLASH -->|incoming offers| OFFERS
    FNS --> LOOP
    LOAD --> LOOP
    OFFERS --> LOOP
```

## Startup

1. `rototiller` (its `main()`, only under `if __name__ == '__main__'`: a `spawn` process of a
   pool imports the script without starting a second roto) replaces `sys.stdout`/`sys.stderr` with an in-memory buffer, then calls
   `curses_main_loop()` in `src/UItiller.py`. When it returns, the buffer goes to
   `logs/debug.log`, and the terminal gets the traceback of a crash (`UI.CRASH`) and the
   figlet and the message of `UI.quit_figlet` and `UI.quit_message` (is the service still running in
   the background, `UI.background_service_pid`).
2. Importing `src/CONFtiller.py` loads the Chia config, the puzzle catalogs and the
   figlet fonts, and starts the async logger thread.
3. `interFace()` checks the node with the `healthz` RPC.
4. It starts the daemon websocket client in a thread (it connects again when the connection
   drops, after a wait that grows up to 60 s) and subscribes callbacks:
   - `NEW_BLOCK` → `WDB.CacheUpdater.on_new_block`: it marks the block, the cache queue makes
     one pass over the new blocks for every followed address.
   - `NEW_BLOCK` → `SCAN.wake_on_block`: the live scanners read the new block at once, and
     again 3 s later.
   - `GET_BLOCKCHAIN_STATE` → log sync status and peak.
5. It creates `db/user/address_watchlist.csv`, the blockchain cache DB and the spend bundle DB
   if they are missing, and starts the background jobs: the cache queue (brings the
   followed addresses to the peak, builds the watchlist ones and every address opened, a chunk
   at a time, see [Data and storage](data.md)), the chia log archive
   (`CHIALOG.start_archive_thread`), the puzzles of the DB and the catalog
   file watcher (`SCAN.open_catalog`, also with the live scanners off), the puzzle scanners
   (`SCAN.start_scanners`: the live chain scanner, the mempool scanner), the live CAT trade
   scanner (`PRICE.LIVE_SCANNER`), the CAT names update (`CATNAME.UPDATER`: it downloads the
   names when the DB has none and asks the sources again when they are over an hour old) and
   the reorg preload (`WDB.REORG_SCANNER`: loads the saved forks from `DBiller_full_node.db`
   and catches up to the peak in the background so `reorgs` opens ready).
6. It builds `FullNodeState` (reads chain info, chain state, mempool and the first
   chunk of blocks) and starts its update thread.
7. It initializes colors and creates the `intro` and `main_menu` scopes.

## Main loop

Each frame of `interFace()`:

1. `KEYBOARD.processing()` drains `getch()` into a fresh `KeyboardState`. `ctrl-q` (in any
   mode) and `q` (in visual mode) set `quit`, which opens the quit banner: its scope
   (`ELEMENTS.confirm_banner_scope` of the scope that was active, kept in
   `screenState.quit_from`) takes the keys. While it is open, the screen of `quit_from` is
   drawn without keys, and the banner over it. `y` or its quit button ends the loop; `n`, esc or
   cancel give the keys back to `quit_from`. `?` (visual mode) sets `help`, which opens the keys
   banner (`UI.help_banner`, `screenState.help_open`): when it is taller than the screen ↑↓ and
   page up/down scroll it (`screenState.help_scroll`), any other key closes it (a resize does
   not), and that key does nothing else. The terminal's flow control (IXON) is turned off at
   startup (`UI.flow_control_off`), so `ctrl-q` reaches roto.
2. Size check: below 80x24 a "dinky terminal" message is shown; below 32x4 the app exits. With
   no screen to keep (too small, no node), a quit request ends the loop at once.
3. If the node is down, a blinking "no active full node" screen is shown and `healthz`
   is retried.
4. Otherwise it draws the header (title, active key, terminal size; the fps too with `--dev` or `--deep-dev`) and the footer: one line
   (`UI.footer_line`), the keys of the screen (the `footer_text` of the last frame) then the
   general ones, cut with `▶` at the edge; plus any `footer_message`, shown for 10 s.
5. It calls `activeScope.screen(...)` to draw the active screen, then runs the functions in
   `screenState.pending_action` (the copy banner of a table, drawn over the screen).
6. It runs `activeScope.keyboard_exec(...)` and every function in
   `activeScope.custom_keyboard_exec`.
7. It shows `loading...` for any live thread in `screenState.running_threads` that has been
   running for at least 0.5 s, and keeps the banner visible for at least 1 s once shown.
8. While `screenState.glitch_start` is set (a reorg, `UI.glitch_on_reorg`, or `r` in the glitch
   test screen), it bends the frame already drawn (the déjà vu
   effect, `UIgraph.scan_glitch`: random waves, `UIgraph.glitch_waves` seeded with the start, go
   down the screen at their own speeds, each a row reversed in a random pair with the rows near
   it moved left and right; it moves the cells ncurses holds, the screens draw nothing for it).
9. It refreshes the screen and sleeps to cap the frame rate at 30 fps.

Screens are immediate-mode: every frame redraws everything from state. Screen functions
create their child scopes on first draw and reuse them after that.

## Scopes

A `Scope` (`src/TYPEStiller.py`) is a focusable node in a tree. Screens, menu entries,
tables, prompts, buttons and banners are all scopes.

| Field | Meaning |
| --- | --- |
| `screen` | Function that draws this scope's screen |
| `parent_scope`, `main_scope`, `sub_scopes` | Tree links; `main_scope` is the screen that owns the element |
| `cursor`, `cursor_x` | Selection among sub scopes or rows |
| `sub_scope_selected` | Child that `Enter` acts on |
| `mode` | `ScopeMode.VISUAL` (navigation) or `ScopeMode.INSERT` (text prompt) |
| `exec` | Run when the parent activates this scope |
| `exec_own` | Run on `Enter` when there is no selected child |
| `exec_esc` | Run on `Esc`; defaults to `ScopeActions.exit_scope` |
| `keyboard_exec`, `custom_keyboard_exec` | Per-frame key handlers |
| `data` | Free-form per-scope state (prompt text, loaders, flags) |

`screenState.activeScope` is the focused scope. Navigation means changing it:
`ScopeActions` holds the common transitions (`activate_scope`, `exit_scope`,
`open_coin_record`, `open_transaction`, sibling moves for the block band).

`Enter` calls `exec_child()`: the selected child's `exec` if one is selected, otherwise
the scope's own `exec_own`. Arguments come from `screenState.scope_exec_args`, which
each screen sets every frame.

Every scope registers itself in `screenState.scopes` by name, so names must be unique.

## Shared state

| Object | Defined in | Holds |
| --- | --- | --- |
| `ScreenState` | `TYPEStiller.py` | Active scope, scope registry, colors, screen size, footer text, clipboard history, running threads, a lock |
| `FullNodeState` | `TYPEStiller.py` | `FullNodeMeta` (peak, sync, space, difficulty), mempool items, the block `DataChunkLoader`, a lock |
| `KeyboardState` | `TYPEStiller.py` | Keys pressed this frame, as flags (`enter`, `esc`, `moveUp`, `yank`, ...) and raw `keys` |
| `AddressLoaders` | `SCREENStiller.py` | Chunk loaders and filters for one address search |

Threads write under `FullNodeState.lock` or `ScreenState.lock`. The UI reads deep copies
(`deepcopy_meta()`).

## Threads

| Thread | Started in | Work |
| --- | --- | --- |
| Logger | `CONFtiller` import | Writes queued log lines to `logs/debug.log` |
| Daemon websocket | `interFace()` | Registers for `metrics` and passes events to `SocketDispatcher`; connects again when the connection drops |
| Dispatcher workers (2) | `SocketDispatcher` | Run subscribed callbacks; an error is logged, with its traceback |
| `FullNodeState.update_state` | `interFace()` | Every 10 s: chain state, mempool, blocks (when the band is at peak) |
| Loader threads | Search, address viewer, coin record | Query the node DB and RPC, fill `AddressLoaders` and the cache |
| Cache queue | `interFace()` | `WDB.CacheUpdater`: the addresses to build, a chunk at a time, and the followed ones, one pass per new block |
| Splash offer receiver | the service (`SERVICES.SplashJob`) | A managed Splash process posts incoming offers to a localhost-only HTTP hook in the service; the receiver deduplicates them in `DBiller_splash_offers.db`, also while roto is closed |
| Reorg glitch | `interFace()` | `UI.glitch_on_reorg`: every 2 s reads the new events (`WDB.events_after`); a `reorg` starts the déjà vu effect (`screenState.glitch_start`) |
| Chia log archive | `interFace()` | Copies chia's rotated log files to `db/chia_log/`, gzip members of 1 MB with an index (`<name>.idx`), so a part can be read alone |
| Live log | the live log screen | `CHIALOG.LIVE_LOG`: reads the new lines of `debug.log` every 0.5 s, stops 5 s after the screen is closed |
| Puzzle scanners | `SCAN.start_scanners()` | The live chain scanner (every new block), the mempool scanner; the catalog file watcher starts with `SCAN.open_catalog()` |
| CAT trade scanner | `interFace()` | `PRICE.LIVE_SCANNER`: the trades of the new blocks |
| CAT names | `interFace()`; CATs and trading when they open | `CATNAME.UPDATER`: one update at a time; the views read the names again when its `generation` changes |
| Reorgs | `interFace()`; `screen_reorgs` | `WDB.REORG_SCANNER`: loads saved forks from `DBiller_full_node.db` and scans new blocks out of the main chain |
| Jobs (processes) | the services screen, `python -m src.LAUNCHtiller` | `full_scan`, `price_scan`, `tail_scan`, `tree_index`, ...: go on after roto is closed |
| Node scout (process) | the service (`SCOUT.ScoutJob`), while the user has it on | `SCOUT.scout_run` (`python -m src.LAUNCHtiller scout`): rounds of connections to the full nodes of the network, one asyncio loop; stops with the service; its output in `logs/scout.log` |
| The service (process, being explored) | `python -m src.LAUNCHtiller services`, a systemd user service | The live scanners, the mempool recorder and the chia log archive while roto is closed, and the event socket; see below |
| Screen threads | the puzzle views and others | Slow reads (rule 6 of [UI rules](ui-rules.md)), in `screenState.running_threads` |

Splash is detected on `PATH` before Rototiller's per-user install. The installer downloads the
matching official GitHub release binary and checks its SHA-256 before installing it in the
user's application-data directory; it does not need administrator privileges. The install screen
shows each step (finding the release, the download with its MB and a bar, the SHA-256 check,
installing), then the Splash status from the service and an `ok` button back to the Splash menu,
which then has the live and saved offers. Its peer identity
and log are kept in `db/splash/`. The uninstall option appears only for that private install and
removes its binary and version marker while keeping the identity, logs, and offer DB. Splash has
no offer-history query endpoint: Rototiller starts a
loopback-only HTTP hook, receives the offers Splash forwards, and stores them for live viewing
and a local filter: the words of a `search:` prompt (and, or, not, exact text) in the offer or its
digest, plus `after:YYYY-MM-DD` / `before:YYYY-MM-DD` on the UTC last-seen date.
Splash runs in the service (being explored, below), so the offers are saved while roto is
closed. The offer hook listens on a fixed local port (`CONF.SPLASH_HOOK_PORT`, 58445), also when
roto runs no Splash. A Splash started outside roto with `--offer-hook
http://127.0.0.1:58445/offers` is used as it is; a Splash outside roto that posts elsewhere
(`SERVICES.outside_splash_processes`, from `/proc`) makes the service start its own beside it,
with the binary installed. Without either, the service starts Splash only when the user agreed:
installed it from the SPLASH tab of services or pressed `s` in the live offers view (`splash_autostart` in
`db/user/settings.json`; uninstalling turns it off). The service stops its own Splash when it stops,
never one it did not start.

The node scout runs in the service in the same way: `SCOUT.ScoutJob` starts it in a process of its own
while the user has it on (`scout_on` in `db/user/settings.json`, the NODE SCOUT tab of services), again after a
minute when it ended by itself, and stops it when the service stops. The scout gets the pid of the service
(`--service`) and stops by itself when that process is gone (a crash). A scout started by hand is left alone.

### The service (being explored)

`python -m src.LAUNCHtiller services` runs the chain puzzle scanner, the mempool recorder,
the price and TAIL live scanners, the chia log archive, the catalog file watcher, Splash and the
node scout without the UI; `--unit` prints a systemd user unit for the checkout. Every 10 minutes it asks
`SCAN.refingerprint_reason` whether the fingerprints of the puzzles are to compute again (the
catalog changed: they go first, when no scanner would write the old ones back) and
`SCAN.tree_index_reason` whether the code index of the trees is to be made again (new puzzles
with an unknown mod, the catalog changed, never made) and then starts the `tree_index` job in
a process of its own (1.9 GB, about 6 minutes; at most once an hour, output in
`logs/tree_index.log`, one at a time: `db/runtime/tree_index.lock`). It also asks
`SCAN.sb_refingerprint_reason` whether the fingerprints saved with the spend bundles are to
compute again, and starts the `sb_refingerprint` job for them (about 3 minutes, output in
`logs/sb_refingerprint.log`). Every 2 minutes it asks `SCAN.puzzle_cache_reason` whether the
puzzle cache (`db/DBiller_puzzle_cache.db`) lacks puzzles or unknown mods with the stamps of now, the text of a long code, or exact per-block spend series for busy puzzles
(new puzzles, a change of the catalog or of the code) and starts the `puzzle_cache` job, in a
process of its own at a low priority (about 10 s when everything is to compute again, and
once about 45 s for the text of the long codes; output in
`logs/puzzle_cache.log`): all puzzles and unknown puzzle mods then open without classifying. It reads and checks newly arrived Splash offers right away, and re-checks the ones
not ended on chain at each new block (`SERVICES.SplashOfferJob`, see [Data and storage](data.md)). It checks the puzzle catalog too (`PUZ.check_catalog`, the
builder's `status` step in a process of its own): every 10 minutes without the network, the source
repos for new commits once a day (`CONF.CATALOG_CHECK_EVERY`, `CATALOG_UPSTREAM_EVERY`), written
in `db/runtime/catalog_status.json`; it never builds (a build changes files of the repo). One service runs at a time
(`db/runtime/services.lock`). When roto opens and none runs, it starts one in the background
(`SERVICES.SERVICE`, output in `logs/services.log`), which goes on after roto is closed. While a service that a roto started runs (this roto, or
an earlier one that was closed or crashed: roto sets `ROTOTILLER_STARTED_BY_ROTO` in its
environment and the service writes `started_by_roto` in `db/runtime/services_status.json`), the quit
banner has a third button, `turn everything off`, that stops it too (and the Splash and the node scout it runs). A
service started by systemd or by hand is not stopped by roto. Each of these jobs takes an owner lock
(`UTILS.OwnerLock`, `db/runtime/<job>.lock`): one process does it, the others show who does
(`scanned by the service (pid N): ...`, read from `db/runtime/services_status.json`) and take it over
when that process ends. A roto that does not own the mempool recorder scans the mempool only
while a view shows it, and saves nothing to the spend bundle DB. The price and TAIL live
scanners write events (`trade`, `tail_run`, `cat_minted`, `reverted`) for the last 1,000 heights
to `db/DBiller_events.db`, and the chain puzzle scanner a `reorg` when the node's main chain
changed under the blocks it counted (up to 100 deep); the service pushes them on a local TCP port (`CONF.EVENTS_PORT`) as
JSON lines.
Once a day a `maintenance` thread of the service deletes the old events, the old spend bundles
when the user turned it on, and compacts the DBs that waste space (see
[Data](data.md#maintenance-being-explored)); the storage menu shows the result.

### Memory

The service and roto run long, with many threads. Each limits glibc to two malloc arenas at start
(`UTILS.limit_malloc_arenas`, as `MALLOC_ARENA_MAX=2`): by default each thread gets an arena of its
own, which keeps the memory it freed (about 257 MB in a service of 17 threads). The catalog keeps
its code lean in memory (`CONF.load_known_puzzles`: the bytecode as bytes, the Chialisp source read
from its file when asked). The scanners' puzzle hash caches share one result per layered puzzle
fingerprint (`SCAN.shared_classification`). `python -m src.LAUNCHtiller memory_report [--pid PID]` asks
the service (or the roto of PID) what it holds: it writes `logs/memory_<role>_<pid>_<time>.txt`
(`UTILS.memory_report`: RSS, the malloc arenas and what is free inside them, the Python objects by
type, the catalog and the caches; the lines that allocate in a process started with
`PYTHONTRACEMALLOC=1`). It is asked with `SIGUSR1`, which ends a process started before memory
reports: the command checks that the process catches it.

Classifying a puzzle asks the tree hash of the same sub-programs many times. A program read with
`PUZ.hashed_program` is made of `PUZ.HashedNode`, places in its bytes read only where the code looks,
each keeping its hash (`chia_rs.tree_hash` of its bytes) once `PUZ.program_hash` asked it; chia's
`get_tree_hash` serializes the program in Python every time.

`SocketDispatcher.subscribe_once(name, event, fn)` registers a one-shot callback, keyed
by name so a screen can call it every frame without piling up duplicates.

## Data loading

Large tables are read in chunks by `WDB.DataChunkLoader` (`src/WDBtiller.py`). A loader
is built from:

- a SQLite path and table,
- a chunk size and an offset (for blocks: 50 rows, starting at the peak height),
- a fetch function, usually made by a `FetchMaker` or `make_sql_fetcher*` factory,
- optional filters such as `{'in_main_chain': 1}` and a `data_struct` that wraps rows
  (`BlockState`, `BundleState`).

UI tables ask the loader for the visible window; the loader fetches the chunks around it.

## Module map

| Module | Role |
| --- | --- |
| `UItiller.py` | Startup, main loop, header/footer |
| `SCREENStiller.py` | All screens (`screen_*`) and address loading |
| `ELEMENTStiller.py` | Widgets: tables (`create_table`, its parts `table_columns`, `table_window`, `table_move`, `draw_table_rows`; `create_tab`, the old signature), prompts, buttons, menus, banners, block band |
| `TYPEStiller.py` | State classes, `Scope`, `ScopeActions`, coin record types, `PuzzleStatus` enum |
| `KEYBOARDtiller.py` | Key decoding and default key handlers |
| `RPCtiller.py` | Sync wrappers over Chia's async RPC clients, with a whitelist of calls per service |
| `SERVICEStiller.py` | Daemon websocket client, event dispatcher, price and wallet fetchers, Splash installer and offer receiver |
| `SCOUTtiller.py` | The node scout: connects to the full nodes of the network, times them; the world map and what its screen reads |
| `WDBtiller.py` | SQLite access: cache DB, spend bundle DB, Splash offers DB, wallet DB, chunk loaders, block and mempool models |
| `PUZZLEtiller.py` | Puzzle decoding, layer unrolling, coin type detection, CLVM formatting |
| `RECOGNIZEtiller.py` | The inferred custody of a puzzle not in the catalog, read from its code (being explored) |
| `CONFtiller.py` | Config, paths, constants, catalogs, fonts, logger |
| `COLORStiller.py`, `UIgraph.py` | Every color, by use: the palette (`COLORS.RGB`, each with its role), graphs, block band, heat maps; the color pairs. `Point`, line and chart drawing |
| `HEATMAPtiller.py` | Time heat map logic: column scales and buckets, color ramps from seed colors, cursor and zoom (`HeatmapView`), the times of events and where they are (`EventSeries`) |
| `TEXTtiller.py` | Figlet font loader and renderer |
| `UTILStiller.py` | Conversions, amount formatting, binary search, `Timer`, the filter text (`parse_filter`, `filter_match`) |
| `LOGtiller.py` | Async rotating file logger |
| `PLATFORMtiller.py` | Picks the clipboard module: `LINUXtiller`, `MACtiller` or `WINtiller` |
| `SCANtiller.py` | Puzzle scanners: the live chain scanner, the full scan, the mempool scanner, the puzzle catalog of what was seen; the trees of the puzzles and the code index (`tree_index`) |
| `LAUNCHtiller.py` | The jobs started as separate processes (`full_scan`, `price_scan`, `tree_index`, ..., `services`): one subcommand each |
| `PRICEtiller.py` | CAT trades read from the spends of the node DB, for the prices |
| `CANDLEtiller.py` | Candles of a pair of assets by time frame, and the candle graph element |
| `CATNAMEStiller.py` | The names of the CATs, from Dexie and Spacescan, checked when the two agree |
| `CHIALOGtiller.py` | Archive of the chia log (rotated files copied in gzip members, with an index), the whole log in pieces for a table (`LogLoader`, and the lines of a reorg: `find_reorg`), a filter over the whole log in a pool of `spawn` processes (`LogSearch`, `search_piece`; the pool stops 30 s after the last search), the live log (`LogTail`), the events of a log heat map over the whole log (`LogEvents`, `scan_piece`: each piece read once, in the same pool; the events of the files that do not change any more are saved in `db/chia_log/events_<tab>.zst`, so the next roto reads only chia's current file; a refresh reads only the growing piece) |
| `DEXtiller.py` | Dexie/Spacescan price and order book helpers (debug screens only) |
| `HARVtiller.py` | Standalone plot-moving harvester tool, not wired into the UI |
| `DBtiller.py`, `DEBUGtiller.py` | Debug helpers |

## Adding a screen

1. Write `screen_<name>(stdscr, keyboardState, screenState, fullNodeState, figlet=False)`
   in `SCREENStiller.py`. Start with `screenState.activeScope`, `main_scope`, and set
   `screenState.scope_exec_args`.
2. Create widgets with `ELEMENTS.create_*`, passing `main_scope` as parent. They build
   their scopes on first call.
3. Add a `(name, handler, ScopeActions.activate_scope, keyboard_exec_or_None)` tuple
   to a menu, such as `menu_items` in `screen_full_node`.
4. Do slow work in a thread and append it to `screenState.running_threads` (under
   `screenState.lock`) so the loading indicator shows.
