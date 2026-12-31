"""The node scout (SCOUT.scout_*): a round against fake full nodes, how the blocks are scored, which
nodes stay, the DB, and the rows of its screen"""
import asyncio
import gzip
import os
import sqlite3
import subprocess
import sys
import threading
import time

import pytest
from aiohttp import web
from chia.protocols import full_node_protocol
from chia.protocols.outbound_message import Message, NodeType
from chia.protocols.protocol_message_types import ProtocolMessageTypes as T
from chia.protocols.shared_protocol import Handshake, default_capabilities, protocol_version
from chia.server.server import ssl_context_for_server
from chia_rs.sized_bytes import bytes32
from chia_rs.sized_ints import uint8, uint16, uint32, uint128

import src.CONFtiller as CONF
import src.SCREENStiller as SCREENS
import src.SCOUTtiller as SCOUT
import src.UTILStiller as UTILS
from src.SCOUTtiller import Scout, ScoutBlock, ScoutLink, ScoutNode

FARMER = 'ab' * 32


def record(fees):
    return {'farmer_puzzle_hash': '0x' + FARMER, 'fees': fees}


def scout(tmp_path, *nodes):
    s = Scout(db_path=tmp_path / 'nodes.db', log=lambda text: None)
    s.nodes = {node.name: node for node in nodes}
    return s


def node(name, **fields):
    return ScoutNode(f'{name}:8444', name, 8444, **fields)


def announced(s, times):
    return ScoutBlock(first_at=100.0, wall=time.time(), seen={f'{name}:8444': 100.0 + at for name, at in times.items()},
                      header_hash=f'{s.counted:064x}', height=500 + s.counted)


def test_the_ping_is_taken_away_and_only_blocks_with_fees_are_useful(tmp_path):
    s = scout(tmp_path, node('near', rtt_ms=10.0), node('far', rtt_ms=300.0), node('mid', rtt_ms=40.0))
    # far tells us 100 ms after near, but it is 145 ms further away: it had the block first
    SCOUT.scout_score(s, announced(s, {'near': 0, 'far': 0.1, 'mid': 0.05}), record(5))
    assert s.nodes['far:8444'].delays == [0] and abs(s.nodes['near:8444'].delays[0] - 45) < 1
    assert [row[1:] for row in s.history] == [(FARMER, 'far:8444')]
    SCOUT.scout_score(s, announced(s, {'near': 0, 'far': 0.1, 'mid': 0.05}), record(0))  # an empty block
    SCOUT.scout_score(s, announced(s, {'near': 0, 'far': 0.1, 'mid': 0.05}), None)  # our node did not answer
    assert len(s.history) == 1 and [row[-1] for row in s.new_blocks] == [1, 0, None]
    assert len(s.nodes['near:8444'].delays) == 3 and len(s.nodes['near:8444'].useful_delays) == 1
    assert s.nodes['near:8444'].delay_ms is None  # too few blocks to say


def test_the_delay_is_the_median_and_an_old_timing_does_not_count(tmp_path):
    s = scout(tmp_path, node('a'), node('b'), node('c'))
    for late in (0.1, 0.2, 0.3, 0.4, 9.0):
        SCOUT.scout_score(s, announced(s, {'a': 0, 'b': late, 'c': 0.5}), record(0))
    assert abs(s.nodes['b:8444'].delay_ms - 300) < 1 and s.nodes['b:8444'].samples == 5
    s.nodes['b:8444'].timed -= 7 * 86_400
    SCOUT.scout_score(s, announced(s, {'a': 0, 'b': 0.7, 'c': 0.5}), record(0))
    assert len(s.nodes['b:8444'].delays) == 1


def test_doors_of_the_farmers():
    farmers = SCOUT.scout_farmers([('big', 'x')] * 3 + [('big', 'y')] + [('small', 'y')])
    assert [f['farmer'] for f in farmers] == ['big', 'small'] and farmers[0]['share'] == 0.8
    assert farmers[0]['first'] == [('x', 0.75), ('y', 0.25)] and farmers[0]['doors'] == ['x']
    assert farmers[1]['doors'] == []  # one block is too few
    assert SCOUT.scout_farmers([]) == []


def test_the_uptime(tmp_path):
    day, always, half, gone = 86_400, node('a'), node('b'), node('c')
    for i in range(61):  # a dial a day, two months
        SCOUT.scout_track(always, True, 1e9 + i * day)
        SCOUT.scout_track(half, i % 2 == 0, 1e9 + i * day)
        SCOUT.scout_track(gone, i < 60, 1e9 + i * day)

    def uptime(n):
        return SCOUT.scout_uptime((n.up_day, n.up_week, n.up_month), n.tracked)
    assert uptime(always) == pytest.approx((1, 1, 1)) and uptime(half)[2] == pytest.approx(0.5, abs=0.03)
    assert uptime(gone)[0] < 0.4 and uptime(gone)[2] > 0.95  # down today, up the rest of the month
    # by the time, not by the dials: down for an hour with a dial a minute, after 10 days up
    often = node('d')
    for i in range(11):
        SCOUT.scout_track(often, True, 1e9 + i * day)
    for i in range(60):
        SCOUT.scout_track(often, False, 1e9 + 10 * day + 60 * (i + 1))
    assert uptime(often)[1] > 0.98
    new = node('e')
    SCOUT.scout_track(new, True, 1e9)
    assert uptime(new) is None
    SCOUT.scout_track(new, True, 1e9 + 30 * day)  # we were away: it counts for a day and a half
    assert new.tracked == 1.5 * day and uptime(new) == pytest.approx((1, 1, 1))


def test_which_dials_count_in_the_uptime(tmp_path):
    then = time.time() - 86_400
    up, down, other, never = node('up', seen=then, tried=then), node('down', seen=then, tried=then), node('other'), node('never')
    s = scout(tmp_path, up, down, other, never)
    SCOUT.scout_released(s, down)  # nobody else answers: our connection can be down
    assert down.tracked == 0 and down.fails == 1
    s.linked, other.ready_at = {other.name: other}, 5.0
    s.leaving = True
    SCOUT.scout_released(s, down)  # cut short by the end of the round
    assert down.tracked == 0 and down.fails == 1
    s.leaving, up.ready_at, up.peak = False, 5.0, 1
    for n in (up, down, never):
        SCOUT.scout_released(s, n)
    assert (up.up_day > 0.6, down.up_day, never.tried) == (True, 0, 0) and down.tracked == pytest.approx(86_400, abs=5)


def test_a_db_made_before_the_uptime(tmp_path):
    s = scout(tmp_path, node('a', seen=time.time(), changed=True))
    SCOUT.scout_write(s)
    conn = sqlite3.connect(s.db_path)
    for column in SCOUT.SCOUT_NEW_COLUMNS:
        conn.execute(f'ALTER TABLE nodes DROP COLUMN {column}')
    conn.commit()
    conn.close()
    SCOUT.scout_load(s)
    assert s.nodes['a:8444'].tracked == 0 and SCOUT.scout_view(s.db_path)['nodes'][0]['uptime'] is None


class Closing:
    """A connection that can only be closed"""
    async def close(self):
        pass


def test_the_reference_stays_and_the_timed_ones_leave(tmp_path, monkeypatch):
    monkeypatch.setattr(SCOUT, 'SCOUT_REFERENCE', 2)

    async def run():
        s = scout(tmp_path)
        now = time.monotonic()
        # door: slow, but first with the farmer's blocks; best: the shortest delay; new: in the middle of its timing
        for name, delay, watched in (('door', 900.0, 12), ('best', 50.0, 12), ('good', 60.0, 12), ('slow', 800.0, 12),
                                     ('new', None, 3)):
            n = node(name, delay_ms=delay, link=ScoutLink.TIMING, ws=Closing(), ready_at=now - 60, peak=500, pongs=2,
                     watched=watched, next_ping=now + 99, next_keepalive=now + 99)
            s.nodes[n.name] = s.linked[n.name] = n
        lost = s.nodes['lost:8444'] = s.linked['lost:8444'] = node(
            'lost', link=ScoutLink.TIMING, ws=Closing(), ready_at=now - 60, peak=100, next_ping=now + 99, next_keepalive=now + 99)
        s.history = [(time.time(), FARMER, 'door:8444')] * 3
        SCOUT.scout_choose_reference(s)
        assert {n.host for n in s.nodes.values() if n.reference} == {'door', 'best'}
        SCOUT.scout_look_after(s)
        await asyncio.gather(*s.tasks)
        assert {n.host for n in s.nodes.values() if n.link == ScoutLink.LEAVING} == {'good', 'slow', 'lost'}
        days = {name: round((s.nodes[f'{name}:8444'].next_timing - time.time()) / 86_400) for name in ('good', 'slow')}
        assert days == {'good': 1, 'slow': 7} and lost.behind == 400  # a near one is timed again sooner

    asyncio.run(run())


def test_when_a_node_is_dialed_again(tmp_path):
    now = time.time()
    silent, answered, left = node('silent'), node('answered', seen=now - 3600), node('left', ready_at=1.0, link=ScoutLink.LOOKING)
    s = scout(tmp_path, silent, answered, left)
    waits = []
    for _ in range(4):
        SCOUT.scout_released(s, silent)
        waits.append(round((silent.next_dial - now) / 86_400))
    assert waits == [1, 4, 7, 7]  # an address that never answers: not every day
    SCOUT.scout_released(s, answered)
    assert round(answered.next_dial - now) == 600
    SCOUT.scout_released(s, left)
    assert left.fails == 0 and round(left.next_look - now) == 86_400
    assert round(left.next_timing - now) == SCOUT.SCOUT_EVERY_S  # it has no place for us: not again in this round
    looked = node('looked', ready_at=1.0, peak=500, link=ScoutLink.LEAVING)  # we left: still to be timed
    SCOUT.scout_released(s, looked)
    assert looked.next_timing == 0


def test_the_db_keeps_the_nodes_and_the_blocks(tmp_path):
    s = scout(tmp_path, node('1.0.0.1', seen=time.time(), version='2.7.6', changed=True), node('2.0.0.2', seen=time.time(), changed=True),
              node('3.0.0.3', fails=5, changed=True))  # never answered
    SCOUT.scout_score(s, announced(s, {'1.0.0.1': 0, '2.0.0.2': 0.2}), record(7))
    SCOUT.scout_write(s)
    again = Scout(db_path=s.db_path)
    SCOUT.scout_load(again)
    assert set(again.nodes) == {'1.0.0.1:8444', '2.0.0.2:8444'} and again.nodes['1.0.0.1:8444'].version == '2.7.6'
    assert again.history == s.history and not again.nodes['1.0.0.1:8444'].changed
    view = SCOUT.scout_view(s.db_path)
    assert view['nodes'][0]['name'] == '1.0.0.1:8444' and view['nodes'][0]['first_share'] == 1.0
    assert view['nodes'][0]['region'] == 'AP' and view['blocks'][0]['lead_ms'] == 200.0
    assert SCOUT.scout_view(tmp_path / 'none.db') == dict(nodes=[], farmers=[], blocks=[])


def test_being_first_with_the_only_block_is_not_much():
    assert SCOUT.scout_rank(650, 1, 1) > SCOUT.scout_rank(240, 0, 1)
    assert SCOUT.scout_rank(900, 60, 1000) < SCOUT.scout_rank(400, 0, 1000)


def test_the_areas_of_the_addresses():
    areas = {'78.46.73.83': 'CEN', '2a01:4f8::1': 'CEN', '2003:c0::1': 'CEN', '240e:b8f::1': 'CHI', '2001:e68:690d::1': 'SEA',
             'localhost': '?'}
    assert {host: SCOUT.ip_area(host) for host in areas} == areas
    assert {area[1] for area in SCOUT.AREAS.values()} == set(SCOUT.REGION_NAMES) - {'?'}
    assert SCOUT.country_area('NA', 'US', -122.0) == 'USW' and SCOUT.country_area('AF', 'KE', 37.0) == 'AFR'


def test_the_table_of_the_areas(tmp_path, monkeypatch):
    rows = ['1.0.0.0,1.0.3.255,OC,AU,,,-27,153', '1.0.4.0,1.0.15.255,AS,CN,,,26,119', '1.0.16.0,1.0.79.255,AS,JP,,,35,139',
            '1.0.80.0,1.0.80.255,ZZ,ZZ,,,0,0', '1.0.96.0,1.0.111.255,NA,US,,"A, B",40,-120',
            '2a01:4f8::,2a01:4f8:ffff:ffff:ffff:ffff:ffff:ffff,EU,DE,,,51,9', '2a01:e00::,2a01:e00:ffff:ffff:ffff:ffff:ffff:ffff,EU,FR,,,48,2']
    with gzip.open(tmp_path / 'table.csv.gz', 'wt') as f:
        f.write('\n'.join(rows))
    SCOUT.build_ip_areas(tmp_path / 'table.csv.gz', tmp_path / 'areas')
    monkeypatch.setattr(SCOUT, 'IP_AREAS', tmp_path / 'areas')
    SCOUT.ip_areas.cache_clear()
    try:  # 1.0.0.0/20 is 1/4 Oceania: it goes to China
        assert [SCOUT.ip_area(ip) for ip in ('1.0.0.1', '1.0.16.1', '1.0.79.1', '1.0.100.1', '0.0.0.1', '2a01:4f8::1', '2a01:e00:5::1')] == [
            'CHI', 'JAP', 'JAP', 'USW', '?', 'CEN', 'FRA']
    finally:
        SCOUT.ip_areas.cache_clear()


def test_the_numbers_on_the_map_do_not_touch():
    marks = [(area, '840 ms', '340 ms') for area in SCOUT.AREAS]
    for columns, delays in ((SCOUT.MAP_AREAS_FROM, 0), (259, len(marks))):
        labels = SCOUT.map_labels(marks, columns)
        assert sum(label[3] == 0 for label in labels) == len(marks)  # every delay, the best ones where there is room
        assert sum(label[3] == 1 for label in labels) >= delays
        assert sum('avg: ' in label[2] for label in labels) >= delays * 3 // 4  # the tags too, never instead of a delay
        cells = [(y, c) for y, x, text, _, _ in labels for c in range(x, x + len(text))]
        assert len(cells) == len(set(cells)) and all(0 <= y < SCOUT.map_rows(columns) and 0 <= c < columns for y, c in cells)


def test_only_public_addresses(tmp_path):
    s = scout(tmp_path)
    for host, port in (('192.168.1.4', 8444), ('127.0.0.1', 8444), ('name', 8444), ('8.8.8.8', 0), ('8.8.8.8', 8444),
                       ('8.8.8.8', 8444)):
        SCOUT.scout_add_address(s, host, port, time.time() - 86_400)
    SCOUT.scout_add_address(s, '9.9.9.9', 8444, time.time() - 30 * 86_400)  # nobody saw it for a month
    assert list(s.nodes) == ['8.8.8.8:8444']
    SCOUT.scout_add_address(s, '8.8.8.8', 8444, time.time() + 9e9)  # a wrong clock
    assert s.nodes['8.8.8.8:8444'].heard <= time.time()


def test_the_world_map():
    for columns, height in ((45, 9), (90, 17), (198, 38)):
        world = SCOUT.world_map(columns)
        assert len(world) == height == SCOUT.map_rows(columns) and {len(row) for row in world} == {columns}
        for region in SCOUT.REGION_PLACES:  # the numbers are on land, inside the map
            y, x = SCOUT.map_place(region, columns)
            assert world[y][x] != chr(0x2800) and 4 < x < columns - 4
        middle = world[int(80 * columns / 720)]  # the equator: sea at 30° west, land at 25° east
        assert middle[int(150 * columns / 360)] == chr(0x2800) and bin(ord(middle[int(205 * columns / 360)]) - 0x2800).count('1') == 1  # inside: one dot
    n = dict(ours=0, behind=0, delay_ms=200.0)
    view = dict(nodes=[dict(n, name='a', region='EU'), dict(n, name='b', region='NA'), dict(n, name='c', region='EU', delay_ms=100.0)])
    assert SCREENS.scout_region_rows(view) == [
        ['Europe, Middle East', '2', '100%', '200 ms', 'c', '100 ms'],
        ['North America', '1', '100%', '200 ms', 'b', '200 ms']]


def test_the_color_of_a_delay():
    regions = [dict(place=place, delay=delay, best=best) for place, delay, best in
               (('NA', 700, 300), ('EU', 1_500, 300), ('AF', None, None), ('?', 9_000, 10))]
    scales = SCREENS.map_delay_scales(regions)
    assert scales == [(700, 1_500), (300, 300)]  # from what is on the map: not from the nodes of a place not known
    last = SCREENS.MAP_DELAY_STEPS - 1
    assert [SCREENS.map_delay_step(ms, scales[0]) for ms in (700, 1_101, 1_500)] == [0, last // 2 + 1, last]
    assert SCREENS.map_delay_step(300, scales[1]) == 0  # one delay only
    assert SCREENS.map_delay_scales([]) == [None, None]


class FakeNode:
    """The other side of a connection: the handshake, its height, pongs; then what the test says"""
    def __init__(self):
        self.ws, self.hello, self.asked = None, None, []

    async def handle(self, request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for raw in ws:
            message = Message.from_bytes(raw.data)
            if message.type != T.handshake.value:
                self.asked.append(message.type)
                continue
            self.hello, self.ws = Handshake.from_bytes(message.data), ws
            await self.say(T.handshake, Handshake('mainnet', protocol_version[NodeType.FULL_NODE], '9.9.9', uint16(8444),
                                                  uint8(1), default_capabilities[NodeType.FULL_NODE]))
            await self.say(T.new_peak, peak(499, b'\x09' * 32, b'\x08' * 32))
        return ws

    async def say(self, kind, body):
        await self.ws.send_bytes(bytes(Message(uint8(kind.value), None, bytes(body))))


def peak(height, header_hash, unfinished):
    return full_node_protocol.NewPeak(bytes32(header_hash), uint32(height), uint128(1), uint32(height - 1), bytes32(unfinished))


def test_a_round_with_fake_nodes(tmp_path, monkeypatch):
    monkeypatch.setattr(CONF, 'SCOUT_SSL_DIR', tmp_path / 'ssl')
    monkeypatch.setattr(CONF, 'SCOUT_STATUS', tmp_path / 'status.json')
    monkeypatch.setattr(SCOUT, 'SCOUT_WARMUP_S', 0.2)
    monkeypatch.setattr(SCOUT, 'SCOUT_SETTLE_S', 0.5)

    async def answer(method, **kwargs):
        return {'block_record': record(3)} if method == 'get_block_record' else {'connections': []}
    monkeypatch.setattr(SCOUT.RPC, 'fetch_rpc_node', answer)

    async def no_addresses(s):
        pass
    monkeypatch.setattr(SCOUT, 'scout_find_addresses', no_addresses)

    async def until(ready):
        for _ in range(200):
            if ready():
                return
            await asyncio.sleep(0.05)
        pytest.fail('it did not happen in 10 s')

    async def run():
        SCOUT.scout_ssl_context()
        folder = tmp_path / 'ssl'
        ssl = ssl_context_for_server(folder / 'ca.crt', folder / 'ca.key', folder / 'scout.crt', folder / 'scout.key',
                                     check_permissions=False)
        fakes, runners, s = [FakeNode() for _ in range(3)], [], scout(tmp_path)
        for fake in fakes:
            app = web.Application()
            app.router.add_get('/ws', fake.handle)
            runners.append(web.AppRunner(app))
            await runners[-1].setup()
            site = web.TCPSite(runners[-1], '127.0.0.1', 0, ssl_context=ssl)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            s.nodes[f'127.0.0.1:{port}'] = ScoutNode(f'127.0.0.1:{port}', '127.0.0.1', port)
        names, stop = list(s.nodes), asyncio.Event()
        task = asyncio.ensure_future(SCOUT.scout_round(s, 60, stop))
        try:
            await until(lambda: len(s.linked) == 3 and all(n.link == ScoutLink.TIMING for n in s.linked.values()))
            await until(lambda: all(T.request_peers.value in fake.asked for fake in fakes))
            assert all(fake.hello.node_type == 1 for fake in fakes)
            for i in (1, 0, 2):  # the second node is the first
                await fakes[i].say(T.new_unfinished_block2, full_node_protocol.NewUnfinishedBlock2(bytes32(b'\x03' * 32), None))
                await asyncio.sleep(0.1)
                await fakes[i].say(T.new_peak, peak(500, b'\x04' * 32, b'\x03' * 32))
            await until(lambda: s.counted == 1)
            assert s.history[0][1:] == (FARMER, names[1])
            assert [n.watched for n in s.nodes.values()] == [1, 1, 1] and s.nodes[names[0]].version == '9.9.9'
            await fakes[2].say(T.new_unfinished_block2, full_node_protocol.NewUnfinishedBlock2(bytes32(b'\x03' * 32), None))
            await asyncio.sleep(0.3)
            assert not s.blocks  # a late announcement does not open the block again
        finally:
            stop.set()
            await task
            for runner in runners:
                await runner.cleanup()
        assert not s.linked and all(n.link == ScoutLink.FREE and n.ws is None for n in s.nodes.values())
        assert len(SCOUT.scout_view(s.db_path)['blocks']) == 1

    asyncio.run(run())


def test_the_rows_of_the_screen(tmp_path):
    s = scout(tmp_path, node('1.0.0.1', seen=time.time(), rtt_ms=90.0), node('78.0.0.2', seen=time.time(), delay_ms=500.0, rtt_ms=20.0, behind=0),
              node('24.0.0.3', seen=time.time(), delay_ms=300.0, behind=50))
    for n in s.nodes.values():
        n.changed = True
    for _ in range(3):
        SCOUT.scout_score(s, announced(s, {'78.0.0.2': 0, '24.0.0.3': 0.2}), record(7))
    SCOUT.scout_write(s)
    view = SCOUT.scout_view(s.db_path)

    def names(order, search=''):
        return [row[0] for row in SCREENS.scout_rows('NODES', view, None, search, order)[0]]
    assert names('best') == names('first') == ['78.0.0.2', '24.0.0.3', '1.0.0.1']  # often first: before a shorter delay
    assert names('delay') == ['24.0.0.3', '78.0.0.2', '1.0.0.1'] and names('ping')[0] == '78.0.0.2'
    assert names('best', 'america') == ['24.0.0.3'] and names('best', 'behind') == ['24.0.0.3']
    rows, keys, gray, found = SCREENS.scout_rows('NODES', view, {'connected': ['78.0.0.2:8444']}, '', 'best')
    assert gray == {2} and found == 3 and rows[0][3] == '100.0%' and rows[0][-1] == 'connected'
    rows, keys, _, _ = SCREENS.scout_rows('FARMERS', view, None, '', 'best')
    assert rows[0][0].startswith('xch1') and rows[0][3] == 'door 78.0.0.2 100%' and keys[0] == ('address', rows[0][0])
    assert SCREENS.scout_rows('BLOCKS', view, None, '', 'best')[1][0] == ('block', view['blocks'][0]['height'])
    state = dict((str(row[0]), row[1]) for row in SCREENS.scout_state_rows(None, view))
    assert state['scout'] == 'off' and state['nodes that answer'].startswith('3,') and state['synced'] == '1 of 2 (50%)'
    assert state['left at once'].startswith('1,')
    assert state['addresses'] == '3 IPv4, 0 IPv6' and state['reliable'].startswith('not known yet')
    view['nodes'][0]['uptime'], view['nodes'][1]['uptime'] = (1.0, 0.95, 0.5), (1.0, 0.8, 1.0)
    view['nodes'][2]['host'] = '2a01::1'
    state = dict((str(row[0]), row[1]) for row in SCREENS.scout_state_rows(None, view))
    assert state['addresses'] == '2 IPv4, 1 IPv6' and state['reliable'] == '1 of 2 (50%), up 90% of the last week'


# -- the scout in the service --

HOLDS_THE_LOCK = """
import fcntl, os, sys, time
f = open(sys.argv[1], 'a+')
fcntl.flock(f, fcntl.LOCK_EX)
f.truncate(0); f.write(f'{os.getpid()} roto'); f.flush()
time.sleep(30)
"""


@pytest.fixture
def scout_job(tmp_path, monkeypatch):
    """A ScoutJob on files of its own, with a process that only holds the lock in place of the scout"""
    settings, real_popen = {}, subprocess.Popen

    def fake_scout(args=None, **kw):
        if args is not None:
            assert args[1:] == ['-m', 'src.LAUNCHtiller', 'scout', '--service', str(os.getpid())]
        runtime = tmp_path / 'runtime'
        runtime.mkdir(exist_ok=True)
        process = real_popen([sys.executable, '-c', HOLDS_THE_LOCK, str(runtime / 'scout.lock')], **kw)
        wait_for(lambda: UTILS.OwnerLock('scout', runtime).held())
        started.append(process)
        return process

    started = []
    monkeypatch.setattr(SCOUT.subprocess, 'Popen', fake_scout)
    monkeypatch.setattr(SCOUT.CONF, 'load_setting', lambda name, default=None: settings.get(name, default))
    monkeypatch.setattr(SCOUT.CONF, 'save_setting', settings.__setitem__)
    monkeypatch.setattr(SCOUT.CONF, 'DB_FOLDER', tmp_path)
    monkeypatch.setattr(SCOUT.CONF, 'SCOUT_STATUS', tmp_path / 'scout_status.json')
    monkeypatch.setattr(SCOUT.CONF, 'SCOUT_LOG', tmp_path / 'scout.log')
    yield SCOUT.ScoutJob(), settings, started, fake_scout
    for process in started:
        process.kill()
        process.wait()


def wait_for(check):
    end = time.time() + 10
    while not check():
        assert time.time() < end
        time.sleep(0.02)


def test_the_service_runs_the_scout_only_while_it_is_on_and_stops_it(scout_job):
    job, settings, started, _ = scout_job
    job.round()
    assert not started and job.status.startswith('off')  # never without the user
    settings[SCOUT.SCOUT_ON] = True
    job.round()
    job.round()
    assert len(started) == 1 and job.status == f"starting (pid {started[0].pid})"
    settings[SCOUT.SCOUT_ON] = False  # turned off on the screen
    job.round()
    started[0].wait(5)
    job.round()
    assert job.process is None and job.status.startswith('off')
    settings[SCOUT.SCOUT_ON] = True
    job.round()
    job.stop()  # the service stops
    assert len(started) == 2 and started[1].poll() is not None and settings[SCOUT.SCOUT_ON]


def test_a_scout_that_ended_by_itself_is_started_again_after_a_while(scout_job):
    job, settings, started, _ = scout_job
    settings[SCOUT.SCOUT_ON] = True
    job.round()
    started[0].kill()
    started[0].wait()
    job.round()
    assert len(started) == 1 and job.status.startswith('error: the scout ended')
    job.failed_at -= job.RETRY
    job.round()
    assert len(started) == 2


def test_the_service_leaves_a_scout_started_by_hand_alone(scout_job):
    job, settings, started, fake_scout = scout_job
    by_hand = fake_scout()
    settings[SCOUT.SCOUT_ON] = True
    job.round()
    job.stop()
    assert started == [by_hand] and by_hand.poll() is None
    assert job.status == f"run by hand (pid {by_hand.pid})"


def test_the_screen_turns_the_scout_on_and_off(scout_job):
    _, settings, _, fake_scout = scout_job
    assert SCOUT.scout_turn_on() == "the scout is on: it starts with the service" and settings[SCOUT.SCOUT_ON]
    scout = fake_scout()
    threading.Thread(target=scout.wait, daemon=True).start()
    assert SCOUT.scout_turn_off() == "scout stopped" and not settings[SCOUT.SCOUT_ON]


def test_the_scout_stops_when_its_service_is_gone():
    async def run(service):
        stop = asyncio.Event()
        task = asyncio.create_task(SCOUT.scout_follow_service(service, stop))
        await asyncio.sleep(0.05)
        task.cancel()
        return stop.is_set()
    assert not asyncio.run(run(os.getppid()))
    assert asyncio.run(run(1 if os.getppid() != 1 else 2))


def test_a_block_waits_until_our_node_has_it(tmp_path, monkeypatch):
    asked = []

    async def answer(method, **kwargs):
        asked.append(kwargs['header_hash'])
        return {'block_record': record(3)}
    monkeypatch.setattr(SCOUT.RPC, 'fetch_rpc_node', answer)
    ours, others = node('ours', ours=1, peak=99), [node(name, rtt_ms=0) for name in 'abc']
    s = scout(tmp_path, ours, *others)
    s.linked = {n.name: n for n in s.nodes.values()}

    def block(age):
        at = time.monotonic() - age
        s.blocks[b'k'] = ScoutBlock(at, time.time() - age, {n.name: at + i for i, n in enumerate(others)},
                                    header_hash='cd' * 32, height=100)
    block(30)
    asyncio.run(SCOUT.scout_score_blocks(s))
    assert not asked and s.blocks and s.counted == 0  # not asked: our node would log a warning
    ours.peak = 100
    asyncio.run(SCOUT.scout_score_blocks(s))
    assert len(asked) == 1 and not s.blocks and s.counted == 1 and s.error is None
    ours.peak = 99
    block(SCOUT.SCOUT_OURS_S + 1)  # our node does not follow: scored without its record
    asyncio.run(SCOUT.scout_score_blocks(s))
    assert len(asked) == 1 and not s.blocks and s.counted == 2 and s.error == "our node is behind the others"
