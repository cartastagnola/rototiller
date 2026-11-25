# Usage

Rototiller opens on an intro splash. Press `Enter` to reach the main menu. Every screen
shows its own key hints in the footer.

## Screen map

```
intro
└── main menu
    ├── full node
    │   ├── blocks                          block explorer: node status, block band, block detail
    │   ├── blocks and vdf chains           the blocks with their VDF chains
    │   ├── mempool                         the spend bundles waiting in the mempool
    │   ├── search puzzles and addresses    search by address, puzzle hash or coin id
    │   │   ├── address viewer              coins of one address/puzzle hash
    │   │   │   └── coin record             one coin, its puzzle and its type
    │   │   └── coin record                 when the search value is a coin id
    │   ├── address_watchlist               saved addresses
    │   │   └── address viewer
    │   ├── reorgs                          the forks seen by the node
    │   └── log heat map                    the chia log as a time heat map
    ├── cacheDB                             addresses saved in the cache DB, their size
    └── puzzles
        ├── chain scanners                  the scans of the chain: full, live, mempool, prices, TAILs
        ├── all puzzles                     every layered puzzle seen, with its classification
        │   └── puzzle                      one layered puzzle: structure, tree, spends, example spend, edit
        ├── unknown puzzle mods             puzzle mods not in the catalog, the closest catalog puzzle
        │   └── puzzle mod                  its code beside a catalog puzzle, the layered puzzles it is in
        ├── compare trees (debug)           the current system beside the tree system
        ├── lists                           families, puzzle types, custodies, issuances, projects
        └── known CATs                      the CATs with a name, their prices
```

The main menu also has three test screens (menu test, candle test, block colors test), to be
removed.

With `DEBUGGING = True` in `src/CONFtiller.py` the main menu also lists **wallet**,
**harvester analytics**, **dex** and **tabs**, and **full node** shows **blocks**,
**mempool** and **spend bundles** instead. These screens are unfinished.

## Global keys

Keys depend on the mode of the focused element. Lists and buttons are in *visual* mode;
text prompts switch to *insert* mode when selected.

| Key | Visual mode | Insert mode (prompt) |
| --- | --- | --- |
| `↑ ↓ ← →` or `k j h l` | Move the selection | `← →` move the text cursor |
| `Enter` | Open or confirm | Submit the prompt |
| `Esc` | Go back one level | Leave the prompt |
| `q` | Quit | Types `q` |
| `y` | Copy the selected value (needs `wl-clipboard`, `xclip` or `xsel` on Linux) | — |
| `p` or `ctrl-v` | Paste | `ctrl-v` pastes |
| `d`, `Delete`, `Backspace` | Delete (where supported) | Delete a character |
| `0` or `Home` | Jump to the chain peak (block band) | — |
| `/` or `ctrl-f` | Go to the search prompt (screens with one, like known CATs) | `/` types `/` |
| `F` | Big (figlet) font in the menus, on or off | Types `F` |

`Esc` is set to a 25 ms delay so it feels instant. Under tmux, rototiller tries to set
`escape-time` to 25 as well.

## Blocks

The top bar shows the peak height, chain time and local time. Below it:

- **Go to block** prompt: a height (`0` to peak) or a 64-character header hash, with
  or without `0x`.
- **Block band**: recent blocks next to projected mempool blocks, ordered by fee per
  cost. `←`/`→` move along the chain; `0` or `Home` returns to the peak. The band
  follows new blocks only while it sits on the peak.
- **Node status**: sync state, peak height and hash, previous hashes, estimated
  network space and difficulty.
- **Block detail**: the selected block. `Enter` on the band moves focus into it and
  `Esc` returns to the band.

The mempool is in the full node menu. The other spend bundle screens (watch later, the
archive) are only reachable in debugging mode.

## Search puzzles and addresses

| Field | Accepts |
| --- | --- |
| Search | An `xch1…` address or a 32-byte hex value (puzzle hash or coin id) |
| Start height / End height | Integers. Empty means 0 and 2³²−1. |
| `remove_spent_coins` | Toggle: hide spent coins |
| `remove_self_transactions` | Toggle: hide coins sent from the address to itself |
| `search_button` | Run the search |

A hex value that matches a coin id in the node DB opens the **coin record** screen.
Anything else is treated as a puzzle hash and loads its coins below the form. Invalid
input shows an error next to the search button.

Searching the node DB can take a while for busy addresses. Running background loads show
in the top-right corner as `<task name> - loading...`.

## Address viewer

Six tabs, switched with `←`/`→`: **inbound** and **outbound** coins, **puzzle** (its layers),
and the coins hinted to the address: **CAT**, **NFT** and **other**.

| Key | Action |
| --- | --- |
| `s` | Toggle hiding spent coins |
| `t` | Toggle hiding self transactions |
| `i` | Outbound tab only: show sibling coins (outputs that did not go to this address) |
| `w` | Save the address to the watchlist (opens a banner for name and notes) |
| `Enter` on a coin | Open its coin record |

The viewer reloads automatically when the node reports a new block.

## Address watchlist

The watchlist is the CSV file `db/address_watchlist.csv`. Each line holds an address, a
name and notes; lines starting with `#` are ignored. Notes with commas need single quotes.

```csv
#address, name, 'some notes'
xch1lv34uumcyg892zrv35rhrx87hu5nx87em7zcag5nc2vjecupkdzspc9xn6, ACH, 'exchange wallet'
```

You can edit the file directly or add entries with `w` in the address viewer. `Enter`
on a row opens the address viewer.

The watchlist addresses are followed: on every new block the cache brings them up to date in
the background (balance, coin counts, memos). See [Data and storage](data.md).

## Coin record

Shows a coin's parent, puzzle hash, amount, confirmed and spent heights, and its detected
type (standard, CAT, NFT, ...). For spent coins it decodes the puzzle reveal and lists
each puzzle layer. See [Puzzle recognition](../resources/puzzles/README.md).
