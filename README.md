# rototiller

Rototiller (roto) is a terminal UI for a Chia Full Node.

The goal is to provide a quick and keyboard-only way to inspect the blockchain directly from the terminal.  
It uses **ncurses** for rendering and **Chia RPC** to communicate with the node.

## Status

Garbage in → garbage out.  
This code is alpha. Like… *pre-alpha*. A **very deep pre-alpha**.

Working today:

- **full node**: block explorer, mempool, search, watchlist, blocks and VDF chains, heat maps of the reorgs, errors and warnings, live log
- **puzzles**: every puzzle seen on chain and its classification, the unknown ones, the TAILs
- **CATs**: every CAT, its price from the trades on chain, a watchlist
- **offers**: the offers received from Splash, saved and searchable
- **services**: the jobs that go on in the background, also after roto is closed: chain scanners, Splash, node scout
- **storage**: the disk use of every DB, what to keep and for how long

There is some code for wallet interaction, but it is **disabled** in this version.

<img width="2977" height="1698" alt="Screenshot from 2026-01-02 22-27-27" src="https://github.com/user-attachments/assets/168d6b2a-c877-4995-ad3a-f8e285afd9e3" />

## Composting Map 🌱

- Wallet support
- Trading from the terminal, why not

## Known Issues

- On high-resolution displays with `xterm`, input can become laggy *(increase character size or reduce window size)*
- `zellij`: incorrect color support
- Never tested on macOS and Windows
  
## Installation

You need:

- Linux
- a Chia full node, running and synced on the same machine (tested with **Chia 2.5.4** and **2.5.7**)
- [uv](https://docs.astral.sh/uv/getting-started/installation/), or Python 3.12
- a terminal of at least 80x24
- to copy and paste: `wl-clipboard` (Wayland), `xclip` or `xsel` (X11)

```
git clone https://github.com/cartastagnola/rototiller.git
cd rototiller
./roto
```

The first time, `./roto` makes a virtualenv in `.venv` and installs the Python packages in it (about 350 MB).
Without `./roto`, by hand: [docs/installation.md](docs/installation.md).

## Usage

The first start asks which services to run: nothing starts before you confirm. Splash and the node scout are off by
default: they connect to other peers, which see your IP address. `CAT names & catalog` asks Dexie, Spacescan and GitHub.

Move with the arrows, `enter` opens, `esc` goes back, `?` shows the keys of the screen, `q` quits. All the screens:
[docs/usage.md](docs/usage.md).

To update, quit roto (stop the background service too), then:

```
git pull
./roto
```

Your data is in `db/`, an update does not touch it.

## Feedback

It is an alpha: tell us what breaks, what is missing and what you do not understand, in the
[issues](https://github.com/cartastagnola/rototiller/issues). For a bug, please add:

- the version (`./roto --version`) and the version of Chia
- the terminal and its size (they are at the top of the screen: `width=...; height=...`)
- what you did, and the last lines of `logs/debug.log`. Read them first: they can have your addresses in them

---

<sub>The log heat map (one column per time interval, cut into rows and colored by how often an event happened) is inspired by
[chiaharvestgraph](https://github.com/stolk/chiaharvestgraph) by Bram Stolk. Thanks Bram!</sub>
