import src.LOGtiller as LOG
from enum import Enum
from pathlib import Path
import json
import os
import threading
import src.TEXTtiller as TEXT


from chia.util.config import load_config
from chia.util.default_root import DEFAULT_ROOT_PATH
#from chia_rs.sized_ints import uint16, uint32, uint64, uint128

SHOW_LEVEL = 'ready'  # the screens shown: 'ready', 'preview' (ready and preview) or 'dev' (all); set by the hidden flags of the rototiller script

# LOGGING
# logging is initialized here
# 10 MB in bytes (10 * 1024 * 1024)
log_file_max_size = 10 * 1024 * 1024
logging_level = "DEBUG"
debug_logger = LOG.AsyncLogger("debug.log", "./logs", logging_level, log_file_max_size)
debug_logger_thread = LOG.launchLoggerThread(debug_logger, "hole")
logging = LOG.logging


# CHIA RPC CONFIG
## setup the node
## config/config.yaml
config = load_config(DEFAULT_ROOT_PATH, "config.yaml")
self_hostname = config["self_hostname"]  # localhost
full_node_port = config['full_node']['port']  # "8444"
full_node_rpc_port = config["full_node"]["rpc_port"]  # 8555
wallet_rpc_port = config["wallet"]["rpc_port"]  # 9256
chain_network = config["full_node"]["selected_network"]
DAEMON_CERT = Path(DEFAULT_ROOT_PATH) / config['daemon_ssl']['private_crt']
DAEMON_KEY = Path(DEFAULT_ROOT_PATH) / config['daemon_ssl']['private_key']
DAEMON_HOST = config['ui']['daemon_host']
DAEMON_PORT = config['ui']['daemon_port']
FULL_NODE_CERT = Path(DEFAULT_ROOT_PATH) / config['full_node']['ssl']['private_crt']
FULL_NODE_KEY = Path(DEFAULT_ROOT_PATH) / config['full_node']['ssl']['private_key']


# COSTANT


## database
DB_FOLDER = Path('db')
USER_DIR = DB_FOLDER / 'user'  # hand-editable user files: settings and CSV watchlists
RUNTIME_DIR = DB_FOLDER / 'runtime'  # live locks, status JSONs, and maintenance state
# the choices made in the screens (e.g. the palette of the block band), kept between two runs
SETTINGS_FILE = USER_DIR / 'settings.json'


def load_setting(name: str, default=None):
    """A value of SETTINGS_FILE, default when it is missing or the file can not be read"""
    try:
        with open(SETTINGS_FILE) as f:
            return json.load(f).get(name, default)
    except (OSError, ValueError, AttributeError):
        return default


def save_setting(name: str, value):
    """Write a value in SETTINGS_FILE (through a temporary file, so a crash does not cut it)"""
    try:
        with open(SETTINGS_FILE) as f:
            settings = json.load(f)
        if not isinstance(settings, dict):
            settings = {}
    except (OSError, ValueError):
        settings = {}
    settings[name] = value
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_FILE.with_suffix('.json.tmp')
    with open(tmp, 'w') as f:
        json.dump(settings, f, indent=2)
    os.replace(tmp, SETTINGS_FILE)
# user DB path
USER_ADDX_WATCHLIST = USER_DIR / 'address_watchlist.csv'
USER_COIN_WATCHLIST = USER_DIR / 'coin_watchlist.csv'  # coin id, name, notes
USER_CAT_WATCHLIST = USER_DIR / 'cat_watchlist.csv'  # asset id, name, notes
# DB_WDB = 'walletiller.db'
DB_WDB = DB_FOLDER / 'DBiller_wallets.db'  # TODO: rename to DB_CACHED_WALLET
DB_CACHED_BLOCKCHAIN = DB_FOLDER / 'DBiller_cached_blockchain.db'
DB_SB = 'db/DBiller_spend_bundles.db'
DB_PUZZLES = DB_FOLDER / 'DBiller_puzzles.db'
# what rototiller works out from the node DB and keeps between runs (e.g. the forks, ReorgScanner)
DB_FULL_NODE = DB_FOLDER / 'DBiller_full_node.db'
# the names of the CATs from the name sources (CATNAMEStiller)
DB_CAT_NAMES = DB_FOLDER / 'DBiller_cat_names.db'
# the trades of the CATs read from the spends (PRICEtiller)
DB_PRICES = DB_FOLDER / 'DBiller_prices.db'
# the TAILs revealed on chain and the spends that ran them (SCANtiller, TAIL scan)
DB_TAILS = DB_FOLDER / 'DBiller_tails.db'
# the classifications of the puzzles and the views of the unknown mods, kept by the service (SCAN.fill_puzzle_cache):
# only results that can be computed again, the file can be deleted at any time
DB_PUZZLE_CACHE = DB_FOLDER / 'DBiller_puzzle_cache.db'
DB_SPLASH = DB_FOLDER / 'DBiller_splash_offers.db'
# the nodes of the network and the blocks they announced, found by the node scout (SERVICEStiller, scout_*)
DB_NODES = DB_FOLDER / 'DBiller_nodes.db'
SCOUT_STATUS = RUNTIME_DIR / 'scout_status.json'  # what the scout does now, every few seconds, for the screen
SCOUT_SSL_DIR = DB_FOLDER / 'scout_ssl'  # its own certificate: a node refuses a second connection of one node id
SCOUT_LOG = Path('logs') / 'scout.log'
DB_SPLASH_DATA = DB_FOLDER / 'splash'
# EXPLORING: services (internal/services.md): the headless process (LAUNCHtiller services)
DB_EVENTS = DB_FOLDER / 'DBiller_events.db'  # what a block confirmed (trades, TAILs), for bots and alerts
SERVICES_STATUS = RUNTIME_DIR / 'services_status.json'  # the status of the service's jobs, for roto's screens
EVENTS_HOST, EVENTS_PORT = '127.0.0.1', 58444  # the event socket: JSON lines, local only
SPLASH_HOOK_HOST, SPLASH_HOOK_PORT = '127.0.0.1', 58445  # the offer hook: fixed, so a Splash started outside roto can post to it
EVENTS_KEEP_DAYS = 30  # older events are deleted by the service
# EXPLORING: storage (internal/storage.md)
# the state of the puzzle catalog (PUZ.check_catalog): what is to build or assemble; written by the
# service's checks and by the catalog tab of the services screen
CATALOG_STATUS = RUNTIME_DIR / 'catalog_status.json'
CATALOG_LOG = Path('logs') / 'catalog.log'  # the output of the builds and assembles started from roto
CATALOG_CHECK_EVERY = 600  # s between two checks of the service, without the network
CATALOG_UPSTREAM_EVERY = 86_400  # s between two checks of the source repos for new commits (the network)
RELOAD_FILE = RUNTIME_DIR / 'dev_reload.json'  # ctrl-r with a dev flag: the path to the screen, read once by the next roto
MAINTENANCE_FILE = RUNTIME_DIR / 'maintenance.json'  # the last daily maintenance and the last compacting of each DB

# One-time migration for user files, maintenance state, wallet DB, and full-scan logs (2026-12)
for _old_path, _new_path in (
        (DB_FOLDER / 'settings.json', SETTINGS_FILE),
        (DB_FOLDER / 'address_watchlist.csv', USER_ADDX_WATCHLIST),
        (DB_FOLDER / 'coin_watchlist.csv', USER_COIN_WATCHLIST),
        (DB_FOLDER / 'cat_watchlist.csv', USER_CAT_WATCHLIST),
        (DB_FOLDER / 'maintenance.json', MAINTENANCE_FILE),
        (Path('DBiller_wallets.db'), DB_WDB),
        (DB_FOLDER / 'full_scan.log', Path('logs') / 'full_scan.log'),
        (DB_FOLDER / 'price_scan.log', Path('logs') / 'price_scan.log'),
        (DB_FOLDER / 'tail_scan.log', Path('logs') / 'tail_scan.log')):
    try:
        if _old_path.exists() and not _new_path.exists():
            _new_path.parent.mkdir(parents=True, exist_ok=True)
            _old_path.replace(_new_path)
    except OSError:
        pass  # left where it is: roto works without it
SB_KEEP_DAYS = 30  # the spend bundle deletes by age, by default: older than this
SB_KEEP = 'spend_bundles_keep'  # setting: the keep policy of the spend bundles (WDB.SB_KEEPS)
SB_KEEP_AFTER = 'spend_bundles_keep_days'  # setting: the days of the keep policy (WDB.KEEP_AFTERS)
SB_DELETE_OLD = 'spend_bundles_delete_old'  # old setting (a switch): read only when SB_KEEP is not set
CACHE_KEEP_DAYS = 30  # the cache DB deletes unused addresses by age, by default: older than this
CACHE_KEEP = 'cache_db_keep'  # setting: the keep policy of the cache DB (WDB.CACHE_KEEPS)
CACHE_KEEP_AFTER = 'cache_db_keep_days'  # setting: the days of the 'unused' policy (WDB.KEEP_AFTERS)
COMPACT_SHARE, COMPACT_MIN_BYTES = 0.25, 50_000_000  # the service compacts a DB wasting more than both
SPLASH_LOG = DB_SPLASH_DATA / 'splash.log'  # the output of Splash, never read back by roto
SPLASH_LOG_MAX, SPLASH_LOG_KEEP = 10_000_000, 2_000_000  # bytes: past MAX the log keeps only its last KEEP
SPLASH_OFFERS_KEEP = 'splash_offers_keep'  # setting: the keep policy of the saved Splash offers (WDB.SPLASH_KEEPS)
SPLASH_OFFERS_KEEP_DAYS = 30  # the 'days' policy, by default: it deletes the offers ended longer ago than this
SPLASH_OFFERS_KEEP_AFTER = 'splash_offers_keep_days'  # setting: the days of the 'days' policy (WDB.KEEP_AFTERS)
MAINTENANCE_EVERY = 86400  # s between two daily maintenances of the service
EVENT_HEIGHTS = 1_000  # events only for the heights this near the tip (~5 h): not for a long catch-up after a stop
SERVICE_FALLBACK_DELAY = 60  # s: the service's scanners wake on each new block, or after this

blockchain_db_path = config["full_node"]["database_path"].replace("CHALLENGE", chain_network)
# database_path in config.yaml is relative to the chia root (e.g. db/blockchain_v2_CHALLENGE.sqlite)
blockchain_db_path = str(Path(DEFAULT_ROOT_PATH) / blockchain_db_path)
DB_BLOCKCHAIN_RO = f"file:{blockchain_db_path}?mode=ro"

SQL_TIMEOUT = 10



## CLMV
# load the known puzzles
# resources/puzzles/catalog: the catalog, in the repo, read by rototiller
# db/puzzles: the local puzzle data, not in git (each user has their own): puzzle_harvesting/
# (the puzzles rototiller found that are not in the catalog yet, same file names and shape as
# the catalog), the catalog builder's repo_sources/ and build/, the chain_scan/ outputs.
# The scripts of resources/puzzles write there too when they run inside a roto checkout
# (PUZZLECATALOGiller.data_dir); the override files stay in the catalog, in git
UNKNOWN_PUZZLE = 'unknown_puzzle'
PUZZLE_CATALOG_DIR = './resources/puzzles/catalog'
PUZZLE_DATA_DIR = DB_FOLDER / 'puzzles'
PUZZLE_HARVESTING_DIR = f'{PUZZLE_DATA_DIR}/puzzle_harvesting'
CHAIN_SCAN_DIR = PUZZLE_DATA_DIR / 'chain_scan'
UNKNOWN_PUZZLES_PATH = f'{PUZZLE_HARVESTING_DIR}/puzzles.json'
# the known puzzle mods: one <project>.json per source of resources/puzzles/PUZZLECATALOGiller.py
# (the project tag of their names), keyed by puzzle hash
KNOWN_PUZZLES_DIR = f'{PUZZLE_CATALOG_DIR}/puzzles'
# the overrides: every value decided by a person (or an AI, until a person checks it), none
# computed by the code (docs/glossary.md)
PUZZLE_OVERRIDES_DIR = f'{PUZZLE_CATALOG_DIR}/overrides'
# the puzzle overrides of some catalog puzzles (family, puzzle_type, custody, project, inner_arg),
# by lineage and by puzzle hash: merged into KNOWN_PUZZLES when it is loaded
PUZZLE_OVERRIDES_PATH = f'{PUZZLE_OVERRIDES_DIR}/puzzle_overrides.json'
# the names and layered overrides of layer combinations
LAYERED_PUZZLE_OVERRIDES_PATH = f'{PUZZLE_OVERRIDES_DIR}/layered_puzzle_overrides.json'
# the taxonomy: the values of family, puzzle_type, custody, ... (id -> label, description)
TAXONOMY_OVERRIDES_PATH = f'{PUZZLE_OVERRIDES_DIR}/taxonomy_overrides.json'
# the pattern names for spend bundles (resources/puzzles/README.md; EXPLORING: spend bundles)
SPEND_BUNDLE_OVERRIDES_PATH = f'{PUZZLE_OVERRIDES_DIR}/spend_bundle_overrides.json'
# the solution actions and revealed puzzle rules (resources/puzzles/README.md; EXPLORING: spend bundles)
SOLUTION_ACTION_OVERRIDES_PATH = f'{PUZZLE_OVERRIDES_DIR}/spend_path_overrides.json'
# the TAIL mods that are not in the catalog: a name, an issuance, a project (EXPLORING: TAILs)
TAIL_OVERRIDES_PATH = f'{PUZZLE_OVERRIDES_DIR}/tail_overrides.json'
UNKNOWN_LAYERED_PUZZLES_PATH = f'{PUZZLE_HARVESTING_DIR}/layered_puzzles.json'
# the analysts' guesses about the unknown puzzle mods and TAIL mods: a file per analyst and pack,
# <analyst id>_<pack>.json, written by the analyst (resources/puzzles/guess.py pack, its answers.json)
GUESSES_DIR = Path('./resources/puzzles/guesses')
GUESS_PACKS_DIR = GUESSES_DIR / 'packs'  # the packs for the analysts (guess.py pack), a folder each
# the behaviour hints, made by resources/puzzles/chain_scan/behaviour.py (docs/classification.md)
BEHAVIOUR_HINTS_PATH = f'{CHAIN_SCAN_DIR}/behaviour.json'

# the local puzzle data was in resources/puzzles before (2026-12): move it once to db/puzzles,
# a rename on the same disk. A folder already there with something in it is left as it is
# (both are kept, nothing is merged)
_OLD_PUZZLE_DATA = Path('./resources/puzzles')
for _old_path, _new_path in (
        (_OLD_PUZZLE_DATA / 'puzzle_harvesting', Path(PUZZLE_HARVESTING_DIR)),
        (_OLD_PUZZLE_DATA / 'repo_sources', PUZZLE_DATA_DIR / 'repo_sources'),
        (_OLD_PUZZLE_DATA / 'build', PUZZLE_DATA_DIR / 'build'),
        *((_OLD_PUZZLE_DATA / 'chain_scan' / _name, CHAIN_SCAN_DIR / _name)
          for _name in ('all_puzzles.json', 'all_puzzles.md', 'behaviour.json', 'behaviour_runs.json',
                        'chain_puzzles.db', 'scan.log'))):
    try:
        if _old_path.exists() and not (_new_path.is_dir() and any(_new_path.iterdir())) \
                and not _new_path.is_file():
            _new_path.parent.mkdir(parents=True, exist_ok=True)
            if _new_path.is_dir():
                _new_path.rmdir()
            _old_path.replace(_new_path)
    except OSError:
        pass  # left where it is: roto works without it

# the found puzzles were next to the catalog before (2026-11): move them once, so a user
# who updates keeps them
Path(PUZZLE_HARVESTING_DIR).mkdir(parents=True, exist_ok=True)
for _old_path, _new_path in (('./resources/puzzles/unknown_puzzles.json', UNKNOWN_PUZZLES_PATH),
                             ('./resources/puzzles/unknown_layered_puzzles.json', UNKNOWN_LAYERED_PUZZLES_PATH)):
    if Path(_old_path).exists() and not Path(_new_path).exists():
        Path(_old_path).replace(_new_path)



# the keys of an override entry (puzzle_overrides.json, layered_puzzle_overrides.json)
# that describe the entry, not the puzzle: "name" a copy for people, "by" who wrote it
# (OVERRIDE_BY_PERSON, the model id of an AI, or OVERRIDE_BY_UNKNOWN), "checked" the date a person
# confirmed it (missing: nobody did), "builds_seen" (a lineage entry) how many builds the
# lineage had when its fields were last looked at
OVERRIDE_ENTRY_NOTES = ('name', 'by', 'checked', 'builds_seen')
OVERRIDE_BY_PERSON = 'person'
OVERRIDE_BY_UNKNOWN = 'unknown'


def puzzle_overrides_by_hash(catalog: dict, overrides_path=PUZZLE_OVERRIDES_PATH) -> dict:
    """The puzzle overrides of each catalog puzzle, puzzle hash -> fields (OVERRIDE_ENTRY_NOTES left
    out), from catalog/overrides/puzzle_overrides.json: the entry of "lineages" keyed by the puzzle's catalog
    name (every build of the file, the new ones too), then the entry of "puzzles" keyed by its
    puzzle hash on top (one build that differs). Only the catalog name counts, not the names of
    the other sources that build the same puzzle hash (sources[].name): one lineage entry at
    most, no conflict. A puzzle hash the catalog does not have is skipped"""
    if not overrides_path or not Path(overrides_path).exists():
        return {}
    with open(overrides_path, 'r') as f:
        hand = json.load(f)
    lineages, puzzles = hand.get('lineages', {}), hand.get('puzzles', {})
    fields_of = lambda entry: {k: v for k, v in entry.items() if k not in OVERRIDE_ENTRY_NOTES}
    out = {}
    for puzzle_hash, entry in catalog.items():
        fields = fields_of(lineages.get(entry.get('name'), {}))
        fields.update(fields_of(puzzles.get(puzzle_hash, {})))
        if fields:
            out[puzzle_hash] = fields
    return out


# What memory keeps of the code of a catalog puzzle: 85 of the 125 MB the catalog took were its
# code as text, in every process (roto, the service, each job and scan worker). The bytecode is
# kept as bytes (half its hex: puzzles are run and compared with it, catalog_bytecode); the
# Chialisp source is read from its file when it is asked for (catalog_clvm: only the names of
# the solution use it); the disassembled bytecode is not kept (nothing reads it)
CATALOG_COLD_FIELDS = ('clvm', 'bytecode_disassembled')
CATALOG_FILE_FIELD = 'catalog_file'  # in an entry in memory: the file it was read from, for catalog_clvm


def _slim_catalog_entry(d: dict) -> dict:
    """json object_hook: an entry of a catalog file (it has a puzzle_hash) without its cold fields,
    its bytecode as bytes, dropped as each entry is parsed (dropped after the whole file, they
    would have been in memory all at once: the process would keep 40 MB more)"""
    if 'puzzle_hash' in d:
        for key in CATALOG_COLD_FIELDS:
            d.pop(key, None)
        code = d.get('bytecode')
        if isinstance(code, str):
            d['bytecode'] = bytes.fromhex(code[2:] if code.startswith('0x') else code)
    return d


def load_known_puzzles(folder=KNOWN_PUZZLES_DIR, overrides_path=PUZZLE_OVERRIDES_PATH) -> dict:
    """The catalog: every <project>.json of folder in one dict, puzzle hash -> entry, the files
    in name order, with the puzzle overrides of overrides_path merged in (puzzle_overrides_by_hash: by
    lineage, then by puzzle hash). A puzzle hash is in one file only (its entry lists every
    source that builds it): in two, the catalog is broken, and the error names both files.
    The entries keep their code as CATALOG_COLD_FIELDS says: bytecode as bytes, no clvm and no
    disassembled bytecode, CATALOG_FILE_FIELD instead"""
    known, file_of = {}, {}
    for path in sorted(Path(folder).glob('*.json')):
        with open(path, 'r') as f:
            entries = json.load(f, object_hook=_slim_catalog_entry)
        path_text = str(path)  # one string shared by the entries of the file
        for puzzle_hash, entry in entries.items():
            if puzzle_hash in known:
                raise ValueError(f"puzzle hash {puzzle_hash} is in two catalog files: "
                                 f"{file_of[puzzle_hash].name} and {path.name}")
            entry[CATALOG_FILE_FIELD] = path_text
            known[puzzle_hash] = entry
            file_of[puzzle_hash] = path
    for puzzle_hash, fields in puzzle_overrides_by_hash(known, overrides_path).items():
        known[puzzle_hash].update(fields)
    return known


def catalog_bytecode(puzzle_hash: str):
    """The bytecode of a catalog puzzle as bytes, None without it (a hashes_only source). Also
    an entry with its hex (a catalog set by a test)"""
    code = KNOWN_PUZZLES.get(puzzle_hash, {}).get('bytecode')
    if isinstance(code, str):
        return bytes.fromhex(code[2:] if code.startswith('0x') else code) if code else None
    return code or None


_clvm_cache = {}  # puzzle hash -> its Chialisp source, the ones asked for (catalog_clvm)


def catalog_clvm(puzzle_hash: str):
    """The Chialisp source of a catalog puzzle, None without it: read from its catalog file the
    first time (at most a tenth of a second for the biggest file), then kept. Also an entry
    that has its clvm (a catalog set by a test)"""
    entry = KNOWN_PUZZLES.get(puzzle_hash)
    if not entry:
        return None
    if 'clvm' in entry:
        return entry['clvm']
    if puzzle_hash not in _clvm_cache:
        path = entry.get(CATALOG_FILE_FIELD)
        text = None
        if path:
            try:
                with open(path, 'r') as f:
                    text = (json.load(f).get(puzzle_hash) or {}).get('clvm')
            except (OSError, ValueError):
                text = None
        _clvm_cache[puzzle_hash] = text
    return _clvm_cache[puzzle_hash]


KNOWN_PUZZLES = load_known_puzzles()
KNOWN_LAYERED_PUZZLES = None
TAXONOMY = None
with open(LAYERED_PUZZLE_OVERRIDES_PATH, 'r') as f:
    KNOWN_LAYERED_PUZZLES = json.load(f)
with open(TAXONOMY_OVERRIDES_PATH, 'r') as f:
    TAXONOMY = json.load(f)
SPEND_BUNDLE_OVERRIDES = {'patterns': {}}
if Path(SPEND_BUNDLE_OVERRIDES_PATH).exists():
    with open(SPEND_BUNDLE_OVERRIDES_PATH, 'r') as f:
        SPEND_BUNDLE_OVERRIDES.update(json.load(f))
SOLUTION_ACTION_OVERRIDES = {'solution_actions': {}, 'revealed_puzzles': {}, 'ignored_solution_puzzles': {}}
if Path(SOLUTION_ACTION_OVERRIDES_PATH).exists():
    with open(SOLUTION_ACTION_OVERRIDES_PATH, 'r') as f:
        SOLUTION_ACTION_OVERRIDES.update(json.load(f))
TAIL_OVERRIDES = {'tails': {}}
if Path(TAIL_OVERRIDES_PATH).exists():
    with open(TAIL_OVERRIDES_PATH, 'r') as f:
        TAIL_OVERRIDES.update(json.load(f))

UNKNOWN_PUZZLES = {}
if Path(UNKNOWN_PUZZLES_PATH).exists():
    with open(UNKNOWN_PUZZLES_PATH, 'r') as f:
        UNKNOWN_PUZZLES = json.load(f)
UNKNOWN_PUZZLES_LOCK = threading.Lock()

# layer combinations not named yet: with an unknown layer (unknown_layered_NN) or with
# only known layers (auto_layered_NN)
UNKNOWN_LAYERED_PUZZLES = {}
if Path(UNKNOWN_LAYERED_PUZZLES_PATH).exists():
    with open(UNKNOWN_LAYERED_PUZZLES_PATH, 'r') as f:
        UNKNOWN_LAYERED_PUZZLES = json.load(f)
UNKNOWN_LAYERED_PUZZLES_LOCK = threading.Lock()

LAYERED_PUZZLES_LOCK = threading.Lock()

## puzzle scanners
PUZZLE_SCAN_CHAIN_DELAY = 20  # s, wait between chain scans for new blocks (a block every ~18 s)
PUZZLE_SCAN_WORKERS = max(1, (os.cpu_count() or 2) // 2)  # processes of the full scan of the chain
PUZZLE_SCAN_MEMPOOL_DELAY = 10  # s, wait between mempool scans
PUZZLE_SCAN_MEMPOOL_FAST_DELAY = 1  # s, wait between mempool scans while the block or mempool view is open
PUZZLE_CATALOG_WATCH_DELAY = 2  # s, check if layered_puzzle_overrides.json or taxonomy_overrides.json were edited by hand
MEMPOOL_VALIDATED_TX_DELAY = 15  # s, validated transactions stay in the mempool view before disappearing
MEMPOOL_VALIDATED_TX_FLASH = 5  # s, validated transactions blink during the last seconds before disappearing
NEXT_BLOCK_AVERAGE_WINDOW = 3600  # s, the next transaction block: the average gap of the transaction blocks of this time before the last one
NEXT_BLOCK_SOON = 0.25  # share of the average gap between transaction blocks: the next block is white within it, green before it

## chia tail
XCH_FAKETAIL = '0c61a'
BTC_FAKETAIL = '0b7c'

## currencies
XCH_CUR = 'XCH'
USD_CUR = 'USD'

## prefix
# TODO: check if we are on testnet
ADD_PREFIX = 'xch'
XCH_PREFIX = 'xch'  # REMOVE

## mojo
CAT_MOJO = 1000
XCH_MOJO = 1_000_000_000_000

## block max cost
BLOCK_MAX_COST = 11_000_000_000

# how the node fills a block from its mempool: SCAN.node_block_rules (asked to the node, with
# built-in values of chia-blockchain 2.7.6 when it can not be)

# FIGLET FONTs
FIGLET = True  # EVAL: trying using a global instead of a value in screenState
# to make it working ui should import it without using FROM CONFtiller import ...

# init fingletfont
path_figlet_font = Path("resources/figlet_fonts/")
DOOM_FONT = TEXT.Font()
TEXT.loadFontFTL(path_figlet_font / "doom.flf", DOOM_FONT)

FUTURE_FONT = TEXT.Font()
TEXT.loadFontFTL(path_figlet_font / "future.tlf", FUTURE_FONT)

SMALL_FONT = TEXT.Font()
TEXT.loadFontFTL(path_figlet_font / "small.flf", SMALL_FONT)

STANDARD_FONT = TEXT.Font()
TEXT.loadFontFTL(path_figlet_font / "standard.flf", STANDARD_FONT)

SMBLOCK_FONT = TEXT.Font()
TEXT.loadFontFTL(path_figlet_font / "smblock.tlf", SMBLOCK_FONT)




# create a files for types or something similar
class ScopeMode(Enum):
    VISUAL = 'visual'
    INSERT = 'insert'

