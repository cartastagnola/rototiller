from __future__ import annotations
import time
import copy
import threading
import traceback
import sqlite3  # TODO: remove it
import json

from enum import IntEnum, StrEnum
from dataclasses import dataclass, field
from typing import List, Tuple, Dict, Union, Callable
from collections import deque, defaultdict

from chia_rs.sized_bytes import bytes32, bytes48
from chia_rs.sized_ints import uint16, uint32, uint64, uint128
from chia.util.bech32m import decode_puzzle_hash, encode_puzzle_hash

import src.UIgraph as UIgraph
from src.CONFtiller import ScopeMode, debug_logger, logging, DB_SB, SQL_TIMEOUT, XCH_MOJO, XCH_PREFIX
import src.CONFtiller as CONF
import src.RPCtiller as RPC
import src.WDBtiller as WDB
import src.UTILStiller as UTILS
from src.UTILStiller import convert_ts_to_date, timestamp_to_date
import src.KEYBOARDtiller as KEYBOARD
import src.SERVICEStiller as SERVICES





@dataclass
class TransactionRecordRoto:
    confirmed_at_height: uint32
    created_at_time: uint64
    to_puzzle_hash: bytes32
    amount: uint64
    fee_amount: uint64
    confirmed: bool
    ###sent: uint32
    ###spend_bundle: Optional[SpendBundle]
    ###additions: List[Coin]
    ###removals: List[Coin]
    ###wallet_id: uint32

    # Represents the list of peers that we sent the transaction to, whether each one
    # included it in the mempool, and what the error message (if any) was
    ###sent_to: List[Tuple[str, uint8, Optional[str]]]
    trade_id: bytes32 #Optional[bytes32]
    type: uint32  # TransactionType

    # name is also called bundle_id and tx_id
    name: bytes32
    ###memos: List[Tuple[bytes32, List[bytes]]]

# Transaction type
TRANSACTION_TYPE_DESCRIPTIONS = [
    "received",
    "sent",
    "rewarded (coinbase)",
    "rewarded (fee)",
    "received in trade",
    "sent in trade",
    "received in clawback as recipient",
    "received in clawback as sender",
    "claim/clawback",
]

TRANSACTION_TYPE_SIGN = [
    1,
    -1,
    1,
    1,
    1,
    -1,
    1,
    1,
    1,
]


class DaemonEvent(StrEnum):
    """ metrics: {'sync_changed', 'new_signage_point', 'block', 'coin_added',
    'farming_info', 'get_blockchain_state', 'register_service', 'new_farming_info',
    'add_connection', 'signage_point', 'close_connection'} """

    NEW_BLOCK = 'block'
    NEW_SIGNAGE = 'new_signage_point'
    SYNC_CHANGED = 'sync_changed'  # wallet
    GET_BLOCKCHAIN_STATE = 'get_blockchain_state'

    @classmethod
    def from_str(cls, s: str):
        for m in cls:
            if m == s:
                return m
        return None


class CacheCoinRecordType(IntEnum):
    NORMAL = 0
    CHILD = 1  # limited data
    PHANTOM_SPENT = 2  # coin spent with no child


class PuzzleStatus(StrEnum):
    """How much of a puzzle's layer combination the catalog (resources/puzzles/catalog) knows:
    UNKNOWN: a layer is not in catalog/puzzles/;
    RECOGNIZED: every layer is, the classification comes from the layers (nobody checked it);
    VERIFIED: a person saved the combination in catalog/overrides/layered_puzzle_overrides.json (named it in roto,
    or approved it on the review page) and is sure of its values.
    The names, puzzle types and families of the catalog are for people: they are edited by
    hand and can be renamed at any time, so the code never decides anything from them. To
    know what a coin is, the code checks the mod hashes of its layers."""
    UNKNOWN = 'unknown'
    RECOGNIZED = 'recognized'
    VERIFIED = 'verified'


@dataclass
class HelpTable:
    """A note of the keys banner (screenState.help_notes) drawn as a table: each keyword on the
    green of the titles, what it means beside it"""
    title: str
    rows: list  # (keyword, meaning)


@dataclass
class PuzzleRecord:
    puzzle_and_sol_rpc: str
    puzzle_disassembled: str
    unrolled_puzzles: str
    layered_puzzle_type: str  # the puzzle type text of the catalog, shown only
    layered_puzzle_name: str
    layered_puzzle_status: PuzzleStatus
    layered_puzzle_auto_name: str = ''  # the label from the layers only (PUZ.auto_label), for debugging
    layered_puzzle_fingerprint: str = ''
    classification: dict = None  # PUZ.classify_fingerprint: each field (value, where it comes from)


@dataclass
class CoinRoto:
    parent_coin_info: bytes32
    puzzle_hash: bytes32
    amount: uint64


@dataclass
class CoinRecordRoto:
    coin: CoinRoto
    coin_name: bytes32
    coinbase: bool
    confirmed_block_index: uint32
    spent_block_index: uint32
    timestamp: uint64
    parent_coin_puzzle_hash: bytes32
    cache_record_type: CacheCoinRecordType  # Phantom coin experiment

    def __init__(self, raw_record):
        """ raw record list see->FetchMaker.puzzle_hash_fetcher
        Expected column order:
        0: coin_name, 1: confirmed_index, 2: spent_index, 3: coinbase,
        4: puzzle_hash, 5: coin_parent, 6: amount, 7: timestamp,
        8: record_type, 9: parent_puzzle_hash
        """
        self.coin_name = bytes32(raw_record[0])
        record_type_val = raw_record[8] if len(raw_record) > 8 and raw_record[8] is not None else 0
        try:
            self.cache_record_type = CacheCoinRecordType(record_type_val)
        except (ValueError, TypeError):
            self.cache_record_type = CacheCoinRecordType.NORMAL

        coin = CoinRoto(bytes32(raw_record[5]),  # coin parent
                        bytes32(raw_record[4]),  # puzzle hash
                        int.from_bytes(raw_record[6], byteorder='big'))  # amount

        parent_puz_hash = None
        try:
            parent_puz_hash = bytes32(raw_record[9]) if len(raw_record) > 9 and raw_record[9] is not None else None
        except:
            parent_puz_hash = None  # "no man land"

        self.coin = coin
        self.coinbase = raw_record[3]
        self.confirmed_block_index = raw_record[1]
        self.spent_block_index = raw_record[2]
        self.timestamp = raw_record[7]
        self.parent_coin_puzzle_hash = parent_puz_hash

    def to_list_inbound(self):
        # ["confirmed_index", "spent_index", "from", "amount", "coin_id", "coin_parent_id", "timestamp"]
        out_list = []
        out_list.append(str(self.confirmed_block_index))
        out_list.append(str(self.spent_block_index))
        if self.parent_coin_puzzle_hash is not None:
            out_list.append(encode_puzzle_hash(self.parent_coin_puzzle_hash, XCH_PREFIX))
        else:
            out_list.append('no man land')

        #out_list.append(UTILS.human_amount(self.coin.amount))
        out_list.append(self.coin.amount)

        #out_list.append(f"{self.coin.amount / XCH_MOJO:.3f}")
        out_list.append(f"0x{self.coin_name}")
        out_list.append(f"0x{bytes32(self.coin.parent_coin_info)}")
        out_list.append(str((timestamp_to_date(self.timestamp))))

        return out_list

    def to_list_outbound(self):
        out_list = []
        if self.cache_record_type == CacheCoinRecordType.PHANTOM_SPENT:
            out_list.append(str(self.confirmed_block_index))
            out_list.append(str(self.spent_block_index))
            out_list.append("who knows?")

            #out_list.append(UTILS.human_amount(self.coin.amount))
            out_list.append(self.coin.amount)

            out_list.append("Sibling input")
            out_list.append(f"0x{self.coin.parent_coin_info}")
            out_list.append(str((timestamp_to_date(self.timestamp))))
        else:
            out_list.append(str(self.confirmed_block_index))
            out_list.append(str(self.spent_block_index))
            out_list.append(encode_puzzle_hash(self.coin.puzzle_hash, XCH_PREFIX))

            #out_list.append(UTILS.human_amount(self.coin.amount))
            out_list.append(self.coin.amount)

            #out_list.append(f"{self.coin.amount / XCH_MOJO:.3f}")
            out_list.append(f"0x{self.coin_name}")
            out_list.append(f"0x{self.coin.parent_coin_info}")
            out_list.append(str((timestamp_to_date(self.timestamp))))

        return out_list

    @staticmethod
    def from_raw_rpc_to_record_list(raw_record_list):
        """ raw record list see->rpc calls of coin_records """
        coin_records: List[CoinRecordRoto] = []
        for raw_record in raw_record_list:
            raw_coin = raw_record['coin']
            coin = CoinRoto(bytes32.fromhex(raw_coin['parent_coin_info'][2:]),
                            bytes32.fromhex(raw_coin['puzzle_hash'][2:]),
                            raw_coin['amount'])
            coin_record = CoinRecordRoto(coin,
                                         raw_record['coinbase'],
                                         raw_record['confirmed_block_index'],
                                         raw_record['spent'],
                                         raw_record['spent_block_index'],
                                         raw_record['timestamp'],
                                         None)  # parent coin puzzle hash,
            coin_records.append(coin_record)

        return coin_records

    @staticmethod
    def from_raw_DB_to_record_list(raw_record_list):
        """ raw record list see->FetchMaker.puzzle_hash_fetcher """

        #select = ("SELECT confirmed_index_0, spent_index_1, coinbase_2, puzzle_hash_3, "
        #          "coin_parent_4, amount_5, timestamp_6 FROM coin_record ")

        coin_records: List[CoinRecordRoto] = []
        for raw_record in raw_record_list:
            #coin = CoinRoto(bytes32(raw_record[4]),  # coin parent
            #                bytes32(raw_record[3]),  # puzzle hash
            #                int.from_bytes(raw_record[5], byteorder='big'))  # amount

            #parent_puz_hash = None
            #try:
            #    parent_puz_hash = bytes32(raw_record)
            #except:
            #    parent_puz_hash = None  # "no man land"

            #coin_record = CoinRecordRoto(coin,
            #                             raw_record[2],  # coinbase
            #                             raw_record[0],  # confirmed index
            #                             raw_record[1],  # spent_index
            #                             raw_record[6],  # timestamp
            #                             parent_puz_hash)  # parent coin puzzle hash,
            #coin_records.append(coin_record)
            coin_records.append(CoinRecordRoto(raw_record))

        return coin_records

    @staticmethod
    def from_raw_DB_to_formatted_list(raw_record_list):

        formated_list = []
        for n, i in enumerate(raw_record_list):
            new_item = []
            new_item.append(i[0])
            new_item.append(i[1])
            if i[2] == 0:
                new_item.append("Coinbase")
            else:
                new_item.append("")
            new_item.append(encode_puzzle_hash(bytes32(i[3]), XCH_PREFIX))
            new_item.append(f"0x{bytes32(i[4]).hex()}")
            new_item.append(int.from_bytes(i[5], byteorder='big') / XCH_MOJO)
            new_item.append(timestamp_to_date(i[6]))
            try:
                new_item.append(encode_puzzle_hash(bytes32(i[7]), XCH_PREFIX))
            except:
                new_item.append("no man land")

            formated_list.append(new_item)

        return formated_list


@dataclass
class WalletState:
    data: str  # it should be byte32 (the data of what?)
    name: str  #
    ticker: str  #
    block_height: uint32
    addresses: List[str]  # check type and move to pkState
    coins: List  # coinrecords, but it could be also coins
    transactions: List[TransactionRecordRoto]
    confirmed_wallet_balance: uint64  # check type
    spendable_balance: uint64  # check type
    unspent_coin_count: int  # check type

    def __init__(self):
        self.data = ""
        self.name = ""
        self.ticker = ""
        self.block_height = 0
        self.addresses = []
        self.coins = []
        self.transactions = []
        self.confirmed_wallet_balance = 0
        self.spendable_balance = 0
        self.unspent_coin_count = 0


@dataclass
class CoinPriceData:
    coin_tail: str  # for chia is "chia"
    local_timestamp: int  # timestamp milliseconds
    current_price: float
    current_price_currency: float
    current_price_date: int  # timestamp milliseconds
    historic_price: Dict[int, float]  # [timestamp, price]
    historic_price_currency: Dict[int, float]  # [timestamp, price]
    historic_range_price_data: Tuple[int, int]  # [timestamp (begin period), timestamp (end period)]

    def __init__(self):
        self.coin_tail = None
        self.local_timestamp = None
        self.current_price = None
        self.current_price_currency = None
        self.current_price_date = None
        self.historic_price = None
        self.historic_price_currency = {}
        self.historic_range_price_data = {}


@dataclass
class FingerState:
    fingerprint: int
    label: str
    public_key: uint64
    wallets: List[WalletState]

    def __init__(self):
        self.fingerprint = 0
        self.label = ""
        self.public_key = 0
        self.wallet = []


@dataclass
class PkState:
    fingerprint: int
    label: str
    pk: uint64
    wallets: Dict[int, WalletState]

    def __init__(self):
        self.fingerprint = 0
        self.label = ""
        self.pk = 0
        self.wallets = {}


# UI elements
@dataclass
class KeyboardState:
    key: int = None
    keys: List[int] = field(default_factory=list)
    moveUp: bool = False
    moveDown: bool = False
    moveLeft: bool = False
    moveRight: bool = False
    jumpLeft: bool = False  # ctrl-← or ctrl-h: e.g. the next transaction block in the block view
    jumpRight: bool = False  # ctrl-→ or ctrl-l
    yank: bool = False
    paste: bool = False
    mouse: bool = False
    enter: bool = False
    esc: bool = False
    home: bool = False
    pageUp: bool = False
    pageDown: bool = False
    delete: bool = False
    search: bool = False  # / or ctrl-f: to the search prompt of the screen (create_prompt search=True)
    quit: bool = False  # ctrl-q anywhere, q outside the text fields: the quit banner
    help: bool = False  # ? outside the text fields: the banner with all the keys
    reload: bool = False  # ctrl-r anywhere, with a dev flag: reload roto on the same screen


class FullNodeMeta:

    def __init__(self):
        self.peak_height: int = None
        self.peak_header_hash = None
        self.peak_timestamp = None
        self.genesis_challenge = None
        self.network_name = None
        self.difficulty = None
        self.synced = None
        self.sync_mode = None
        self.sub_slot_iters = None
        self.net_space = None
        self.node_id = None
        self.sync_tip_height = None
        self.sync_progress_height = None
        self.finished_challenge_slot_hashes = None
        self.finished_infused_challenge_slot_hashes = None
        self.finished_reward_slot_hashes = None
        self.prev_hash = None
        self.prev_transaction_block_hash = None


class FullNodeState:

    def __init__(self, db_path: str):
        self.lock = threading.Lock()
        self.db_path = db_path
        self.blocks_loader: WDB.DataChunkLoader = None
        self.full_node_meta = FullNodeMeta()

        self.update_chain_info()
        self.update_chain_state()

        table_name = 'full_blocks'
        chunk_size = 50  # 120  # height * 2  # to be sure to have at least 2 full screen of data
        offset = self.full_node_meta.peak_height
        sorting_column = 'height'
        filters = {'in_main_chain': 1}
        fetcher = WDB.FetchMaker.block_fetcher(table_name, sorting_column, filters)
        fetcher_first_last = WDB.FetchMaker.block_first_last_count_fetcher(table_name, sorting_column, filters)

        self.blocks_loader = WDB.DataChunkLoader(
            db_path, table_name, chunk_size, fetcher, fetcher_first_last, offset,
            filters=filters, sorting_column=sorting_column, data_struct=WDB.BlockState)
        # create and keep track of the thread that update the block loader, so it is possible to know if it is running and calling in different places. Once it ends
        # it has to be recrated
        # self.blocks_loader_thread = threading.Thread(target=self._update_blocks_loader, daemon=True)
        # self.blocks_loader_thread.start()


        #### spend bundle archive > TODO: update fetcher function or adapt to existing ones
        #table_name = 'spend_bundles'
        #chunk_size = 30  # 120  # height * 2  # to be sure to have at least 2 full screen of data
        #offset = 0
        #sorting_column = None
        #filters = None  # {'in_main_chain': 1}
        #fetcher = WDB.FetchMaker.block_fetcher(table_name, sorting_column)
        #fetcher_first_last = WDB.FetchMaker.block_first_last_count_fetcher(table_name, sorting_column)
        #self.spend_bundle_archive_loader: WDB.DataChunkLoader = WDB.DataChunkLoader(
        #    DB_SB, table_name, chunk_size, fetcher, fetcher_first_last, offset,
        #    sorting_column=sorting_column, data_struct=WDB.BundleState)

        #self.spend_bundle_archive_loader.start_updater_thread()


    def update_chain_info(self):
        network_info = RPC.call_rpc_node('get_network_info')
        with self.lock:
            full_node_meta = self.full_node_meta
            full_node_meta.genesis_challenge = network_info["genesis_challenge"]
            full_node_meta.network_name = network_info["network_name"]

    def update_chain_state(self):
        blockchain_state = RPC.call_rpc_node('get_blockchain_state')
        with self.lock:
            full_node_meta = self.full_node_meta
            if blockchain_state['peak'] is not None:
                full_node_meta.peak_height = blockchain_state['peak']['height']
                full_node_meta.peak_header_hash = blockchain_state['peak']['header_hash']
                if blockchain_state['peak']['timestamp'] is not None:
                    full_node_meta.peak_timestamp = blockchain_state['peak']['timestamp']
                full_node_meta.finished_challenge_slot_hashes = blockchain_state['peak']['finished_challenge_slot_hashes']
                full_node_meta.finished_infused_challenge_slot_hashes = blockchain_state['peak']['finished_infused_challenge_slot_hashes']
                full_node_meta.finished_reward_slot_hashes = blockchain_state['peak']['finished_reward_slot_hashes']
                full_node_meta.prev_hash = blockchain_state['peak']['prev_hash']
                full_node_meta.prev_transaction_block_hash = blockchain_state['peak']['prev_transaction_block_hash']
            else:
                full_node_meta.peak_height = None

            full_node_meta.difficulty = blockchain_state["difficulty"]
            full_node_meta.synced = blockchain_state["sync"]["synced"]
            full_node_meta.sync_mode = blockchain_state["sync"]["sync_mode"]
            full_node_meta.sub_slot_iters = blockchain_state["sub_slot_iters"]
            # full_node_meta.net_space = blockchain_state["space"]
            full_node_meta.net_space = blockchain_state["space"] / (1024**6), ' EiB'
            full_node_meta.node_id = blockchain_state["node_id"]
            full_node_meta.sync_tip_height = blockchain_state["sync"]["sync_tip_height"]
            full_node_meta.sync_progress_height = blockchain_state["sync"]["sync_progress_height"]


    def update_blocks(self):
        # in the loader's thread: two update_loader at the same time mix up the chunks
        self.blocks_loader.start_updater_thread()

    def update_state(self, screenState):
        while True:
            try:
                logging(debug_logger, "DEBUG", f"NODE STATE - updating node state")
                self.update_chain_state()
                logging(debug_logger, "DEBUG", f"NODE STATE - state updated")
            except Exception as e:
                CONF.logging(CONF.debug_logger, "DEBUG", f'TYPES update_state: {e}')
                UTILS.logging_traceback("TYPES update_state")

            try:
                block_band = screenState.scopes.get(screenState.block_band_name)
                if block_band is None or block_band.data['on_peak']:
                    # if the band is not created it keep up with the peak.
                    # here it should update also the offset with the peak to do a real update
                    self.update_blocks()
                    logging(debug_logger, "DEBUG", f"NODE STATE - blocks updated")
            except:
                UTILS.logging_traceback("TYPES update_state")


            time.sleep(10)

    def deepcopy_meta(self):
        return copy.deepcopy(self.full_node_meta)


@dataclass
class ScreenState:
    init: bool
    screen_size: UIgraph.Point
    screen_resized: bool
    selection: int  # delete?
    select_y: int  # delete?
    screen: str  # delete?
    cursesColors: UIgraph.CustomColors
    colors: Dict[str, int]
    colorPairs: Dict[str, int]
    menu: List[str]
    nLinesUsed: int
    headerLines: int
    footerLines: int
    active_pk: List[Union[int, bool]]  # [is fing selected, fingerprint] TODO: make it only fingerprint without bool
    public_keys: Dict[int, PkState]  # check what kind of int is a pk, and change wallets to something that belond to a public key
    activeScope: 'Scope'  # active scope
    scopes: Dict[str, 'Scope']
    scope_exec_args: List  # args that are used when executing scope.exec_child
    screen_data: Dict[str, str]  # it should be a dic of lists of anything
    coins_data: Dict[str, CoinPriceData]
    footer_text: str
    footer_message: str
    footer_message_counter: int
    roto_clipboard: deque
    pending_action: List[Union[int, Callable]]
    daemon_socket_dispatcher: SERVICES.SocketDispatcher
    #session_search_list: List[str]
    running_threads: List[threading.Thread]
    lock: threading.Lock
    block_band_name: str

    def __init__(self):
        self.init = False
        self.screen_size = None
        self.selection = 0
        self.select_y = 0
        self.screen = 'intro'  # da eliminare TODO
        self.cursesColors = None
        self.colors = {}
        self.colorPairs = {}
        self.menu = []
        self.headerLines = 0
        self.footerLines = 0
        self.active_pk = (0, False)
        self.public_keys = {}
        self.activeScope = None
        self.scopes = {}
        self.scope_exec_args = []
        self.screen_data = {}
        self.coins_data = {}
        self.footer_text = ""
        self.footer_message = ""
        self.footer_message_counter = 0
        self.pending_action = []
        self.quit_from = None  # the scope active when the quit banner opened, None when it is closed
        self.help_open = False  # the keys banner (?) is open
        self.glitch_start = None  # time.monotonic() when the déjà vu effect started (UIgraph.scan_glitch)
        self.footer_keys = []  # the keys of the screen in the last footer, for the keys banner
        self.help_notes = []  # what the screen says about itself in the keys banner: rebuilt every frame, like footer_text
        self.help_notes_shown = []  # the notes of the last frame before the banner opened
        # the sections of the keys banner that come with an element on the screen, with the lines
        # the screen adds to them: a search: prompt adds "search" (older screens: "filter") (the
        # bundle lists add what else their search finds): rebuilt every frame, like help_notes
        self.help_sections = {}
        self.help_sections_shown = {}
        self.help_scroll = 0  # the first row of the keys banner shown, when it does not fit
        self.help_drawn_scroll = 0  # help_scroll in the last frame: when it changes, the rows are sent again
        self.daemon_socket_dispatcher = None
        self.cache_updater = None  # WDB.CacheUpdater
        #self.session_search_list = []
        self.running_threads = []
        self.lock = threading.Lock()
        # the block band drawn last (two screens have one): the blocks loader follows the peak only when it is on the peak
        self.block_band_name = "block_band"

        # init copy/paste
        self.roto_clipboard = deque(maxlen=5)
        self.scopes['copy'] = None
        self.scopes['paste'] = None


class Scope():
    gen_id = 0

    def __init__(self, name: str, screen_handler: Callable[..., None],
                 screenState: ScreenState, base_point: UIgraph.Point = None):
        self.name = name
        # remove selected flag
        #self.selected = False  # TODO: make a method to check if it is selected by the parent
        self.base_point = base_point
        self.visible = False
        self.mode = ScopeMode.VISUAL
        self.parent_scope = None
        self.main_scope = self
        self.sub_scopes = {}
        self.sub_scope_selected = None
        self.layout_2d = False  # set by update_2d / update: how the cursor picks the sub scope
        self.cursor = 0
        self.cursor_x = 0
        self.changed = False
        self.bool = False  # eel bool de che? Maybe of the button?
        self.data = {}  # is it a good place here. Or should i use screenState
        self.id = Scope.gen_id
        # TODO: remove .exec replacing it with .exec_init
        self.exec = None  # funcion executed when activated
        self.exec_own = None  # to rename to exec
        self.exec_init = None  # to swapp with .exec
        # default esc behaviuor
        self.exec_esc = ScopeActions.exit_scope
        self.keyboard_exec = KEYBOARD.default_execution  # funcion that controll the default keyboatd execution
        self.custom_keyboard_exec = {}
        self.screen = screen_handler
        # add the variable that keep the info of what screen to print
        Scope.gen_id += 1
        screenState.scopes[name] = self

    def selected(self):
        return self.parent_scope.sub_scope_selected == self

    def set_visible(self):
        parent_scope: Scope = self.parent_scope
        if self.name not in parent_scope.sub_scopes:
            parent_scope.sub_scopes[self.name] = self
        self.visible = True

    def reset_sub_scope_visibility(self):
        """Reset the valie of 'visible' for all the subscope"""
        for key, item in self.sub_scopes.items():
            item.visible = False

    def filter_sub_scope_by_visibility(self):
        """Remove sub scope that are not visible"""
        keys = list(self.sub_scopes.keys())
        for key in keys:
            if not self.sub_scopes[key].visible:
                self.sub_scopes.pop(key)

    ### move these update logics into the keyboard processing
    def update_2d(self):
        """Update the counters in x and y and use the scope position to decide 
        the order"""

        self.layout_2d = True
        self.filter_sub_scope_by_visibility()

        #for key, item in self.sub_scopes.items():
        #    item.selected = False

        Y_sorted = defaultdict(list)
        sub = self.sub_scopes
        for key in sub.keys():
            y = sub[key].base_point.y
            Y_sorted[y].append(key)
        XY_sorted = []
        for key in sorted(Y_sorted.keys()):
            row = sorted(Y_sorted[key], key=lambda s: sub[s].base_point.x)
            XY_sorted.append(row)

        if len(self.sub_scopes) > 0:
            # keep the cursor a row index: ↑ from the first row would make it negative, and a
            # row more or less (an element shown or hidden) would then move the selection
            self.cursor %= len(XY_sorted)
            y = self.cursor
            row_len = len(XY_sorted[y])
            if self.cursor_x >= row_len:
                self.cursor_x = row_len - 1
            elif self.cursor_x < 0:
                self.cursor_x = 0
            x = self.cursor_x

            sel_key = XY_sorted[y][x]
            #sub[sel_key].selected = True
            self.sub_scope_selected = sub[sel_key]


        self.reset_sub_scope_visibility()


    def select_sub_scope_2d(self, sub_scope: Scope):

        # build 2d selection structures
        Y_sorted = defaultdict(list)
        sub = self.sub_scopes
        for key in sub.keys():
            y = sub[key].base_point.y
            Y_sorted[y].append(key)
        XY_sorted = []
        for key in sorted(Y_sorted.keys()):
            row = sorted(Y_sorted[key], key=lambda s: sub[s].base_point.x)
            XY_sorted.append(row)

        # find the scope position
        for y, row in enumerate(XY_sorted):
            for x, scope_name in enumerate(row):
                if scope_name == sub_scope.name:
                    self.cursor = y
                    self.cursor_x = x

    def select_sub_scope(self, sub_scope: Scope):
        """Select a sub scope now and in the next frames, with the cursor of update_2d or update"""
        if sub_scope.name not in self.sub_scopes:
            return
        self.sub_scope_selected = sub_scope
        if self.layout_2d:
            self.select_sub_scope_2d(sub_scope)
        else:
            self.cursor = list(self.sub_scopes).index(sub_scope.name)

    def is_inside(self, scope: Scope) -> bool:
        """This scope is scope or one of its sub scopes, at any depth"""
        current = self
        while current is not None:
            if current is scope:
                return True
            current = current.parent_scope
        return False


    def update(self, visibility_filter=True):
        """Update the counter using the number of sub scopes"""

        self.layout_2d = False
        if visibility_filter:
            self.filter_sub_scope_by_visibility()

        if len(self.sub_scopes) != 0:
            self.cursor = self.cursor % len(self.sub_scopes)
            scope_sel = list(self.sub_scopes.keys())[self.cursor]
            #self.sub_scopes[scope_sel].selected = True  # TODO: remove
            self.sub_scope_selected = self.sub_scopes[scope_sel]

        self.reset_sub_scope_visibility()

    def update_no_sub(self, row_count, circular=True):
        """Update the counter using an arbitrary number: row_count"""
        if row_count == 0:
            pass
        else:
            if circular:
                self.cursor = self.cursor % row_count
            else:
                if self.cursor < 0:
                    self.cursor = 0
                elif self.cursor >= row_count:
                    self.cursor = row_count - 1

    # ONGOING change.........
    # exec_child is not right as name, better exec_when pressed, if there are
    # child the child is executed, if there are no child the own is executed
    # AND
    # need 2 exec function:
    # INIT -> create the scope (exec)
    # EXEC -> execute if needed (exec_own)
    # AND
    # create a new method to execute both INIT and EXEC
    def exec_child(self, *args):
        #if len(self.sub_scopes) > 0:
        #    idx = self.cursor % len(self.sub_scopes)  # i could delete the modulus
        #    # on the scope part? we need this when the child scope are less then
        #    # the element you can navigate in the same scope
        #    child_scope_key = list(self.sub_scopes.keys())[idx]
        #    child_scope = self.sub_scopes[child_scope_key]
        #    child_scope.exec_self(*args)
        if self.sub_scope_selected:
            child_scope = self.sub_scope_selected
            child_scope.exec_self(*args)
        elif self.exec_own:
            self.exec_own(self, *args)
        # else: a screen with nothing to enter (no element, no action): enter does nothing

    # we can delete this method i think... when we refactor the exec_own exec_init
    def exec_self(self, *args):
        """Execute the function stored in the self.exec"""
        self.exec(self, *args)


class ScopeActions():
    ### Scope executions for exec ###
    @staticmethod
    def activate_scope(scope: Scope, screenState: ScreenState, *args):
        screenState.activeScope = scope
        return scope

    @staticmethod
    def activate_scope_from_sibling(scope: Scope, screenState: ScreenState, *args):
        screenState.activeScope = scope
        parent = scope.parent_scope
        count = 0
        for key, item in parent.sub_scopes.items():
            if item == scope:
                parent.cursor = count
            count += 1
        return scope

    @staticmethod
    def select_scope_next_sibling(scope: Scope, screenState: ScreenState, *args):
        """Enter on the block band: the element after it is selected (the tabs under the band),
        the parent stays active, so ←→ switch the tabs and enter goes into the table"""
        parent = scope.parent_scope
        items = list(parent.sub_scopes.values())
        if scope not in items or items.index(scope) + 1 >= len(items):
            return parent
        parent.cursor = items.index(scope) + 1
        parent.sub_scope_selected = items[parent.cursor]
        screenState.activeScope = parent
        return parent

    @staticmethod
    def activate_scope_next_sibling(scope: Scope, screenState: ScreenState, *args):
        ### used in the block band
        parent = scope.parent_scope

        count = 0
        next_item = False
        next_scope = None
        for key, item in parent.sub_scopes.items():
            if item == scope:
                parent.cursor = count + 1
                next_item = True
            elif next_item:
                screenState.activeScope = item
                next_item = False
                next_scope = item
            count += 1
        return next_scope

    @staticmethod
    def activate_scope_prev_sibling(scope: Scope, screenState: ScreenState, *args):
        ### used in the block band
        parent = scope.parent_scope

        count = 0
        prev_item_id = False
        prev_scope = None
        for key, item in parent.sub_scopes.items():
            if item == scope:
                prev_item_id = count - 1
                parent.cursor = prev_item_id
            count += 1

        prev_scope = list(parent.sub_scopes.values())[prev_item_id]
        screenState.activeScope = prev_scope
        return prev_scope

    @staticmethod
    def select_next_scope(scope: Scope, screenState: ScreenState, *args):
        ## used in the block band
        parent = scope.parent_scope
        screenState.activeScope = parent
        parent.cursor += 1

        return parent

    @staticmethod
    def select_prev_scope(scope: Scope, screenState: ScreenState, *args):
        ### used in the block band
        parent = scope.parent_scope
        screenState.activeScope = parent
        parent.cursor -= 1

        return parent

    @staticmethod
    def activate_pk(scope: Scope, screenState: ScreenState):
        """Acvtivate the scope and set the active pk in the ScreenState"""
        screenState.activeScope = scope
        return scope

    @staticmethod
    def activate_grandparent_scope(scope: Scope, screenState: ScreenState):
        screenState.activeScope = scope.parent_scope.parent_scope
        return scope.parent_scope.parent_scope

    @staticmethod
    def get_N_scope(scope: Scope, screenState):
        scope.active = False
        active_scope_key = list(scope.sub_scopes.keys())[scope.cursor]

        new_scope = scope.sub_scopes[active_scope_key]
        new_scope.active = True
        return new_scope

    @staticmethod
    def activate_scope_and_set_pk(scope: Scope, screenState):
        """Activate both active and main scope and set the active finger"""
        screenState.activeScope = scope
        screenState.active_pk[0] = int(scope.name)  # Maibe use the possibility to
        # change the args input of the scope exec
        return scope

    # used to open a coin view from a tab
    # we can create a open_stuff function to not create a particular fn for each type
    # and add the screen_fn as parameter
    @staticmethod
    def open_coin_wallet(scope: Scope, screenState: ScreenState, tail):
        new_name = f"{scope.parent_scope.name}_{tail}"
        new_scope = Scope(new_name, screen_coin_wallet, screenState)
        new_scope.parent_scope = scope  # parent_scope
        new_scope.data['tail'] = tail
        new_scope.exec = None
        screenState.activeScope = new_scope
        return new_scope

    @staticmethod
    def open_transaction(scope: Scope, screenState: ScreenState, spend_bundle_hash):
        from src.SCREENStiller import screen_transaction
        new_name = f"{scope.parent_scope.name}_{spend_bundle_hash}"
        new_scope = Scope(new_name, screen_transaction, screenState)
        new_scope.parent_scope = scope  # parent_scope
        new_scope.data['spend_bundle_hash'] = spend_bundle_hash
        new_scope.exec = None
        screenState.activeScope = new_scope
        return new_scope

    @staticmethod
    def open_coin_record(scope: Scope, screenState: ScreenState, coin_name):
        # TODO: move this to SCREENStiller?
        from src.SCREENStiller import screen_coin_record
        new_name = f"{scope.parent_scope.name}_{coin_name}"
        new_scope = Scope(new_name, screen_coin_record, screenState)
        new_scope.parent_scope = scope
        new_scope.data['coin_name'] = coin_name
        new_scope.exec = None
        screenState.activeScope = new_scope
        return new_scope

    @staticmethod
    def exit_scope_N(how_many_parent_to_exit: int):
        def exit_scope(scope: Scope, screen_state: ScreenState, *args):
            current_scope = scope
            for i in range(how_many_parent_to_exit):
                parent = current_scope.parent_scope
                if parent:
                    current_scope = parent
            screen_state.activeScope = current_scope
            return current_scope
        return exit_scope

    # DELETE
    @staticmethod
    def exit_scope(scope: Scope, screen_state: ScreenState, *args):
        if scope.parent_scope:
            screen_state.activeScope = scope.parent_scope
            return scope.parent_scope

    @staticmethod
    def press_enter(scope: Scope, screen_state: ScreenState, *args):
        if scope.parent_scope:
            scope.data['pressed_enter'] = True
            screen_state.activeScope = scope.parent_scope
            return scope.parent_scope

    @staticmethod
    def save_to_watchlist(path, saved_message: str):
        """The save button of a watchlist banner (ELEMENTS.create_save_address_banner): adds
        (value, name, note) to the CSV at path, a name used already is refused"""
        def save(scope: Scope, screen_state: ScreenState, value: str, name: str, scope_prompt: Scope,
                 note: str = '', *args):
            watchlist_raw = WDB.load_csv(path) if path.exists() else []
            watchlist = WDB.load_csv_no_comments(path) if path.exists() else []
            if any(len(item) > 1 and item[1] == name for item in watchlist):
                scope_prompt.data["valid_data"] = False
                scope_prompt.data["short_invalid_data_message"] = 'name exist'
                screen_state.activeScope = scope.parent_scope
                return scope.parent_scope
            watchlist_raw.append((value, name, note.strip()))
            WDB.save_csv(path, watchlist_raw)
            scope_prompt.data['prompt'] = ''
            screen_state.activeScope = scope.parent_scope.parent_scope
            screen_state.footer_message = saved_message
            return scope.parent_scope.parent_scope
        return save

    @staticmethod
    def rename_in_watchlist(path, saved_message: str, old_name: str):
        """The button of a rename banner (ELEMENTS.create_save_address_banner kind 'rename'): the
        entry of value named old_name in the CSV at path (an address can be in it twice, with two
        names) gets the name and the note; an empty name, or one another entry uses, is refused"""
        def entry(line):
            return bool(line) and not line[0].startswith('#')

        def is_it(line, value):
            return entry(line) and line[0] == value and (line[1] if len(line) > 1 else '') == old_name

        def rename(scope: Scope, screen_state: ScreenState, value: str, name: str, scope_prompt: Scope,
                   note: str = None, *args):
            name = name.strip()
            lines = WDB.load_csv(path) if path.exists() else []
            used = any(entry(line) and len(line) > 1 and line[1] == name and not is_it(line, value) for line in lines)
            if not name or used:
                scope_prompt.data["valid_data"] = False
                scope_prompt.data["short_invalid_data_message"] = 'name exist' if used else 'no name'
                screen_state.activeScope = scope.parent_scope
                return scope.parent_scope
            def renamed(line):
                if note is None:  # no note field: the note stays
                    return [line[0], name] + list(line[2:])
                return [line[0], name, note.strip()] + list(line[3:])
            lines = [renamed(line) if is_it(line, value) else line for line in lines]
            WDB.save_csv(path, lines)
            scope_prompt.data['prompt'] = ''
            screen_state.activeScope = scope.parent_scope.parent_scope
            screen_state.footer_message = saved_message
            return scope.parent_scope.parent_scope
        return rename

    @staticmethod
    def save_address(scope: Scope, screen_state: ScreenState, address: str,
                     address_name: str, scope_prompt: Scope, note: str = '', *args):
        return ScopeActions.save_to_watchlist(CONF.USER_ADDX_WATCHLIST, 'address saved...')(
            scope, screen_state, address, address_name, scope_prompt, note)

    @staticmethod
    def save_coin(scope: Scope, screen_state: ScreenState, coin_id: str,
                  coin_name: str, scope_prompt: Scope, note: str = '', *args):
        return ScopeActions.save_to_watchlist(CONF.USER_COIN_WATCHLIST, 'coin saved...')(
            scope, screen_state, coin_id, coin_name, scope_prompt, note)

    @staticmethod
    def save_cat(scope: Scope, screen_state: ScreenState, asset_id: str,
                 cat_name: str, scope_prompt: Scope, note: str = '', *args):
        return ScopeActions.save_to_watchlist(CONF.USER_CAT_WATCHLIST, 'CAT saved...')(
            scope, screen_state, asset_id, cat_name, scope_prompt, note)

    @staticmethod
    def change_button_bool(scope: Scope, screenState: ScreenState):
        scope.changed = True
        scope.bool = not scope.bool
        return scope.parent_scope




    #@staticmethod
    #def go_to_block(scope: Scope, screen_state: ScreenState, *args):
    #    if scope.parent_scope:
    #        scope.data['pressed_enter'] = True
    #        screen_state.activeScope = scope.parent_scope
    #        return scope.parent_scope


@dataclass
class TableSection:
    """A row whose first cell is a TableSection is the title of a section (its other cells are
    not drawn): white bold, ↑↓ skip it and y copies nothing. tree: the rows after it, up to the
    next section, are drawn as its branches (│, └ on the last one), only on screen: a copy has
    the plain value. An empty title is a gap between two parts of the table"""
    title: str = ''
    tree: bool = False


if __name__ == "__main__":
    from src.UTILStiller import Timer
    lapper = Timer()
    lapper.start()

    print("boom")
    # warm US: xch12pc7qk46t8aktdsd7ss96pctdp0236sexakfsdvsqefuqyyll3hqzhnldc
    # ACH: xch1lv34uumcyg892zrv35rhrx87hu5nx87em7zcag5nc2vjecupkdzspc9xn6
    ACH = 'xch1lv34uumcyg892zrv35rhrx87hu5nx87em7zcag5nc2vjecupkdzspc9xn6'

    us_w_add = 'xch12pc7qk46t8aktdsd7ss96pctdp0236sexakfsdvsqefuqyyll3hqzhnldc'
    from chia.util.bech32m import decode_puzzle_hash, encode_puzzle_hash

    ww = 'xch12pc7qk46t8ktdsd7ss96pctdp0236sexakfsdvsqefuqyyll3hqzhnldc'
    # decode wrong
    a = decode_puzzle_hash(ww)
    print(a)
    exit()

    us_dec = decode_puzzle_hash(us_w_add)
    print(us_dec)
    us_pec = f"0x{us_dec}"
    print(us_pec, " us pec")
    ACH_dec = f"0x{decode_puzzle_hash(ACH)}"

    records = RPC.call_rpc_node('get_coin_records_by_puzzle_hash', puzzle_hash=us_pec, include_spent_coins=False)
    lapper.clocking('rpc')
    records = RPC.call_rpc_node('get_coin_records_by_puzzle_hash', puzzle_hash=ACH_dec, include_spent_coins=False)
    lapper.clocking('rpc end')
    print(records)

    records = CoinRecordRoto.from_raw_record_list(records)
    print(records)

    print(type(records[0].coin.puzzle_hash))
    print(records[0].coin.puzzle_hash)
    print(type(records[0].coin.parent_coin_info))
    print(records[0].coin.parent_coin_info)
    print(type(records[0].spent_block_index))
    print(records[0].spent_block_index)

    rr = []
    for i in records:
        rr.append(i.to_list())
        print(i.to_list())

    table = 'coin_record'
    sorting_column = 'confirmed_index'
    puz_hash_fetcher = WDB.make_sql_fetcher(table, sorting_column)

    db_path = "/mnt/chiaDB/mainnet/db/blockchain_v2_mainnet.sqlite"
    # read only read
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    ACH_bytes: bytes32 = decode_puzzle_hash(ACH)
    print(ACH)
    print("ytpe ", ACH_bytes)
    print("ytpe ", type(ACH_bytes))
    print("ytpe ", (bytes(ACH_bytes)))
    print("ytpe ", type(bytes(ACH_bytes)))


    filters = {'puzzle_hash': bytes(ACH_bytes)}
    start = 0
    count = 100
    start: uint32 = uint32(0)
    count: uint32 = uint32((2**32) - 1)
    lapper.clocking("fetcher start ")
    res = puz_hash_fetcher(conn, start, count, filters)
    lapper.clocking("fetcher end")

    #print('fetcher')
    #print(res)
    #print('bonos')
    include_spent_coins = True
    puzzle_hash = ACH_bytes
    start_height: uint32 = uint32(0)
    end_height: uint32 = uint32((2**32) - 1)

    query = (
        f"SELECT confirmed_index, spent_index, coinbase, puzzle_hash, "
        f"coin_parent, amount, timestamp FROM coin_record INDEXED BY coin_puzzle_hash WHERE puzzle_hash=? "
        f"AND confirmed_index>=? AND confirmed_index<? "
        f"{'' if include_spent_coins else 'AND spent_index <= 0'}")
    values = [puzzle_hash, start_height, end_height]
    cur = conn.cursor()
    #print(query)
    #print(values)

    #cur.execute(query, values)

    with conn:

        lapper.clocking("indexer start")
        cursor = conn.execute(
            f"SELECT confirmed_index, spent_index, coinbase, puzzle_hash, "
            f"coin_parent, amount, timestamp FROM coin_record INDEXED BY coin_puzzle_hash WHERE puzzle_hash=? "
            f"AND confirmed_index>=? AND confirmed_index<? "
            f"{'' if include_spent_coins else 'AND spent_index <= 0'}",
            (puzzle_hash, start_height, end_height),)
        lapper.clocking("indexer end")

        for row in cursor.fetchall():
            pass
            #print(row)
            #coin = self.row_to_coin(row)
            #spent_index = uint32(0) if row[1] <= 0 else uint32(row[1])
            #coins.add(CoinRecord(coin, row[0], spent_index, row[2], row[6]))

    with conn:

        lapper.clocking("indexer sorter start")
        cursor = conn.execute(
            f"SELECT confirmed_index, spent_index, coinbase, puzzle_hash, "
            f"coin_parent, amount, timestamp FROM coin_record INDEXED BY coin_puzzle_hash WHERE puzzle_hash=? "
            f"AND confirmed_index>=? AND confirmed_index<? ORDER BY confirmed_index"
            f"{'' if include_spent_coins else 'AND spent_index <= 0'}",
            (puzzle_hash, start_height, end_height),)
        lapper.clocking("indexer sorted end")


    # create a fecther that:
    # - chose ordering column
    sorting_column = 'confirmed_index'

    select = ("SELECT confirmed_index, spent_index, coinbase, puzzle_hash, "
              "coin_parent, amount, timestamp FROM coin_record ")
    indexed = "INDEXED BY coin_puzzle_hash WHERE puzzle_hash=? "
    default_filter = "AND confirmed_index>=? AND confirmed_index<? "
    spent_coin_filter = f"{'' if include_spent_coins else 'AND spent_index <= 0 '}"
    order = f"ORDER BY {sorting_column}"
    query = select + indexed + default_filter + spent_coin_filter + order

    out = []
    with conn:
        cursor = conn.execute(query, (puzzle_hash, start_height, end_height))
        out = cursor.fetchall()

    from pympler import asizeof

    total_bytes = asizeof.asizeof(out)
    #print(f"{total_bytes / (1024 * 1024):.2f} MB")
    #print(len(out))


    def fetch_coin_records_by_puzzle_hash(conn, puzzle_hash: bytes, sorting_column: str, 
                                          start_height, end_height, include_spent_coins: bool):
        sorting_column = 'confirmed_index'
        select = ("SELECT confirmed_index, spent_index, coinbase, puzzle_hash, "
                  "coin_parent, amount, timestamp FROM coin_record ")
        indexed = "INDEXED BY coin_puzzle_hash WHERE puzzle_hash=? "
        default_filter = "AND confirmed_index>=? AND confirmed_index<? "
        spent_coin_filter = f"{'' if include_spent_coins else 'AND spent_index <= 0 '}"
        order = f"ORDER BY {sorting_column} "
        limit_offset = "LIMIT ? OFFSET ? "
        query = select + indexed + default_filter + spent_coin_filter + order + limit_offset

        with conn:
            cursor = conn.execute(query, (puzzle_hash, start_height, end_height, 17000, 0))
            out = cursor.fetchall()

        return out

    lapper.clocking("all")
    foo = WDB.FetchMaker.puzzle_hash_fetcher(bytes(ACH_bytes), sorting_column, start, count, True)
    lapper.clocking("all END")
    a = foo(conn, 0, 20000)
    for i in a:
        print(i)
    print('first last from python')
    print(len(a))
    print(a[0])
    print(a[-1])
    lapper.clocking("all PRINT")

    print('last lne')
    foo = WDB.FetchMaker.puzzle_hash_first_last_count_fetcher(bytes(ACH_bytes), sorting_column, start, count, True)
    lapper.clocking("first last PRINT")
    a = foo(conn)
    for i in a:
        print(i)
    print(len(a))

    lapper.end()
    print(lapper)
    print("end")
