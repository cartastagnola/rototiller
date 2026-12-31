# Data and storage

Rototiller reads chain data from three places and keeps its own files and SQLite DBs in `db/`
(and the wallet DB in the repo root). Nothing is ever written to the node's own database.

## Data sources

| Source | Access | Used for |
| --- | --- | --- |
| Node blockchain DB | SQLite URI `file:<database_path>?mode=ro` (`CONF.DB_BLOCKCHAIN_RO`) | Blocks (`full_blocks`), coins (`coin_record`), hints |
| Full node RPC | `RPCtiller.call_rpc_node(method, **kwargs)` | Health check, chain state, network info, mempool, puzzle reveals, memos |
| Daemon websocket | `SERVICEStiller.DaemonWebSocketClient` | `block` and `get_blockchain_state` events |

Reading SQLite directly is what makes address search fast: a query on `coin_record` by
`puzzle_hash` instead of paging through RPC.

### RPC wrappers

`call_rpc_node`, `call_rpc_wallet_with_output` and `call_rpc_daemon` run the async Chia
clients with `asyncio.run()`, so each call opens and closes a connection. Only methods
listed in the `rpc_calls_*` dicts in `src/RPCtiller.py` can be called. Each entry names
the response key to return:

```python
rpc_calls_full_node = {
    "get_blockchain_state": ["blockchain_state"],  # returns response["blockchain_state"]
    "get_network_info": [],                        # returns the whole response
    ...
}
```

To use a new RPC method, add it to the right dict first.

## Local files

| File | Purpose |
| --- | --- |
| `db/user/address_watchlist.csv` | Saved addresses: address, name, notes |
| `db/user/coin_watchlist.csv` | Saved coins: coin id, name, notes |
| `db/user/cat_watchlist.csv` | Saved CATs: asset id, name, notes |
| `db/user/settings.json` | The choices made in the screens (see Configuration constants) |
| `db/DBiller_cached_blockchain.db` | Per-address cache built from the node DB plus RPC |
| `db/DBiller_spend_bundles.db` | Every bundle the mempool recorder sees, and the lists such as "watch later" (see below) |
| `db/DBiller_puzzles.db` | The puzzles seen on chain: one row per layered puzzle fingerprint, its spends and an example (`CONF.DB_PUZZLES`, `SCANtiller`); its tree, the unknown puzzle mods and the results of the code index (`tree_index`) |
| `db/DBiller_full_node.db` | What roto works out from the node DB and keeps between runs, e.g. the forks (`CONF.DB_FULL_NODE`) |
| `db/DBiller_cat_names.db` | The names of the CATs from the name sources (`CONF.DB_CAT_NAMES`, `CATNAMEStiller`) |
| `db/DBiller_prices.db` | The CAT trades read from the spends (`CONF.DB_PRICES`, `PRICEtiller`) |
| `db/DBiller_tails.db` | The TAILs that ran on chain and the spends that ran them (`CONF.DB_TAILS`, `SCANtiller`; being explored) |
| `db/DBiller_puzzle_cache.db` | The puzzle cache: the classification of each puzzle of the puzzles DB and what each strategy says of each unknown puzzle mod, the disassembled text of the long codes (8 KB or more), and exact `zstd`-compressed per-block spend series (`spend_series`) for busy puzzles (`>= 10,000` spends, used by the puzzle detail `SPENDS` heatmap at full per-block precision), with a stamp of what they depend on (the catalog files, the names of the unknown layered puzzles, the behaviour hints, the code of `PUZZLEtiller`, `RECOGNIZEtiller`, `SCANtiller`, `CONFtiller`, `TYPEStiller`, and for the mods the last run of `tree_index`): a row with another stamp is not used. Kept by the service (`puzzle_cache` job), read by all puzzles and unknown puzzle mods, which save what they compute themselves (`CONF.DB_PUZZLE_CACHE`, `SCAN.fill_puzzle_cache`). Only results that can be computed again: it can be deleted at any time |
| `db/DBiller_splash_offers.db` | The offers received from Splash, their state (active, taking, taken, cancelled, expired), their coins and the bundle that ended them (`CONF.DB_SPLASH`; see below) |
| `db/DBiller_nodes.db` | The node scout (`CONF.DB_NODES`, `SCOUT.scout_*`): `nodes`, every address it knows (version, blocks behind, ping, delay, when it was seen and timed, its uptime over a day, a week and a month, when another node last saw it, when to dial, look and time it again), and `node_blocks`, the blocks it scored (farmer, the first node to announce it, the lead on the second, how many nodes, whether it has paid transactions). What is older than 30 days is deleted; only the blocks of the last 7 days say who is first and which nodes are doors |
| `db/runtime/scout_status.json`, `db/scout_ssl/` | What the running scout does, every 10 s, for its screen (`CONF.SCOUT_STATUS`); its own certificate, so its node id is not the one of your node (`CONF.SCOUT_SSL_DIR`) |
| `db/splash/` | Splash's own files: `identity.json` (its peer id) and `splash.log` (all it prints, trimmed past 10 MB) (`CONF.DB_SPLASH_DATA`) |
| `db/DBiller_events.db` | The events of the live scanners: trades, TAIL runs, new CATs, reverted ones, kept 30 days (`CONF.DB_EVENTS`; the service, being explored) |
| `db/runtime/*.lock` | The owner of each live job: `live_scan`, `mempool_record`, `price_live_scan`, `tail_live_scan`, `chia_log_archive`, `scout`, and `services` (the service itself) (`UTILS.OwnerLock`: the pid and role of the process) |
| `db/runtime/services_status.json` | The status of the service's jobs, every 5 s, for roto's screens (`CONF.SERVICES_STATUS`), and `started_by_roto` |
| `db/runtime/catalog_status.json` | The last check of the puzzle catalog: the state of each source, why it is to assemble, when the source repos were checked (`CONF.CATALOG_STATUS`, `PUZ.check_catalog`) |
| `db/puzzles/` | The local puzzle data, not in git: `puzzle_harvesting/` (the puzzles not in the catalog), the catalog builder's `repo_sources/` (clones) and `build/`, the `chain_scan/` outputs (`behaviour.json`, read for the behaviour hints) (`CONF.PUZZLE_DATA_DIR`; see `resources/puzzles/README.md`) |
| `db/runtime/maintenance.json` | The last daily maintenance of the service (time, result), the last compacting of each DB, and daily `size_history` snapshots for 7-day growth (`CONF.MAINTENANCE_FILE`; being explored) |
| `db/DBiller_wallets.db` | Wallet DB (`CONF.DB_WDB`). Only used by the disabled wallet code; kept in `db/` to review when building the wallet |

All local SQLite connections from `WDB.get_connection()` use WAL mode, so the UI can
read while loader threads write.

## Blockchain cache (`DBiller_cached_blockchain.db`)

Schema version 0, created by `WDB.create_cache_blockchain_db()`.

| Table | Key | Content |
| --- | --- | --- |
| `cached_DB_version` | `key` | `('version', 0)` |
| `cached_address_info` | `puzzle_hash` | `last_height`, `balance`, total and unspent coin counts, total and unspent hinted counts, `last_opened` |
| `cached_coin_record` | `coin_name` | Coin fields from the node (`confirmed_index`, `spent_index`, `coinbase`, `puzzle_hash`, `coin_parent`, `amount`, `timestamp`) plus `parent_puzzle_hash`, `child_count`, `coin_type`, `coin_type_metadata` (for example a CAT tail), `full_memo`, `hint`, `record_type` |
| `cached_memo_progress` | `puzzle_hash` | `last_confirmed_index` reached by the memo fetcher |
| `cached_followed` | `puzzle_hash` | The addresses kept up to date by `WDB.CacheUpdater` |
| `cached_hint_addresses` | `puzzle_hash` | `hints`: the puzzle hashes the coins of the address are hinted to (32 bytes each, joined), read up to `height`; only for an address where reading them all takes over a second (`SCREENS.load_hint_addresses`), then only its new coins are read |
| `cached_hinted_puzzle_type` | `puzzle_hash` | A puzzle hash that coins hinted to an address use, read once from the node: `puzzle_reveal` (its own puzzle, or with `reveal_of_parent` 1 a coin parent's until a coin of it is spent), `metadata` (the CAT tail or NFT launcher id), `verified` (the CAT hint checked); its type and label are computed when shown (`WDB.classify_hinted_reveal`). `puzzle_type` and `layered_name`: as classified when saved, for older rotos; a row without a reveal (before 2026-12-04) is read again |
| `cached_sync_state` | `id` (one row) | The last block the updater processed (height, header hash) |
| `cached_sync_history` | `height` | The last 200 processed blocks, to find where a reorg forked |
| `cached_fixes` | `name` | The one-time corrections already run on this cache (`CacheUpdater.fix_once`) |
| `cached_build_requests` | `puzzle_hash` | Addresses another roto asked the cache queue for, taken by the process that runs it |

`record_type`: 0 a coin of a cached address (`NORMAL`), 1 a coin it created (`CHILD`, for
OUTBOUND), 2 a **phantom** (`PHANTOM_SPENT`): a coin of the address spent without creating
any coin itself (its value left through another coin of the same bundle, or as a fee), so
OUTBOUND shows it too (`i`, "sibling coins"). Its id is made up, its timestamp is the time of
the main chain block where it was spent. A `NORMAL` row with `child_count` empty is still
waiting for its details. A `CHILD` row has no details (no hint, memo or child count): the coin
view reads its hint from the node (`hints`).

Indexes cover `puzzle_hash`, `parent_puzzle_hash`, `confirmed_index`, `spent_index`,
`coin_type`, `coin_type_metadata` and `coin_parent`.

### How the cache fills

The first time an address is opened (search, the watchlist, a link), it joins the **cache
queue** (`WDB.CacheUpdater`). The queue is one table of addresses (`AddressJob`: the stage, where
it is, how far) and one worker that does one chunk at a time, of the next address:

- the address on screen first (the viewer calls `focus_on` while it draws it), then by stage:
  every address gets its coins before any gets its details, and the details before the memos;
  in turns between the addresses of a stage (the one served least recently). A big address
  never keeps the others waiting: each one moves a chunk at a time.
- a new block first of all: the daemon callback only marks it, the worker makes the pass.

An address goes through three stages (`CacheStage`), newest coins first:

1. **Coins** (`FetchMaker.coins_chunk`, 500 in the first chunk, to show them at once, then 20,000 a chunk): its `coin_record` rows as they are,
   read by the node's `rowid` (in the order of the heights), so the viewer shows them after
   seconds even on an address with a million coins.
2. **Details** (`FetchMaker.details_chunk`, 5,000 a chunk, `cache_coins_details`): the parent's
   puzzle hash, the hint, the children and the phantoms, read with joins for the whole chunk,
   in 8 threads (`read_node_parts`: from the disk each coin is a wait, and a disk serves many at once)
   (one query per coin took an hour on a million coins; this takes minutes). A coin without
   details has `child_count` empty. Then the children it sent are read again
   (`rescan_children`), the address is **followed** (`cached_followed`, not for a link) and its
   balance and counts are stored (`refresh_cache_address_info`): each new block changes them
   (`CacheUpdater.apply_deltas`), so the viewer does not ask the node for them again.
3. **Memos** (`FetchMaker.memo_chunk`, about 2,000 coins a chunk, whole heights): each coin's
   memos come from its parent's spend (the `CREATE_COIN` with its puzzle hash and amount,
   `WDB.memos_from_spend`). The spends come from the node DB (`WDB.block_spends`: each block
   read once, with the generators it refers to); a block that can not be read goes through the
   node RPC (`get_puzzle_and_solution`, three times slower). They are stored as a JSON list of
   hex strings (`0x...`, `WDB.memo_to_text`) in `full_memo` (older rows have the Python text of
   the bytes, `b'...'`: `WDB.full_memo_items` reads both); no memos is `[]`.
   `cached_memo_progress` is the height up to which every coin was tried: it moves when the
   pass ends, so a coin whose memos were not found is not tried again.

The viewer reads the progress of its address when it draws (`job_state`, shown next to the tabs:
"building cache", "adding details", "reading memos") and reloads its tables when it moves
(`follow_cache_build`). Nothing about the queue is saved: at startup it is rebuilt from the
cache (the watchlist addresses not followed, the followed ones whose memos are not all tried); a
stopped build goes on where it was.

One process runs the queue (`db/runtime/cache_queue.lock`); another roto writes the addresses it opens
in `cached_build_requests` for it, and reloads its tables every 15 s. When the owner quits, the
next process takes the queue. An address not followed (opened from a link, or its build failed) is
built again each time it is opened.

On every new block, the pass reads the coins created and spent in the new blocks for all the
followed addresses at once (at most 100 blocks a pass, `cache_coins_details` per address), then
the memos of their new coins. After a reorg it rolls back to the last processed block still in
the main chain (`cached_sync_history`, 32 blocks when none is), reads the new chain and
recomputes the balances. The one-time corrections of caches built by older code run when a
process takes the queue (`cached_fixes`).

To reset the cache, quit rototiller and delete `db/DBiller_cached_blockchain.db`.

## Spend bundle DB (`DBiller_spend_bundles.db`)

Every bundle the mempool scanner sees is saved (version 3, `PRAGMA user_version`). A block keeps
the spends but not their bundles: only the mempool says which spends went together.

| Table | Content |
| --- | --- |
| `spend_bundles` | Bundle hash (the tx id), first and last seen, status (`pending`, `confirmed`, `conflict`, `replaced`, `expired`), block height, fee, cost, aggregated signature, `replaced_by`, `trimmed`, `keep`; what the bundle is, once `classified`: `pattern_id`, `spends`, `solution_actions` (the solution action ids) |
| `coin_spends` | One row per spend: `spend_index` (its place in the bundle, from 0: the order changes the bundle hash), coin id, parent, puzzle hash, amount, the puzzle as a tree of puzzle mods and args (`puzzle_tree`, or `puzzle_full` when the tree does not rebuild it), solution, layered puzzle fingerprint, `solution_actions` (what the spend does: the solution action ids, `:n` after one it runs n times, `forge_add_liquidity forge_swap:3`; empty for most spends) |
| `puzzle_mods` | The reusable part of the puzzles (what is left after uncurrying), stored once |
| `created_coins` | The coins a full row creates (coin id, puzzle hash, amount) |
| `spend_bundle_group_names` | Group names, for example `watch later` |
| `spend_bundle_groups` | Group membership of bundles, with the `name` the user gave the bundle when adding it (e.g. to watch later) |
| `bundle_patterns` | The patterns of the bundles, stored once: the fingerprints of a pattern and the solution action ids of its bundles (`SCAN.pattern_key`), not their labels, which can be renamed |
| `bundle_solution_actions` | The solution actions of each bundle, a row per action: its id and `times`, how many times the bundle runs it (the sum of its spends); for the `solution action` filter |
| `pattern_stats` | The counts of each pattern for the patterns view (bundles, never confirmed, with a fee, first and last seen), kept by triggers on every write to `spend_bundles`, so opening the view reads one row per pattern instead of counting every bundle, whatever their number. A delete of the oldest or the newest bundle of a pattern marks its row `dirty`: the next read looks its first and last seen up again. Also the name of the pattern (`SCAN.pattern_label`) and the stamp of the catalog files it was made with (`SCAN.pattern_labels_stamp`): made again when they change. A deleted pattern takes its row with it |
| `pattern_group_medians` | The median fee of each row of the patterns view (the patterns with one name), and how many bundles had a fee when it was computed: computed again, on the index on `(pattern_id, fee)`, when that changed by more than 1% (`WDB.MEDIAN_STALE`; under 100 bundles at every change) |
| `solution_action_stats` | The same counts and median per solution action, and `times`, how many times the bundles ran it (no screen shows it yet), kept by triggers on `bundle_solution_actions` and `spend_bundles` |
| `sb_meta` | `pattern_stats`: the version of the kept statistics and their triggers (another one: built again, once: a full count); `solution_action_rules`: the stamp of the rules (`spend_path_overrides.json`) the bundles were classified with; `fingerprint_stamp`: the catalog and unroll the saved fingerprints come from; `recorder_stamp`: the one of the process that records; `refingerprint_run`: the one of an `sb_refingerprint` run not finished |
| `sb_refingerprint_hashes` | While `sb_refingerprint` runs: the puzzle hashes it has worked out (so a stopped run goes on); empty after it |

What a bundle is (its pattern, its spends, its solution actions) is computed once and stored
(`SCAN.classify_saved_bundles`): the spend bundles view reads the kept statistics (above: a few
ms, whatever the number of bundles), classifies the new bundles, reads them again, and a page of the
newest bundles (`WDB.bundle_page`, how many there are from the statistics), not every spend. The
column filters of **all spend bundles** are done by the database: pattern, status (on the index
on `(status, first_seen)`) and solution action by an index; a part of a height or of a hash (any
case) on the ids of an index first, then the rows of those that fit in the page. A whole address
or 64 hex characters in the `search:` (`WDB.bundles_of_search`) are found by indexes too: the bundle
hash; the coin id and puzzle hash indexes of `coin_spends` and `created_coins`; the coins of the
puzzle hash and those hinted to it from the node DB (`coin_record`, `hints`). A trimmed bundle no
longer has its created coins: the parents of the coins are read from the node DB and found among
the coins it spent. The ids found go in a temporary table, which the page reads. Only the
text of the `search:` prompt reads every bundle of the selection, and checks it in Python. The
three screens of the view share one copy of the groups in memory (`SCAN.SAVED_GROUPS`): a screen
draws the last one at once and asks a new one after 60 s or a change of watch later; it is read
once a few seconds after the start (`SCAN.warm_saved_groups`), so the first open finds it. A bundle is classified again when it gets its
solutions back, and every bundle when the rules change (another stamp). The patterns no bundle
has any more are deleted after a classification.

The fingerprint of each spend is the one the recorder had. After a new catalog or unroll the
`sb_refingerprint` job fingerprints every saved spend again (`SCAN.sb_refingerprint`), as
`refingerprint` does for the puzzles DB: a puzzle hash is one puzzle, so it works out one
fingerprint per puzzle hash, from a full spend or from a block of the node DB for a trimmed one
(about 3 minutes for 415,000 spends), changes only the spends that differ and classifies their
bundles again. The service starts it when `fingerprint_stamp` is not the catalog's
(`logs/sb_refingerprint.log`); it waits while another process records with another catalog
(`SCAN.sb_refingerprint_blocker`).

A **full** row keeps the puzzles, the solutions and the created coins. Once a bundle is confirmed
more than 32 blocks deep (`WDB.SB_TRIM_DEPTH`), the scanner checks it against its block (same
solutions, same rebuilt bundle hash) and **trims** it: the coin ids in order, the signature, the
fingerprints and the solutions stay; the node DB has the rest (`SCAN.saved_spend_bundle` rebuilds
it). A trimmed spend keeps its solution (`WDB.sb_keeps_solution`) except plain XCH held by a key
that signs quoted conditions: nearly all the spends and the bytes, with nothing in it but
conditions. Every other solution stays, because it says what the spend does (its solution action,
`SCAN.spend_solution_actions`), plain XCH that runs a program included. `trimmed` is 2 for these rows
(`WDB.SB_TRIMMED`); 1 (`SB_TRIMMED_ALL`) for a bundle trimmed before 2026-12-04 without its
solutions, until the `sb_solutions` job reads them back from the node
(`SCAN.backfill_trimmed_solutions`). A coin spent with another solution makes it `conflict`, kept
whole. Bundles in a group (`keep`) are never trimmed.

Nothing is deleted by itself unless the user picks a keep policy that deletes (setting
`spend_bundles_keep`, storage → spend bundles DB, `WDB.SB_KEEPS`): keep everything (the default),
delete the bundles that never reached the chain, or delete every bundle, after 1 week, 1 month (the
default, `CONF.SB_KEEP_DAYS`) or 1 year (`spend_bundles_keep_days`, `WDB.KEEP_AFTERS`), by
`first_seen`. Without the setting, the old switch `spend_bundles_delete_old` on means the never
confirmed after 1 month (`WDB.sb_keep`). The daily maintenance of the service applies it; the
screen applies it at once with `delete now`, and `clear the whole DB` deletes every bundle
(`WDB.delete_spend_bundles`, 2,000 per transaction, with their spends and created coins), each
then compacts the file. A bundle in a group (`keep`) is never deleted;
taking it out of its last group (`WDB.remove_spend_bundle_from_group`) clears `keep`.

## Splash offers DB (`DBiller_splash_offers.db`)

Every offer Splash posts to roto's hook is saved once (`WDB.save_splash_offer`, the key is a
SHA-256 of the offer string; a repeat counts in `sightings` and moves `last_seen`). The service then
gives it a state (`SERVICES.SplashOfferJob`, a thread: reads and checks newly arrived offers as they come in, and re-checks open/recent ones at each new block and at least every minute):

- **read** once (`WDB.read_new_splash_offers`, in a worker process: chia's offer code panics in a
  thread): its coins in `splash_offer_coins` (the coins whose spend ends it,
  `Offer.get_cancellation_coins`), what it gives and asks in `offered` and `requested`
  (`[[asset, kind, amount]]`, `xch` or the asset id, amounts in mojos), its expiry in
  `expires_height` and `expires_time` (the smallest of its coins; a relative expiry is not read),
  and the `nonce` of its requested payments.
  An offer that can not be read is `unreadable`. The first time it
  reads every offer saved before: about 2 minutes for 17,000 offers;
- a **partial offer** (CHIP-0052, `partial1...`) is read by `PUZ.read_partial_offer`: its text has the
  terms and the parent of its coin, and the puzzle hash is computed from them (a 1-of-n of the partial
  puzzle and the maker's). Its coin goes in `partial_coin`, the whole amount and its cost in `offered`
  and `requested`. Every fill spends the coin and makes it again with the rest: the check follows
  the coins (`WDB.follow_partial_offer`) and saves what is left in `amount_left`; the offer is
  active until the last coin is spent, `taken` when its solution reveals the partial puzzle
  (`PUZ.is_partial_fill`), `cancelled` when it reveals the maker's (a claw-back). The ones saved
  as `unreadable` before are read once (`SPLASH_READ_VERSION`, the `user_version` of the DB);
- **checked** on chain (`WDB.check_splash_offers`), the ones not ended, and the ones that ended in
  the last 32 blocks (`WDB.SPLASH_RECHECK_BLOCKS`: a reorg can undo it): when one of its coins
  was spent before its expiry (`closed_height`), `WDB.splash_close_kind` tells how: `cancelled`
  when a coin is still unspent or they were spent in different blocks (taking an offer spends
  them all in one bundle); when they were all spent in one block, `taken` if a spend of that block
  carries the offer's nonce (the taker's settlement payment, read from the block generator with
  `SCAN.spends_at_height`), else `cancelled` (also when another offer of the same coins was
  taken); `closed` when it can not tell (no nonce, the block not read). Comparing the maker's spend
  with the offer's does not work: a CAT spend changes when the taker's spends join it. `expired`
  when the tip passed its expiry height or time, else `active` (also while its coins are not on
  chain yet). `ended_at` is the time of the block that ended it, or of its expiry. A check of the
  active ones takes a few milliseconds; on 17,058 offers: 434 taken, 1,425 cancelled, 15,127
  expired, 71 active;
- **linked** to its bundle (`WDB.link_splash_bundles`): an ended offer gets in `bundle_hash` the
  confirmed bundle of the spend bundle DB that spent one of its coins at `closed_height`, tried
  again for 32 blocks (`SPLASH_BUNDLE_LINK_BLOCKS`: the mempool recorder marks a bundle confirmed
  when it reads the block). About 1 in 10 is never found, a bundle the recorder did not see
  (on 17,058 offers: 89% of the cancelled, 79% of the taken). A bundle deleted later leaves the link;
- **taking** (`WDB.mark_splash_takings`, every 5 s between two blocks): an active offer with a coin
  spent by a pending bundle of the spend bundle DB that carries its nonce is `taking`, with that
  bundle; when the bundle leaves the mempool without a block (replaced, conflict, expired) the
  offer is `active` again. A pending cancel leaves it active: the block tells.

The keep policy (setting `splash_offers_keep`, storage → Splash offers DB): keep everything (the
default), keep only the active offers, or delete the ended offers after 1 week, 1 month (the
default, `CONF.SPLASH_OFFERS_KEEP_DAYS`) or 1 year (setting `splash_offers_keep_days`,
`WDB.KEEP_AFTERS`: taken, cancelled, closed and expired by `ended_at`, unreadable by `last_seen`). The search of the saved offers (`WDB.load_splash_offers`) finds a ticker in what an
offer gives or asks: the screen turns it into the asset ids of the CATs with that ticker (the CAT
names DB); the tickers are not saved with the offers, so a name corrected later is found at once.
The side words `gives:`, `asks:` and `pair:` (`WDB.split_splash_sides`) match `offered` and
`requested`, the asset selector of the screen too (`uses`: given or asked); its list is the assets
of `offered` and `requested`, XCH and the CATs, with the offers of each (`WDB.splash_offer_assets`,
JSON functions of SQLite, ~1 s for 17,000 offers, again every 5 minutes); the fee of an offer is read from its bundle in the spend bundle DB
(`WDB.splash_bundle_fees`), not saved with it. The
daily maintenance applies it (`WDB.delete_splash_offers`, 2,000 per transaction, with their coins);
the screen applies it at once with `delete now`, or deletes every offer with `clear the whole DB`
(the `all` delete, not a policy), then compacts the file.

## Maintenance (being explored)

Once a day (`CONF.MAINTENANCE_EVERY`), in a thread of the service: the events older than 30 days
are deleted, the spend bundles by age when the user turned it on, the Splash offers by their keep
policy, then every DB of `db/` that
has more than 25% and more than 50 MB of reclaimable space (`COMPACT_SHARE`, `COMPACT_MIN_BYTES`) is compacted with
a VACUUM (`WDB.compact_db`). The reclaimable space is the free pages plus the empty space inside the pages
(`WDB.db_space`, from `dbstat`, which reads every page: the tables and indexes of a DB in 4 threads):
a trimmed spend bundle row is rewritten smaller in place and leaves a hole. The storage screens show the
sizes at once and this space when it is measured; it is measured again only when the DB changed, at
most every 10 minutes (`WDB.db_waste`), or with `r` in disk use overview. The cache DB is never compacted by the service (a VACUUM of 4 GB takes about a
minute and as much free disk again): `c` in storage → disk use overview does it by hand. A VACUUM holds the
write lock while it runs; a writer waits up to `SQL_TIMEOUT`. Last, the Splash log
(`db/splash/splash.log`, all that Splash prints, never read by roto) past 10 MB keeps only its last
2 MB (`CONF.SPLASH_LOG_MAX`, `SPLASH_LOG_KEEP`, `UTILS.trim_log`, in place: Splash goes on writing
at its end); the service trims it also when it starts Splash.

## Configuration constants

Set in `src/CONFtiller.py`. There is no config file of rototiller's own; the choices made in
the screens are kept in `db/user/settings.json` (`CONF.load_setting`, `CONF.save_setting`):

| Setting | Meaning |
| --- | --- |
| `block_band_palette` | Palette of the block band (`ELEMENTS.BLOCK_FULLNESS_PALETTES`), default `light mint` |
| `services_configured` | Set to `true` after confirming the 2-page services setup wizard |
| `service_background` | Run the detached background service (`LAUNCHtiller services`), default on |
| `service_live_scanners` | Run the live puzzle, TAIL, price, mempool, and Splash offer scanners, default on |
| `service_chia_log_archive` | Compress rotated Chia `debug.log` files into `db/chia_log/`, default on |
| `service_online_metadata` | Fetch CAT names (1 h) and check upstream catalog repos (24 h), default on |
| `splash_autostart` | The service starts Splash (set in setup wizard, SPLASH tab, or install) |
| `scout_on` | The service runs the node scout (the NODE SCOUT tab of services), default off |
| `cache_db_keep` | What the daily maintenance keeps of the cache blockchain DB: `everything` (default), `watchlist`, `unused` (non-watchlist addresses not opened in `cache_db_keep_days`) |
| `cache_db_keep_days` | The time of the cache DB `unused` policy: 7, 30 (default) or 365 |
| `splash_offers_keep` | What the daily maintenance keeps of the Splash offers: `everything` (default), `active`, `days` (the ended ones, for `splash_offers_keep_days`); rows with `keep = 1` (offer watchlist) are kept by policies |
| `splash_offers_keep_days` | The time of the `days` policy: 7, 30 (default) or 365 |
| `spend_bundles_keep` | What the daily maintenance keeps of the spend bundles: `everything` (default), `never_confirmed_old`, `old` (every bundle), both for `spend_bundles_keep_days` |
| `spend_bundles_keep_days` | The time of a spend bundle policy by age: 7, 30 (default) or 365 |
| `spend_bundles_delete_old` | Old switch, read only when `spend_bundles_keep` is not set: on means `never_confirmed_old` |

| Constant | Default | Meaning |
| --- | --- | --- |
| `logging_level` | `"DEBUG"` | Minimum level written to `logs/debug.log` (`DEBUG`, `INFO`, `ERROR`) |
| `log_file_max_size` | 10 MB | Log rotation size |
| `SQL_TIMEOUT` | 10 s | SQLite busy timeout |
| `ADD_PREFIX` | `xch` | Address prefix; testnet (`txch`) is not detected yet |
| `XCH_MOJO`, `CAT_MOJO` | 10¹², 1000 | Mojos per XCH and per CAT unit |
| `BLOCK_MAX_COST` | 11 000 000 000 | Used to fill projected mempool blocks |
| `FIGLET` | `True` | Use figlet fonts for big titles (`F` switches it while roto runs) |
