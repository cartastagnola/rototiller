# Installation

Rototiller imports `chia`, `chia_rs`, `clvm`, `clvm_tools`, `clvm_tools_rs`, `chia_puzzles_py`
and `zstd`. `requirements.txt` installs them with `chia-blockchain` (2.5.7), so a virtualenv of
its own works; Chia's venv works too. It talks to a Chia node that runs on the same machine.

## Requirements

| Requirement | Notes |
| --- | --- |
| Chia full node, running and synced | Tested with Chia 2.5.4 and 2.5.7. Other versions may lack modules it imports. |
| Python 3.12 with curses | With the packages of `requirements.txt` (`chia-blockchain`, `requests`, `websockets`, `chialisp`, ...). |
| ncurses dev libraries | Ubuntu: `sudo apt-get install libncurses5-dev libncursesw5-dev` |
| Clipboard tool (Linux) | One of `wl-clipboard` (Wayland, used when `WAYLAND_DISPLAY` is set), `xclip` or `xsel` (X11). Used for paste (`ctrl-v` / `p`) and for copy (`y`). The copy is also sent to the terminal (OSC 52), which reaches the clipboard of the machine the terminal runs on, also through SSH; in tmux it needs `set -s set-clipboard on`. Arch: `sudo pacman -S wl-clipboard`; Ubuntu: `sudo apt install wl-clipboard xclip`. |
| Terminal that can redefine colors | Colors are created with `curses.init_color`. Size at least 80x24 (below it a "dinky puppy terminal" screen); below 32x4 the app exits. |

Terminals: tmux works (rototiller sets its `escape-time` to 25 ms). With `xterm` on high-resolution
displays input can lag (use a larger font or a smaller window); `zellij` shows wrong colors.
Never tested on macOS or Windows (clipboard modules exist for both).

## Install

```bash
git clone https://github.com/cartastagnola/rototiller.git
cd rototiller

./roto
```

`roto` (a bash script) makes the virtualenv `.venv` with Python 3.12, installs `requirements.txt` in
it and starts rototiller. It uses `uv` when it is installed (it downloads Python 3.12 when there is
none), else `python3.12`. It keeps a copy of what it installed in `.venv/roto_requirements.txt`, and
installs again only when `requirements.txt` is different (after an update).

By hand:

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python rototiller
```

To update: quit roto, stop the background service (services, overview), `git pull`, `./roto`. `db/` and
`logs/` are not in git. What you saved in the puzzles views is in `resources/puzzles/catalog/overrides/`,
which is: `git pull` stops when an update changes the same file.

## Run

```bash
./roto             # from any folder: /path/to/rototiller/roto
./roto --version
```

Every path in the code is relative to the repository root (`./resources/...`, `db/...`, `./logs`):
the `rototiller` script moves there first. The tools (`python -m src.LAUNCHtiller ...`) must be
started from the root. The version is `__version__` in `src/__init__.py`: the intro shows it, and
`logs/debug.log` has it at each start.

Rototiller reads the Chia config at `DEFAULT_ROOT_PATH/config/config.yaml`
(usually `~/.chia/mainnet`). Set `CHIA_ROOT` to point it at another node root.

## What it needs from the node

| Resource | Source in `config.yaml` | Used for |
| --- | --- | --- |
| Full node RPC (`localhost:8555` by default) | `self_hostname`, `full_node.rpc_port`, `full_node.ssl` | `healthz`, blockchain state, mempool, puzzle reveals |
| Daemon websocket (`wss://localhost:55400` by default) | `ui.daemon_host`, `ui.daemon_port`, `daemon_ssl` | New block and blockchain state events |
| Blockchain SQLite DB, read-only | `full_node.database_path` (with `CHALLENGE` replaced by the network) | Blocks, coin records, hints |

If the node RPC does not answer, the screen shows "no active full node founded" and
retries every frame until the node is reachable.

## Files created at runtime

| Path | Created by | Content |
| --- | --- | --- |
| `logs/debug.log` | `src/LOGtiller.py` | Debug log, rotated at 10 MB, 2 files kept |
| `db/` | startup, the scanners | Your saved addresses and the local DBs: see [Data and storage](data.md) |
| `db/puzzles/puzzle_harvesting/puzzles.json` | puzzle decoder | Puzzles not found in the catalog |
| `db/puzzles/puzzle_harvesting/layered_puzzles.json` | puzzle decoder | Layer combinations not named yet |

Rototiller writes the catalog (`resources/puzzles/catalog/`) only when you save something in
the puzzles views: a name or a value of a puzzle, or a value of the lists (lists test).

## Output after exit

When rototiller is closed it prints a figlet (the doom font of the intro, the small one in a
narrower terminal): `roto out` while the service goes on, `roto over and out` when nothing runs
(`UI.quit_figlet`). Then one line: whether the service is still running in the
background (`The service (pid N) is still running in the background`) or not (`Nothing is
running in the background`), from `UI.quit_message`. After a crash it prints the traceback
first; it is in `logs/debug.log` too. The code reports its errors in `logs/debug.log`, not on
the terminal: what is still printed while the UI runs (a library, a leftover) is captured
(the last 1000 lines) and written to `logs/debug.log` when it is closed. The background jobs
and the command line tools keep printing: their output is their log (`logs/services.log`,
`logs/tree_index.log`, ...).
