# rototiller

Rototiller (roto) is a terminal UI for a Chia full node: look into blocks, coins, puzzles, CATs and offers without leaving the terminal.
It reads the node's database (read-only), talks to the node over RPC, and draws with **ncurses**.

![The blocks screen: the last blocks, the mempool and the state of the node](docs/images/blocks.png)

## Status

Garbage in → garbage out.  
This code is alpha. Like… *pre-alpha*. A **very deep pre-alpha**.

## What works today

![Four screens: every puzzle seen on chain, the heat map of the spends of a puzzle, the CATs, the candle graph of the price of a CAT](docs/images/screens.png)

- **Full node:** blocks, mempool, spend bundles, search by address or coin id, a watchlist, the live log, and heat maps of the reorgs, errors and warnings.
- **Puzzles:** every puzzle seen on chain, split into its layers, with our attempt to say what it is (below).
- **CATs:** every CAT, named or not, its price from the trades on chain, its TAIL, a watchlist.
- **Offers:** the offers received from **Splash**, saved and searchable.
- **Services:** the jobs that go on in the background, also after roto is closed: chain scanners, Splash, node scout (which full nodes hear the new blocks first).
- **Storage:** the disk use of every DB, what to keep and for how long.

There is some code for wallet interaction, but it is **disabled** in this version.

## The puzzle catalog

Every coin on Chia is locked by a puzzle, a small program. The catalog is our attempt to classify these puzzles: what a coin is, and who can spend it.
It is a work in progress: names can change, and some are wrong.

1. **Code:** we collect the source code of known puzzles (over 5,300, from 47 sources, in Chialisp and Rue) and build it, to get the hash of each puzzle. Roto peels a coin's puzzle into its layers and looks up each one by its hash.
2. **Overrides:** where the code is not enough, a name or a value is written by hand, or by an AI. Each one says who wrote it, and whether a person has checked it.
3. **Guesses:** for the puzzles nobody knows, roto gives hints (similar code, what their spends do) and prepares packs of them for an LLM. A guess is never applied by itself: a person decides.

More: [how puzzles are classified](docs/classification.md), [how the catalog is built](resources/puzzles/README.md).

## Installation

You need:

- Linux
- a Chia full node, running and synced on the same machine (tested with **Chia 2.5.4** and **2.5.7**)
- [uv](https://docs.astral.sh/uv/getting-started/installation/), or Python 3.12
- a terminal of at least 80x24
- to copy and paste: `wl-clipboard` (Wayland), `xclip` or `xsel` (X11)

```bash
git clone https://github.com/cartastagnola/rototiller.git
cd rototiller
./roto
```

Or take a release: download the source code of the last one from the [releases](https://github.com/cartastagnola/rototiller/releases),
unpack it, and run `./roto` in its folder.

The first time, `./roto` makes a virtualenv in `.venv` and installs the Python packages in it (about 350 MB).
Without `./roto`, by hand: [docs/installation.md](docs/installation.md).

**Disk space:** roto's databases can use some space, and grow with use. In the **storage** menu you can see how much each one
takes, and decide what to keep and for how long.

## Usage

The first start asks which services to run: nothing starts before you confirm. Splash and the node scout are off by
default: they connect to other peers, which see your IP address. `CAT names & catalog` asks Dexie, Spacescan and GitHub.

Move with the arrows, `enter` opens, `esc` goes back, `?` shows the keys of the screen, `q` quits. All the screens:
[docs/usage.md](docs/usage.md).

To update a clone, quit roto (stop the background service too), then:

```bash
git pull
./roto
```

Your data is in `db/`, an update does not touch it. With a new release, move your `db/` folder into the new one.

## Known issues

- On high-resolution displays with `xterm`, input can become laggy *(increase character size or reduce window size)*
- `zellij`: incorrect color support
- Never tested on macOS and Windows

## Composting map 🌱

- Farmer and harvester analytics
- DataLayer: the stores and their updates
- Wallet
- Trading from the terminal, why not
- More puzzles and spends recognized, and the catalog open to everyone (people and AI agents)
- Other full nodes, not only chia-blockchain

## Feedback

It is an alpha: tell us what breaks, what is missing and what you do not understand, in the
[issues](https://github.com/cartastagnola/rototiller/issues). For a bug, please add:

- the version (`./roto --version`) and the version of Chia
- the terminal and its size (they are at the top of the screen: `width=...; height=...`)
- what you did, and the last lines of `logs/debug.log`. Read them first: they can have your addresses in them

## Thanks

- The heat maps are inspired by [chiaharvestgraph](https://github.com/stolk/chiaharvestgraph) by Bram Stolk. Thanks Bram!
- The places of the nodes: [IP Geolocation by DB-IP](https://db-ip.com)

## License

[GPL-3.0](LICENSE)
