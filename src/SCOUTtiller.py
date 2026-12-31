"""The node scout: which nodes are up, and which hear the new blocks first

A process of its own (LAUNCHtiller scout), which the service runs while the user has it on (ScoutJob). It connects to full nodes as a full node (only those are
told of the unfinished blocks), listens, and notes when each one announces each block. It never sends
a block or a transaction: only the handshake, pings, and a request for addresses to the nodes it times.

It works in rounds (SCOUT_ROUND_S every SCOUT_EVERY_S), at two depths:
  a look    every address, once a day: does it answer, its version, height and ping; a few seconds
  a timing  the nodes that are due: SCOUT_TIMING_BLOCKS new blocks (~4 min), the near ones once a day,
            the others once a week. The SCOUT_REFERENCE best nodes stay the whole round: a delay is
            the time after the first node, so it needs good nodes to compare with
Measured on 42 days of an earlier scout that never stopped: 1 h every 5 h finds nodes that announce
96% of what the best 20 of the week do (5 h in a row once a day: 90%); the ones first most
often change (14% of the best 20 are the same a week later), so older blocks than SCOUT_HISTORY_S
do not count. 5 h and not 6: the rounds move through the hours of the day. Most of the addresses the
nodes tell are dead: the ones another node saw last are dialed first.

The state is flat records and functions over them. The connections only put what they hear, with its
time, in Scout.inbox; one loop (scout_round) reads it and decides everything, in order.
"""
from __future__ import annotations
import asyncio
import bisect
import csv
import functools
import gzip
import heapq
import ipaddress
import itertools
import json
import lzma
import math
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import IntEnum
from pathlib import Path

import aiohttp
from chia import __version__ as CHIA_VERSION
from chia.protocols import full_node_protocol
from chia.protocols.outbound_message import Message, NodeType
from chia.protocols.protocol_message_types import ProtocolMessageTypes as T
from chia.protocols.shared_protocol import Handshake, default_capabilities, protocol_version
from chia.server.server import ssl_context_for_client
from chia.ssl.create_ssl import generate_ca_signed_cert, get_chia_ca_crt_key
from chia_rs.sized_ints import uint8, uint16

import src.CONFtiller as CONF
import src.RPCtiller as RPC
import src.SERVICEStiller as SERVICES
import src.UTILStiller as UTILS
import src.WDBtiller as WDB


SCOUT_LOCK = 'scout'  # db/runtime/scout.lock: one scout at a time
SCOUT_ON = 'scout_on'  # CONF setting: the user turned the scout on, the service runs it (ScoutJob)
SCOUT_TARGET = 100  # nodes timed at the same time
SCOUT_LOOKS = 32  # looks at the same time
SCOUT_ROUND_S, SCOUT_EVERY_S = 3600, 5 * 3600  # a round, and from the start of one to the start of the next
SCOUT_REFERENCE = 40  # the best nodes: connected for the whole round
SCOUT_DIAL_S = 4.0  # to connect and shake hands
SCOUT_LOOK_S = 8.0  # a look ends when the height and the ping are known, or after this
SCOUT_LOOK_EVERY = 86_400
SCOUT_TIMING_BLOCKS, SCOUT_TIMING_MAX_S = 12, 600.0  # a timing ends after these blocks, or this long
SCOUT_NEAR_EVERY, SCOUT_FAR_EVERY = 86_400, 7 * 86_400  # the quarter with the shortest delays, the others
SCOUT_HISTORY_S = 7 * 86_400  # the blocks that say who announces first
SCOUT_FORGET_S = 30 * 86_400  # a node that did not answer for this long is deleted, and the blocks as old
SCOUT_HEARD_S = 7 * 86_400  # an address no node saw for this long is not dialed: half of what they tell
SCOUT_MAX_ADDRESSES = 40_000
SCOUT_WARMUP_S = 3.0  # a node says its current state after the handshake: that is not news
SCOUT_SETTLE_S = 20.0  # from the first announcement of a block to its scoring: the slower ones arrive
SCOUT_OURS_S = 300.0  # how long a block waits for our node to have it
SCOUT_WITNESSES = 3  # a block announced by fewer nodes is not scored: one node could make it up
SCOUT_MIN_SAMPLES = 5  # below this a median means nothing
SCOUT_SAMPLES = 64  # the newest delays kept for a node
SCOUT_BEHIND = 6  # blocks behind the others: not synced
SCOUT_PING_S = 300.0
SCOUT_KEEPALIVE_S = 1500.0  # a node drops a full node that sends nothing for 30 min
SCOUT_WRITE_S = 10.0
SCOUT_UPTIME_S = (86_400, 7 * 86_400, 30 * 86_400)  # the windows of the uptime: a day, a week, a month
SCOUT_RELIABLE = 0.9  # up this share of the last week: a reliable node
SCOUT_GAP_S = 1.5 * 86_400  # a dial says how the node was since the one before, at most for this long
SCOUT_FIRST_MS = 10_000  # scout_rank: what being first with every useful block is worth
SCOUT_FIRST_BLOCKS = 100  # scout_rank: with fewer useful blocks than this, being first with one can be luck
SCOUT_DOOR_SHARE, SCOUT_DOOR_BLOCKS = 0.4, 3  # a farmer's door: first with this share of its useful blocks, of at least 3


class ScoutLink(IntEnum):
    FREE = 0
    DIALING = 1
    LOOKING = 2
    TIMING = 3
    LEAVING = 4


# what the nodes table keeps of a ScoutNode, in this order
SCOUT_NODE_COLUMNS = ('name', 'host', 'port', 'ours', 'version', 'behind', 'rtt_ms', 'delay_ms', 'samples', 'first_seen',
                      'seen', 'timed', 'fails', 'next_dial', 'next_look', 'next_timing', 'heard',
                      'up_day', 'up_week', 'up_month', 'tracked', 'tried')
SCOUT_NEW_COLUMNS = ('up_day', 'up_week', 'up_month', 'tracked', 'tried')  # added to a table made before them


@dataclass(slots=True)
class ScoutNode:
    """An address, what is known of the node there, and its connection while there is one. Dates in unix
    time, 0: never. ready_at and what an announcement carries: time.monotonic()"""
    name: str  # host:port
    host: str
    port: int
    ours: int = 0  # 1: the node of this computer, the reference of the user
    version: str = ''
    behind: int = None  # blocks behind the others when it was last seen; None: it left before it said its height
    rtt_ms: float = None
    delay_ms: float = None  # median ms after the first node with a new block (scout_delay), None: not known
    samples: int = 0  # blocks behind delay_ms
    first_seen: float = 0
    seen: float = 0  # the last handshake
    timed: float = 0  # the last block it was timed on
    fails: int = 0  # dials in a row without a handshake
    next_dial: float = 0
    next_look: float = 0
    next_timing: float = 0
    heard: float = 0  # the last time another node says it saw it
    up_day: float = 0  # the time it answered, averaged over SCOUT_UPTIME_S (scout_track): read them with scout_uptime
    up_week: float = 0
    up_month: float = 0
    tracked: float = 0  # seconds behind these averages
    tried: float = 0  # the last dial that counts in them
    # the connection
    link: int = ScoutLink.FREE
    ws: object = None
    ready_at: float = 0
    peak: int = 0
    pongs: int = 0
    ping_sent: float = 0
    next_ping: float = 0
    next_keepalive: float = 0
    watched: int = 0  # blocks scored while it was connected
    delays: list = None  # the newest delays, ms: every block, and the useful ones alone
    useful_delays: list = None
    reference: bool = False
    changed: bool = False  # to write in the DB


@dataclass(slots=True)
class ScoutBlock:
    """A new block, from its first announcement until it is scored"""
    first_at: float
    wall: float
    seen: dict  # node name -> when its announcement arrived
    header_hash: str = None  # known when a node announces it finished
    height: int = 0
    tries: int = 0
    next_try: float = 0


@dataclass
class Scout:
    """The whole state of a scout"""
    target: int = SCOUT_TARGET
    network: str = 'mainnet'
    db_path: object = None
    log: Callable = print
    nodes: dict = field(default_factory=dict)  # name -> ScoutNode, every address
    linked: dict = field(default_factory=dict)  # name -> ScoutNode, the ones with a connection or a dial
    blocks: dict = field(default_factory=dict)  # unfinished reward hash -> ScoutBlock
    scored: dict = field(default_factory=dict)  # unfinished reward hash -> when: a late announcement does not open it again
    new_blocks: list = field(default_factory=list)  # rows of node_blocks to write
    history: list = field(default_factory=list)  # (time, farmer, first node) of the useful blocks
    inbox: list = field(default_factory=list)  # (time, node, message type, data), None as type: a pong
    tasks: set = field(default_factory=set)
    session: object = None
    peak: int = 0
    near_ms: float = 0.0  # the delay of the first quarter of the nodes
    leaving: bool = False  # the round ends: a dial cut short says nothing about its node
    error: str = None  # why the blocks are not read from our node
    round_started: float = 0
    round_ends: float = 0
    next_round: float = 0
    looked: int = 0  # of this round
    timed: int = 0
    counted: int = 0


REGION_NAMES = {'NA': 'North America', 'EU': 'Europe, Middle East', 'AP': 'Asia-Pacific', 'LA': 'Latin America',
                'AF': 'Africa', '?': 'not known'}
AREAS = {  # the parts of the regions: name, region, latitude and longitude on the map, countries
    'CAN': ('Canada', 'NA', 57, -108, 'CA'),
    'USW': ('US West', 'NA', 41, -118, ''),  # the US by longitude: country_area
    'USC': ('US Central', 'NA', 39, -97, ''),
    'USE': ('US East', 'NA', 41, -77, 'PM'),
    'MEX': ('Mexico, Caribbean', 'LA', 20, -98, 'MX GT BZ SV HN NI CR PA CU JM HT DO PR BS TT BB LC GD VC AG DM KN AW CW BQ SX MF GP '
                                              'MQ VI VG KY TC AI MS BM BL'),
    'AND': ('Andes', 'LA', 0, -73, 'CO VE EC PE BO GY SR GF'),
    'BRA': ('Brazil', 'LA', -10, -50, 'BR'),
    'CON': ('Southern Cone', 'LA', -35, -66, 'AR CL UY PY FK GS'),
    'BRI': ('UK, Ireland', 'EU', 55, -5, 'GB IE IM JE GG'),
    'NOR': ('Nordics, Baltics', 'EU', 65, 17, 'SE NO DK FI IS FO GL AX SJ EE LV LT'),
    'FRA': ('France, Benelux', 'EU', 47.5, 1, 'FR BE NL LU MC'),
    'IBE': ('Spain, Portugal', 'EU', 39, -6, 'ES PT AD GI'),
    'CEN': ('Central Europe', 'EU', 53, 14, 'DE AT CH LI PL CZ SK HU SI'),
    'ITA': ('Italy, Balkans', 'EU', 43.5, 19, 'IT SM VA MT HR BA RS ME AL MK XK GR BG RO CY'),
    'EAS': ('Eastern Europe', 'EU', 55, 38, 'UA BY MD'),  # and Russia west of the Urals: country_area
    'MID': ('Middle East', 'EU', 31, 45, 'TR IL PS LB SY IQ IR JO SA AE QA BH KW OM YE GE AM AZ'),
    'SIB': ('Siberia, Central Asia', 'AP', 57, 88, 'KZ UZ TM KG TJ MN AF'),
    'IND': ('South Asia', 'AP', 22, 78, 'IN PK BD LK NP BT MV IO'),
    'CHI': ('China, Hong Kong', 'AP', 34, 107, 'CN HK MO'),
    'JAP': ('Japan, Korea, Taiwan', 'AP', 37, 134, 'JP KR KP TW'),
    'SEA': ('Southeast Asia', 'AP', 9, 107, 'TH VN MY SG ID PH KH LA MM BN TL'),
    'OCE': ('Oceania', 'AP', -25, 134, 'CC CX NF'),  # and the rest of the continent
    'NAF': ('North Africa', 'AF', 27, 10, 'MA DZ TN LY EG EH'),
    'AFR': ('Sub-Saharan Africa', 'AF', -3, 22, '')}  # the rest of the continent
AREA_OF_COUNTRY = {country: area for area, (*_, countries) in AREAS.items() for country in countries.split()}
AREA_BITS = {4: 20, 6: 40}  # ip_areas keeps one area for each block of this many bits: 95% of the nodes as in the whole table
IP_AREAS = Path('resources') / 'ip_areas.json.xz'


def country_area(continent: str, country: str, longitude: float) -> str:
    if country == 'US':
        return 'USW' if longitude < -104 else 'USC' if longitude < -85 else 'USE'
    if country == 'RU':
        return 'EAS' if longitude < 60 else 'SIB'
    return AREA_OF_COUNTRY.get(country) or {'AF': 'AFR', 'OC': 'OCE'}.get(continent, '?')


def build_ip_areas(csv_gz: str, path: Path = IP_AREAS) -> int:
    """IP_AREAS from the "IP to city lite" CSV of db-ip.com (LAUNCHtiller ip_areas): for each block of
    AREA_BITS the area of most of its addresses, a run for the blocks in a row in one area. Returns the runs"""
    runs = {4: [], 6: []}  # (first block, area)
    version, block, counts = 4, None, {}

    def close():  # the block is over
        if counts:
            area = max(counts, key=counts.get)
            if not runs[version] or runs[version][-1][1] != area:
                runs[version].append((block, area))

    with gzip.open(csv_gz, 'rt', encoding='utf8') as lines:
        for first, last, continent, country, _, _, _, longitude in csv.reader(lines):
            area = country_area(continent, country, float(longitude or 0))
            if area == '?':
                continue
            kind = 6 if ':' in first else 4
            family, shift = (socket.AF_INET6, 128 - AREA_BITS[6]) if kind == 6 else (socket.AF_INET, 32 - AREA_BITS[4])
            first, last = (int.from_bytes(socket.inet_pton(family, ip), 'big') for ip in (first, last))
            if (kind, first >> shift) != (version, block):
                close()
                version, block, counts = kind, first >> shift, {}
            counts[area] = counts.get(area, 0) + min(last, ((block + 1) << shift) - 1) - first + 1
            if last >> shift != block:  # it goes on: whole blocks, then the start of its last one
                close()
                if (last >> shift) - block > 1 and runs[version][-1][1] != area:
                    runs[version].append((block + 1, area))
                block = last >> shift
                counts = {area: last - (block << shift) + 1}
        close()
    codes = list(AREAS)
    out = dict(source="IP Geolocation by DB-IP, https://db-ip.com, CC BY 4.0, reduced to the areas of the node map", areas=codes)
    for kind, found in runs.items():  # the gap from the run before, and the area as a letter
        out[f'v{kind}'] = dict(gaps=[b - a for a, b in zip([0] + [run[0] for run in found], [run[0] for run in found])],
                               areas=''.join(chr(ord('A') + codes.index(area)) for _, area in found))
    path.write_bytes(lzma.compress(json.dumps(out, separators=(',', ':')).encode(), preset=9))
    return sum(map(len, runs.values()))


@functools.lru_cache(1)
def ip_areas() -> dict:
    """IP_AREAS: by IP version, (the first block of each run, its area as a letter), and the areas"""
    saved = json.loads(lzma.decompress(IP_AREAS.read_bytes()))
    return {4: (list(itertools.accumulate(saved['v4']['gaps'])), saved['v4']['areas']),
            6: (list(itertools.accumulate(saved['v6']['gaps'])), saved['v6']['areas']), 'areas': saved['areas']}


def ip_area(host: str) -> str:
    """The area of an address, a key of AREAS, or ?"""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return '?'
    starts, letters = ip_areas()[ip.version]
    run = bisect.bisect_right(starts, int(ip) >> (ip.max_prefixlen - AREA_BITS[ip.version])) - 1
    return ip_areas()['areas'][ord(letters[run]) - ord('A')] if run >= 0 else '?'


# -- what the numbers say: the scout and the screen both use these --

def scout_median(values: list):
    return sorted(values)[len(values) // 2] if values else None


def scout_rank(delay_ms, firsts: int, useful: int) -> float:
    """The order of the nodes, the best first (the lowest): the delay, less a bonus for the share of the
    useful blocks it announced first (firsts of useful); a node without a delay goes after most of the others"""
    return (3_000 if delay_ms is None else delay_ms) - SCOUT_FIRST_MS * firsts / max(useful, SCOUT_FIRST_BLOCKS)


def scout_track(node: ScoutNode, up: bool, now: float):
    """Count a dial in the uptime: the node was up, or not, since the dial before. The averages are
    weighted by the time, not by the dials: a node that does not answer is dialed more often"""
    age = min(max(now - (node.tried or now), 0), SCOUT_GAP_S)
    node.tried, node.tracked = now, node.tracked + age
    node.up_day, node.up_week, node.up_month = (
        average * math.exp(-age / window) + up * (1 - math.exp(-age / window))
        for average, window in zip((node.up_day, node.up_week, node.up_month), SCOUT_UPTIME_S))


def scout_uptime(averages: tuple, tracked: float) -> tuple:
    """The share of the last day, week and month a node was up (the older, the less it counts), of the time
    it was tracked; None before a day of it"""
    if tracked < SCOUT_UPTIME_S[0]:
        return None
    return tuple(min(average / (1 - math.exp(-tracked / window)), 1.0) for average, window in zip(averages, SCOUT_UPTIME_S))


def scout_farmers(history: list) -> list:
    """The farmers, the one with most useful blocks first, from (farmer, first node) of each useful block:
    dicts of farmer, blocks, share (of the useful blocks), first (the nodes that announced its blocks first,
    [name, share of its blocks], the 3 most often) and doors (the ones of them that are its doors)"""
    by_farmer = {}
    for farmer, first in history:
        by_farmer.setdefault(farmer, []).append(first)
    farmers = []
    for farmer, firsts in sorted(by_farmer.items(), key=lambda item: -len(item[1])):
        top = [(name, n / len(firsts)) for name, n in Counter(firsts).most_common(3)]
        doors = [name for name, share in top if len(firsts) >= SCOUT_DOOR_BLOCKS and share >= SCOUT_DOOR_SHARE]
        farmers.append(dict(farmer=farmer, blocks=len(firsts), share=len(firsts) / len(history), first=top, doors=doors))
    return farmers


# -- the DB --

def scout_connect(db_path=None):
    conn = WDB.get_connection(db_path or CONF.DB_NODES)
    with conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS nodes (
            name TEXT PRIMARY KEY, host TEXT, port INTEGER, ours INTEGER, version TEXT, behind INTEGER, rtt_ms REAL,
            delay_ms REAL, samples INTEGER, first_seen REAL, seen REAL, timed REAL, fails INTEGER,
            next_dial REAL, next_look REAL, next_timing REAL, heard REAL)""")
        columns = {row[1] for row in conn.execute("PRAGMA table_info(nodes)")}
        for column in SCOUT_NEW_COLUMNS:
            if column not in columns:
                conn.execute(f"ALTER TABLE nodes ADD COLUMN {column} REAL NOT NULL DEFAULT 0")
        # seen: how many nodes announced it; lead_ms: how long before the second; useful: it has transactions
        # that paid a fee (NULL: our node did not say)
        conn.execute("""CREATE TABLE IF NOT EXISTS node_blocks (
            header_hash TEXT PRIMARY KEY, height INTEGER, time REAL, farmer TEXT, first TEXT, lead_ms REAL,
            seen INTEGER, useful INTEGER)""")
        conn.execute("CREATE INDEX IF NOT EXISTS node_blocks_time ON node_blocks (time)")
    return conn


def scout_load(s: Scout):
    """The nodes and the useful blocks of the DB, without what is too old"""
    now = time.time()
    conn = scout_connect(s.db_path)
    try:
        with conn:
            conn.execute("DELETE FROM node_blocks WHERE time < ?", (now - SCOUT_FORGET_S,))
            # gone, or an address that never answered: it comes back when a node still tells it
            conn.execute("DELETE FROM nodes WHERE seen < ? AND heard < ? AND NOT ours",
                         (now - SCOUT_FORGET_S, now - SCOUT_HEARD_S))
        s.nodes = {row[0]: ScoutNode(*row) for row in conn.execute(f"SELECT {', '.join(SCOUT_NODE_COLUMNS)} FROM nodes")}
        s.history = conn.execute("SELECT time, farmer, first FROM node_blocks WHERE useful = 1 AND time > ? "
                                 "ORDER BY time", (now - SCOUT_HISTORY_S,)).fetchall()
    finally:
        conn.close()


def scout_write(s: Scout):
    """What changed since the last write, in one transaction"""
    changed = [node for node in s.nodes.values() if node.changed]
    conn = scout_connect(s.db_path)
    try:
        with conn:
            conn.executemany(f"INSERT OR REPLACE INTO nodes ({', '.join(SCOUT_NODE_COLUMNS)}) "
                             f"VALUES ({', '.join('?' * len(SCOUT_NODE_COLUMNS))})",
                             [[getattr(node, column) for column in SCOUT_NODE_COLUMNS] for node in changed])
            conn.executemany("INSERT OR REPLACE INTO node_blocks VALUES (?,?,?,?,?,?,?,?)", s.new_blocks)
    finally:
        conn.close()
    for node in changed:
        node.changed = False
    s.new_blocks = []


def scout_write_status(s: Scout):
    links = Counter(node.link for node in s.linked.values() if not node.ours)
    UTILS.write_json_atomic(CONF.SCOUT_STATUS, dict(
        pid=os.getpid(), at=time.time(), round_started=s.round_started, round_ends=s.round_ends, next_round=s.next_round,
        timing=links[ScoutLink.TIMING], target=s.target, looking=links[ScoutLink.LOOKING] + links[ScoutLink.DIALING],
        addresses=len(s.nodes), peak=s.peak, looked=s.looked, timed=s.timed, blocks=s.counted, error=s.error,
        connected=[node.name for node in s.linked.values() if node.link == ScoutLink.TIMING]))


# -- the nodes --

def scout_add_address(s: Scout, host: str, port: int, heard: float):
    """An address to look at, seen by another node at heard; nothing new when it is known, not public, or
    there are too many"""
    name = f'{host}:{port}'
    heard = min(heard, time.time())  # a clock can be wrong
    known = s.nodes.get(name)
    if known is not None:
        if heard > known.heard + 6 * 3600:  # not every small step: each one is a write in the DB
            known.heard, known.changed = heard, True
        return
    if heard < time.time() - SCOUT_HEARD_S or len(s.nodes) >= SCOUT_MAX_ADDRESSES or not 0 < port < 65_536:
        return
    try:
        if not ipaddress.ip_address(host).is_global:
            return
    except ValueError:
        return
    s.nodes[name] = ScoutNode(name, host, port, heard=heard, changed=True)


async def scout_find_addresses(s: Scout):
    """The first addresses of a round: our node, its peers, the DNS introducers of chia. The others
    come from the nodes that are timed (respond_peers)"""
    ours = f'{CONF.self_hostname}:{CONF.full_node_port}'
    if ours not in s.nodes:
        s.nodes[ours] = ScoutNode(ours, CONF.self_hostname, CONF.full_node_port, ours=1, changed=True)
    try:
        answer = await RPC.fetch_rpc_node('get_connections')
        for peer in (answer or {}).get('connections', []):
            if peer['type'] == 1:  # NodeType.FULL_NODE
                scout_add_address(s, peer['peer_host'], peer['peer_server_port'], time.time())
    except Exception as e:  # no node: the DNS is enough
        s.log(f"the peers of our node not read: {e!r}")
    for server in CONF.config['full_node'].get('dns_servers', []):
        try:
            found = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(
                server, CONF.full_node_port, type=socket.SOCK_STREAM), 5)
        except (OSError, asyncio.TimeoutError):
            continue
        for *_, address in found:
            scout_add_address(s, address[0], CONF.full_node_port, time.time())


def scout_spawn(s: Scout, coroutine):
    """A task of the scout; an error nobody expected is logged"""
    def ended(task):
        s.tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            s.log(f"error in a connection: {task.exception()!r}")
    task = asyncio.ensure_future(coroutine)
    s.tasks.add(task)
    task.add_done_callback(ended)


async def scout_connection(s: Scout, node: ScoutNode):
    """One connection, from the dial to its end: what the node says goes in the inbox with its time"""
    node.link, node.ready_at, node.peak, node.pongs, node.ping_sent = ScoutLink.DIALING, 0, 0, 0, 0
    node.next_ping = node.next_keepalive = node.watched = 0
    s.linked[node.name] = node
    wanted = {T.new_peak.value, T.new_unfinished_block.value, T.new_unfinished_block2.value, T.respond_peers.value}
    ws = None
    try:
        host = f'[{node.host}]' if ':' in node.host else node.host
        async with asyncio.timeout(SCOUT_DIAL_S):
            ws = await s.session.ws_connect(f'wss://{host}:{node.port}/ws', autoping=False, max_msg_size=50 * 1024 * 1024)
            # a node remembers our address with this port: the one of the full node here, not of the scout
            hello = Handshake(s.network, protocol_version[NodeType.FULL_NODE], CHIA_VERSION, uint16(CONF.full_node_port),
                              uint8(NodeType.FULL_NODE.value), default_capabilities[NodeType.FULL_NODE])
            await ws.send_bytes(bytes(Message(uint8(T.handshake.value), None, bytes(hello))))
            reply = await ws.receive()
        if reply.type != aiohttp.WSMsgType.BINARY:
            return
        message = Message.from_bytes(reply.data)
        if message.type != T.handshake.value:
            return
        theirs = Handshake.from_bytes(message.data)
        if theirs.network_id != s.network or theirs.node_type != NodeType.FULL_NODE.value:
            return
        node.version, node.seen, node.fails, node.changed = theirs.software_version, time.time(), 0, True
        node.first_seen = node.first_seen or node.seen
        node.ws, node.ready_at, node.link = ws, time.monotonic(), ScoutLink.LOOKING
        async for raw in ws:
            at = time.monotonic()
            if raw.type == aiohttp.WSMsgType.BINARY:
                if raw.data and raw.data[0] in wanted:  # most messages are transactions: not even parsed
                    message = Message.from_bytes(raw.data)
                    s.inbox.append((at, node, message.type, message.data))
            elif raw.type == aiohttp.WSMsgType.PING:
                await ws.pong(raw.data)
            elif raw.type == aiohttp.WSMsgType.PONG:
                s.inbox.append((at, node, None, None))
    except (aiohttp.ClientError, OSError, asyncio.TimeoutError, ValueError, AssertionError):
        pass  # it does not answer, or it is no chia node: fails says so
    finally:
        scout_released(s, node)
        if ws is not None:
            await ws.close()


def scout_released(s: Scout, node: ScoutNode):
    """The connection ended: when to dial the node again"""
    now = time.time()
    # only of a node that ever answered; when nobody else answers, it can be our connection that is down
    if node.ready_at or node.seen and not s.leaving and any(other.ready_at for other in s.linked.values() if not other.ours):
        scout_track(node, bool(node.ready_at), now)
    if node.ready_at:
        node.next_dial, node.next_look = now + 60, now + SCOUT_LOOK_EVERY
        # it left by itself (a full node has no place for us), or never said its height: not again in this round
        if node.link in (ScoutLink.LOOKING, ScoutLink.TIMING) or not node.peak:
            node.next_timing = max(node.next_timing, now + SCOUT_EVERY_S)
    elif not s.leaving:
        node.fails += 1
        # a node that answered lately can be starting again; an address that never did waits days
        first, longest = (600, 86_400) if now - node.seen < 2 * 86_400 else (86_400, 7 * 86_400)
        node.next_dial = now + min(first * 4 ** min(node.fails - 1, 6), longest)
    node.link, node.ws, node.changed = ScoutLink.FREE, None, True
    s.linked.pop(node.name, None)


def scout_let_go(s: Scout, node: ScoutNode):
    node.link = ScoutLink.LEAVING
    scout_spawn(s, node.ws.close())  # scout_connection ends, and releases it


async def scout_send(node: ScoutNode, data: bytes = None):
    """A message, or a ping without data; a connection that is closing is released by its own task"""
    try:
        await (node.ws.ping() if data is None else node.ws.send_bytes(data))
    except (ConnectionError, aiohttp.ClientError, RuntimeError, AttributeError):
        pass


# -- a round --

def scout_read_inbox(s: Scout):
    """What the nodes said since the last time"""
    inbox, s.inbox = s.inbox, []
    for at, node, kind, data in inbox:
        if kind is None:
            if node.ping_sent:
                rtt = (at - node.ping_sent) * 1000
                node.rtt_ms = min(node.rtt_ms, rtt) if node.pongs else rtt  # the lowest of this connection
                node.pongs, node.ping_sent, node.changed = node.pongs + 1, 0, True
        elif kind == T.new_peak.value:
            peak = full_node_protocol.NewPeak.from_bytes(data)
            node.peak = max(node.peak, int(peak.height))
            block = s.blocks.get(bytes(peak.unfinished_reward_block_hash))
            if block is not None and block.header_hash is None:
                block.header_hash, block.height = bytes(peak.header_hash).hex(), int(peak.height)
        elif kind == T.respond_peers.value:
            for peer in full_node_protocol.RespondPeers.from_bytes(data).peer_list[:1000]:
                scout_add_address(s, str(peer.host), int(peer.port), int(peer.timestamp))
        elif node.link == ScoutLink.TIMING:  # an unfinished block: both messages start with its hash
            key = bytes(data[:32])
            block = s.blocks.get(key)
            if block is None:
                if key in s.scored or at < node.ready_at + SCOUT_WARMUP_S:
                    continue
                block = s.blocks[key] = ScoutBlock(at, time.time() - (time.monotonic() - at), {})
            # only the nodes connected when the block came out can be compared
            if node.ready_at + SCOUT_WARMUP_S <= block.first_at:
                block.seen.setdefault(node.name, at)


def scout_score(s: Scout, block: ScoutBlock, record: dict):
    """Compare when each node had the block: the arrival, less half its ping. record: the block record
    of our node, None when it did not answer (the block is then not counted as a useful one)"""
    had = sorted((at - (s.nodes[name].rtt_ms or 0) / 2000, name) for name, at in block.seen.items())
    first_at, first = had[0]
    useful = None if record is None else int((record.get('fees') or 0) > 0)
    farmer = record['farmer_puzzle_hash'].removeprefix('0x') if record else None
    now = time.time()
    for at, name in had:
        node = s.nodes[name]
        if node.delays is None or now - node.timed > SCOUT_NEAR_EVERY * 2:  # a new timing, not more of an old one
            node.delays, node.useful_delays = [], []
        delay = (at - first_at) * 1000
        node.delays = (node.delays + [delay])[-SCOUT_SAMPLES:]
        if useful:
            node.useful_delays = (node.useful_delays + [delay])[-SCOUT_SAMPLES:]
        node.timed = now
        # the useful blocks when there are enough: some big farmers make empty ones, and being near
        # them says nothing about where the transactions go
        samples = node.useful_delays if len(node.useful_delays) >= SCOUT_MIN_SAMPLES else node.delays
        if len(samples) >= SCOUT_MIN_SAMPLES:
            node.delay_ms, node.samples = round(scout_median(samples), 1), len(samples)
        node.changed = True
    for node in s.linked.values():
        if node.link == ScoutLink.TIMING and node.ready_at + SCOUT_WARMUP_S <= block.first_at:
            node.watched += 1
    if useful:
        s.history.append((block.wall, farmer, first))
    s.new_blocks.append((block.header_hash, block.height, block.wall, farmer, first,
                         round((had[1][0] - first_at) * 1000, 1), len(had), useful))
    s.counted += 1


async def scout_score_blocks(s: Scout):
    """Score the blocks whose announcements have all arrived, with what our node says of them"""
    now = time.monotonic()
    ours = next((node for node in s.linked.values() if node.ours and node.peak), None)
    for key in [key for key, at in s.scored.items() if now - at > 1200]:
        del s.scored[key]
    for key, block in list(s.blocks.items()):
        age = now - block.first_at
        if age < SCOUT_SETTLE_S or now < block.next_try:
            continue
        record = None
        if len(block.seen) >= SCOUT_WITNESSES:
            if block.header_hash is None:
                if age < 120:
                    continue  # not finished yet
            elif ours is not None and ours.peak < block.height:  # asking now is a warning in the log of our node
                if age < SCOUT_OURS_S:
                    continue
                s.error = "our node is behind the others"
                scout_score(s, block, None)
            else:
                try:
                    answer = await asyncio.wait_for(RPC.fetch_rpc_node('get_block_record', header_hash=block.header_hash), 10)
                    record = answer['block_record'] if answer else None
                except Exception as e:
                    s.log(f"block {block.height} not read: {e!r}")
                block.tries += 1
                if record is None and block.tries < 3:  # our node can have it later than the others
                    block.next_try = now + 15
                    continue
                s.error = None if record else "our node does not say who made the blocks"
                scout_score(s, block, record)
        del s.blocks[key]
        s.scored[key] = now


def scout_choose_reference(s: Scout):
    """The nodes that stay the whole round: the farmers' doors, then the best ones; and the delay that
    makes a node a near one"""
    s.history = [row for row in s.history if row[0] > time.time() - SCOUT_HISTORY_S]
    firsts = Counter(first for _, _, first in s.history)
    doors = {name for farmer in scout_farmers([row[1:] for row in s.history])[:SCOUT_REFERENCE // 2]
             for name in farmer['doors']}
    known = [node for node in s.nodes.values() if node.delay_ms is not None and node.fails < 3 and not node.ours]
    known.sort(key=lambda node: (node.name not in doors,
                                 scout_rank(node.delay_ms, firsts[node.name], len(s.history))))
    for node in s.nodes.values():
        node.reference = False
    for node in known[:SCOUT_REFERENCE]:
        node.reference = True
    delays = sorted(node.delay_ms for node in known)
    s.near_ms = delays[len(delays) // 4] if delays else 0.0


def scout_look_after(s: Scout):
    """Every connection: end the looks and the timings that are done, ping, keep alive"""
    now, wall = time.monotonic(), time.time()
    peaks = sorted((node.peak for node in s.linked.values()), reverse=True)
    if len(peaks) >= 3:
        s.peak = max(s.peak, peaks[2])  # the third: one or two nodes can make a height up
    timing = sum(node.link == ScoutLink.TIMING and not node.ours for node in s.linked.values())
    for node in list(s.linked.values()):
        if node.link not in (ScoutLink.LOOKING, ScoutLink.TIMING):
            continue
        age = now - node.ready_at
        if node.peak:
            node.behind = max(s.peak - node.peak, 0)
        if now >= node.next_ping and not node.ping_sent:
            node.next_ping, node.ping_sent = now + (SCOUT_PING_S if node.pongs >= 2 else 5), now
            scout_spawn(s, scout_send(node))
        if node.link == ScoutLink.LOOKING:
            if not (node.peak and node.pongs) and age < SCOUT_LOOK_S:
                continue
            s.looked += 1
            due = node.next_timing <= wall or node.reference
            if node.ours or (due and timing < s.target and node.peak and node.behind <= SCOUT_BEHIND):
                node.link = ScoutLink.TIMING
                timing += not node.ours
            else:
                if due and (node.behind or 0) > SCOUT_BEHIND:
                    node.next_timing = wall + SCOUT_LOOK_EVERY  # it syncs: see tomorrow
                scout_let_go(s, node)
                continue
        elif not node.ours and ((node.behind or 0) > SCOUT_BEHIND or not node.reference and (
                node.watched >= SCOUT_TIMING_BLOCKS or age > SCOUT_TIMING_MAX_S)):
            near = node.delay_ms is not None and node.delay_ms <= s.near_ms
            node.next_timing = wall + (SCOUT_NEAR_EVERY if near else SCOUT_FAR_EVERY)
            s.timed += 1
            timing -= 1
            scout_let_go(s, node)
            continue
        if now >= node.next_keepalive:
            node.next_keepalive = now + SCOUT_KEEPALIVE_S
            scout_spawn(s, scout_send(node, bytes(Message(uint8(T.request_peers.value), uint16(0),
                                                          bytes(full_node_protocol.RequestPeers())))))


def scout_dial(s: Scout):
    """Fill the free places: our node, the reference, the timings that are due, then the looks"""
    now = time.time()
    links = Counter(node.link for node in s.linked.values() if not node.ours)
    dialing = links[ScoutLink.DIALING] + links[ScoutLink.LOOKING]
    if dialing >= SCOUT_LOOKS:
        return
    free = [node for node in s.nodes.values() if node.link == ScoutLink.FREE and
            (node.next_dial <= now or node.ours and node.next_dial <= now + 60)]
    room = s.target - links[ScoutLink.TIMING] - dialing
    due = [node for node in free if node.ours or node.seen and not node.fails and room > 0 and
           (node.reference or node.next_timing <= now)]
    due = heapq.nsmallest(max(room, 1), due, key=lambda node: (not node.ours, not node.reference, node.timed))
    looks = heapq.nsmallest(SCOUT_LOOKS, (node for node in free if node.next_look <= now and not node.ours),
                            key=lambda node: (node.fails, -max(node.heard, node.seen)))
    for node in list({node.name: node for node in due + looks}.values())[:SCOUT_LOOKS - dialing]:
        scout_spawn(s, scout_connection(s, node))
        s.linked[node.name], node.link = node, ScoutLink.DIALING  # its task starts later


async def scout_round(s: Scout, seconds: float, stop: asyncio.Event):
    """One round: connect, listen and score for this many seconds, then leave every node"""
    s.round_started, s.round_ends, s.next_round = time.time(), time.time() + seconds, 0
    s.looked = s.timed = s.counted = 0
    s.leaving = False
    s.blocks, s.scored, s.inbox = {}, {}, []
    context = scout_ssl_context()
    s.session = aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0, ssl=context))
    next_pass = next_write = next_minute = 0
    try:
        await scout_find_addresses(s)
        while not stop.is_set() and time.time() < s.round_ends:
            scout_read_inbox(s)
            await scout_score_blocks(s)
            now = time.monotonic()
            if now >= next_minute:
                next_minute = now + 60
                scout_choose_reference(s)
            if now >= next_pass:
                next_pass = now + 1
                scout_look_after(s)
                scout_dial(s)
            if now >= next_write:
                next_write = now + SCOUT_WRITE_S
                scout_write(s)
                scout_write_status(s)
            await asyncio.sleep(0.1)
    finally:
        s.leaving = True
        for task in list(s.tasks):
            task.cancel()
        await asyncio.gather(*s.tasks, return_exceptions=True)
        await s.session.close()
        s.linked = {}
        scout_write(s)
    s.log(f"round done: {s.looked:,} looks, {s.timed:,} timings, {s.counted:,} blocks, {len(s.nodes):,} addresses")


def scout_ssl_context():
    """The scout's own certificate, signed by the public CA of chia as every node's, made once"""
    folder = Path(CONF.SCOUT_SSL_DIR)
    ca_crt, ca_key, crt, key = (folder / name for name in ('ca.crt', 'ca.key', 'scout.crt', 'scout.key'))
    if not all(path.exists() for path in (ca_crt, ca_key, crt, key)):
        folder.mkdir(parents=True, exist_ok=True)
        ca_crt_bytes, ca_key_bytes = get_chia_ca_crt_key()
        ca_crt.write_bytes(ca_crt_bytes)
        ca_key.write_bytes(ca_key_bytes)
        generate_ca_signed_cert(ca_crt_bytes, ca_key_bytes, crt, key)
    return ssl_context_for_client(ca_crt, ca_key, crt, key, check_permissions=False)


async def scout_follow_service(service: int, stop: asyncio.Event):
    """Stop the scout when its parent is no longer the service"""
    while os.getppid() == service:
        await asyncio.sleep(2)
    stop.set()


async def scout_run(s: Scout, round_s: float = SCOUT_ROUND_S, every_s: float = SCOUT_EVERY_S, once: bool = False,
                    service: int = None):
    """Rounds until SIGTERM (or one). every_s not longer than round_s: a round without an end. service: the
    pid of the service that started it: when that one is gone (killed, a crash) the scout stops too"""
    stop = asyncio.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(signum, stop.set)
    if service is not None:
        follower = asyncio.create_task(scout_follow_service(service, stop))  # kept: a task without a name can be collected
    scout_load(s)
    while not stop.is_set():
        started = time.time()
        await scout_round(s, float('inf') if every_s <= round_s and not once else round_s, stop)
        s.next_round = 0 if once else started + every_s
        while not once and not stop.is_set() and time.time() < s.next_round:
            scout_write_status(s)
            try:
                await asyncio.wait_for(stop.wait(), SCOUT_WRITE_S)
            except asyncio.TimeoutError:
                pass
        if once:
            break
    Path(CONF.SCOUT_STATUS).unlink(missing_ok=True)


# -- seen from roto --

def scout_status() -> dict:
    """What the running scout wrote last (scout_write_status), None when none runs"""
    if not UTILS.OwnerLock(SCOUT_LOCK).held():
        return None
    try:
        return json.loads(Path(CONF.SCOUT_STATUS).read_text())
    except (OSError, ValueError):
        return {}  # it is starting


def scout_wanted() -> bool:
    """Whether the user turned the scout on (services, NODE SCOUT): the service then runs it"""
    return bool(CONF.load_setting(SCOUT_ON, False))


def scout_turn_on() -> str:
    """Turn the scout on: the service starts it at its next round, and at each start of the service"""
    CONF.save_setting(SCOUT_ON, True)
    lock = UTILS.OwnerLock(SCOUT_LOCK)
    if not UTILS.OwnerLock(SERVICES.SERVICE_LOCK).held():
        return "the scout is on: it starts with the service"
    for _ in range(100):  # until it has its lock: the screen then shows it running
        if lock.held():
            return f"scout started (pid {lock.owner_pid()})"
        time.sleep(0.2)
    try:
        status = json.loads(Path(CONF.SERVICES_STATUS).read_text())['jobs'].get('scout')
    except (OSError, ValueError, KeyError):
        status = None
    return f"the scout did not start: {status or 'the service that runs is an older one, restart it'}"


def scout_turn_off() -> str:
    """Turn the scout off and stop the one that runs: it leaves its nodes and saves"""
    CONF.save_setting(SCOUT_ON, False)  # first: the service does not start it again
    lock = UTILS.OwnerLock(SCOUT_LOCK)
    pid = lock.owner_pid()
    if not lock.held() or pid is None:
        return "the scout is off"
    os.kill(pid, signal.SIGTERM)
    for _ in range(100):
        if not lock.held():
            return "scout stopped"
        time.sleep(0.2)
    return f"the scout (pid {pid}) is still stopping"


def scout_restart() -> str:
    """Stop and restart the scout via the service."""
    scout_turn_off()
    result = scout_turn_on()
    return "scout restarted" if result.startswith("scout started") else result


class ScoutJob:
    """The scout in the service, one round every few seconds (LAUNCHtiller services): it runs in a process
    of its own while the user has it on (SCOUT_ON), and stops with the service. A scout started by hand
    is left alone: the job starts none beside it, and does not stop it"""

    RETRY = 60  # s before a new start after one that ended by itself
    STOP_WAIT = 8  # s for it to leave its nodes, then it is killed: less than SERVICES.ServiceProcess.STOP_WAIT

    def __init__(self):
        self.lock = UTILS.OwnerLock(SCOUT_LOCK)
        self.process = None
        self.failed_at = 0
        self.status = 'waiting for its first check'

    def round(self):
        wanted = scout_wanted()
        if self.process is not None and self.process.poll() is not None:
            code, self.process = self.process.returncode, None
            if wanted:
                self.failed_at = time.time()
                self.status = f"error: the scout ended (exit {code}), see {CONF.SCOUT_LOG}"
        if self.process is not None:
            if wanted:
                self.status = self.running_status()
            else:
                self.process.terminate()  # collected at a next round
                self.status = 'stopping'
        elif self.lock.held():
            self.status = f"run by hand (pid {self.lock.owner_pid()})"
        elif not wanted:
            self.failed_at = 0
            self.status = 'off: start it in the NODE SCOUT tab'
        elif time.time() - self.failed_at >= self.RETRY:
            try:
                self.start()
            except OSError as e:
                self.failed_at = time.time()
                self.status = f"error: {e}"

    def start(self):
        CONF.SCOUT_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(CONF.SCOUT_LOG, 'ab') as log:
            self.process = subprocess.Popen(
                [sys.executable, '-m', 'src.LAUNCHtiller', 'scout', '--service', str(os.getpid())],
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True, cwd=os.getcwd())
        self.status = f"starting (pid {self.process.pid})"

    def running_status(self) -> str:
        state, pid = scout_status(), self.process.pid
        if not state or state.get('pid') != pid:
            return f"starting (pid {pid})"
        if state['next_round']:
            return f"waiting (pid {pid}): the next round at {time.strftime('%H:%M', time.localtime(state['next_round']))}"
        return f"running (pid {pid}) | {state['timing']} nodes timed now, {state['addresses']:,} addresses"

    def terminate(self):
        """Ask it to stop, without waiting"""
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()

    def stop(self):
        """Stop the scout this job started"""
        if self.process is None:
            return
        self.terminate()
        try:
            self.process.wait(self.STOP_WAIT)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.process = None


def scout_view(db_path=None) -> dict:
    """What the screen shows: nodes (dicts, the ones that answered in the last SCOUT_FORGET_S, the best
    first), farmers (scout_farmers), blocks (dicts, the newest first), of the last SCOUT_HISTORY_S"""
    if not Path(db_path or CONF.DB_NODES).exists():
        return dict(nodes=[], farmers=[], blocks=[])
    since = time.time() - SCOUT_HISTORY_S
    conn = scout_connect(db_path)
    try:
        conn.row_factory = sqlite3.Row
        nodes = [dict(row) for row in conn.execute("SELECT * FROM nodes WHERE seen > ?", (time.time() - SCOUT_FORGET_S,))]
        blocks = [dict(row) for row in conn.execute("SELECT * FROM node_blocks WHERE time > ? "
                                                 "ORDER BY height DESC, time DESC", (since,))]
    finally:
        conn.close()
    useful = [(b['farmer'], b['first']) for b in blocks if b['useful']]
    farmers = scout_farmers(useful)
    firsts, doors = Counter(first for _, first in useful), {}
    for farmer in farmers:
        for name in farmer['doors']:
            doors[name] = doors.get(name, 0) + farmer['share']
    for node in nodes:
        node['firsts'], node['first_share'] = firsts[node['name']], firsts[node['name']] / max(len(useful), 1)
        node['door_share'] = doors.get(node['name'], 0)  # the share of the useful blocks its farmers make
        node['uptime'] = scout_uptime((node['up_day'], node['up_week'], node['up_month']), node['tracked'])
        node['area'] = '-' if node['ours'] else ip_area(node['host'])
        node['region'] = '-' if node['ours'] else AREAS[node['area']][1] if node['area'] in AREAS else '?'
    nodes.sort(key=lambda node: (node['delay_ms'] is None and not node['firsts'],
                                 scout_rank(node['delay_ms'], node['firsts'], len(useful))))
    return dict(nodes=nodes, farmers=farmers, blocks=blocks)


def scout_short(name: str) -> str:
    """host:port, without the port when it is the usual one"""
    return name.removesuffix(f':{CONF.full_node_port}') if name else '-'


# -- the world map --

MAP_AREAS_FROM = 145  # columns: a narrower map shows the regions, the delays of the areas would touch
REGION_PLACES = {'NA': (42, -98), 'EU': (52, 18), 'AP': (30, 104), 'LA': (-12, -58), 'AF': (6, 20)}  # latitude, longitude


MAP_TOP, MAP_BOTTOM = 80, -56  # the latitudes on the map


def map_rows(columns: int) -> int:
    """How high a map of this width is: a character is 2 x 4 dots, a dot as many degrees wide as high"""
    return math.ceil((MAP_TOP - MAP_BOTTOM) * columns / 720)


MAP_DOTS = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))  # the bits of a braille character, by row and column


@functools.lru_cache(8)
def world_map(columns: int) -> list:
    """The land in braille dots, as rows of text this wide: every dot of the coast, one dot a character inside"""
    rings = json.loads((Path('resources') / 'world_land.json').read_text())['rings']  # flat: longitude, latitude, ...
    edges = [(*ring[i - 2:i], *ring[i:i + 2]) if i else (*ring[-2:], *ring[:2]) for ring in rings for i in range(0, len(ring), 2)]
    degrees = 180 / columns  # of a dot
    high, wide = 4 * map_rows(columns), 2 * columns
    land = [[False] * wide for _ in range(high)]
    for y, row in enumerate(land):
        latitude = MAP_TOP - (y + 0.5) * degrees
        # where the coasts cross this latitude: land from the first to the second, from the third to the fourth...
        coasts = sorted(x1 + (latitude - y1) * (x2 - x1) / (y2 - y1) for x1, y1, x2, y2 in edges
                        if (y1 > latitude) != (y2 > latitude))
        for west, east in zip(coasts[::2], coasts[1::2]):
            for x in range(max(math.ceil((west + 180) / degrees - 0.5), 0), min(math.ceil((east + 180) / degrees - 0.5), wide)):
                row[x] = True
    cells = [[0] * columns for _ in range(high // 4)]
    for y, row in enumerate(land):
        for x, on_land in enumerate(row):
            if on_land and ((x % 2 == 0 and y % 4 == x % 4) or not all(
                    land[b][a] for a, b in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)) if 0 <= a < wide and 0 <= b < high)):
                cells[y // 4][x // 2] |= MAP_DOTS[y % 4][x % 2]
    return [''.join(chr(0x2800 + cell) for cell in row) for row in cells]


def map_place(place: str, columns: int) -> tuple:
    """The (row, column) of a region, or of an area, on world_map"""
    latitude, longitude = REGION_PLACES[place] if place in REGION_PLACES else AREAS[place][2:4]
    return int((MAP_TOP - latitude) * columns / 720), int((longitude + 180) * columns / 360)


MAP_TAGS = ('avg: ', 'best: ')  # before the delays on the map


def map_labels(marks: list, columns: int) -> list:
    """Where the delays of the map go: (row, column, text, line, place), from (place, delay, best delay), the
    place with most nodes first. line 0, the delay, in the middle of its place, and 1, the best one under it,
    where there is room; then their MAP_TAGS, on the places with room for them: a tag never costs a delay"""
    def spot(place, line, text):
        y, x = map_place(place, columns)
        y, x = y + line, min(max(x - len(text) // 2, 0), columns - len(text))
        return y, x, {(y, c) for c in range(x, x + len(text))}

    taken, labels = set(), {}  # labels: {place: [(row, column, text) of each line]}
    for line in range(2):
        for place, *delays in marks:
            y, x, cells = spot(place, line, f" {delays[line]} ")
            if delays[line] != '-' and not cells & taken and (line == 0 or place in labels):
                taken |= cells
                labels.setdefault(place, []).append((y, x, f" {delays[line]} "))
    for place, lines in labels.items():
        own = {(y, c) for y, x, text in lines for c in range(x, x + len(text))}
        tagged = [f" {MAP_TAGS[line]}{text[1:]}" for line, (_, _, text) in enumerate(lines)]
        spots = [spot(place, line, text) for line, text in enumerate(tagged)]
        cells = set().union(*(s[2] for s in spots))
        if not cells & (taken - own):
            taken |= cells
            labels[place] = [(y, x, text) for (y, x, _), text in zip(spots, tagged)]
    return [(y, x, text, line, place) for place, lines in labels.items() for line, (y, x, text) in enumerate(lines)]
