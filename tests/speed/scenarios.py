"""The screens measured, each with something heavy to show, and their limits (see README.md).

A scenario: name; open: a function of OPEN; args: its arguments; steps: (name, keys) pressed one
after the other, each measured (a text is an action, see Probe.press); empty: the databases of db/ this roto starts without; live:
new rows go on coming, so its data is there when the rows are filled, not when they stop changing; why: what
makes it heavy. LIMITS has the limits of the ones that need their own."""
import curses

DOWN, PAGE_DOWN, RIGHT = curses.KEY_DOWN, curses.KEY_NPAGE, curses.KEY_RIGHT

MILLIONS = 'xch1n777zmsr74wgtm8efjezvzplel38xl2wv2dfs8jak04qawvs0t6q6dhf2x'  # 4.2 million coins, 1,805 hinted
POOL_NFT = 'xch14wtmqwp79phklgphxr5arqnyadsjjus26hter4spe435lccttkxq0xck2t'  # 130,000 coins
STORE = 'xch1q0ue7cpk520kgq5l6wmemu6j8rghd3pysmjgvtn4ht726nn4kvrsss5fmy'  # 3,997 hinted coins
MIRRORS = 'xch1q0y2mtu8ukhsusy8ex6jw8l07ngh7vak37agf0cuppr0fejf40hq5u7ds7'  # hinted to 1,187 stores
VAULT = 'xch12s44mmr49aygnv4ttnt2lxj799jswq4swy268qnhgu82406rpxcqrkey65'  # CATs of many kinds
NFT_HOLDER = 'xch1lwyu0as9lu2j7rpc8ey2hxkycdn54uvxmujruq9elm4cuvslvnjs4u6487'
BIG_BLOCK = 9743785  # 4,771 coins created
MEMECOIN = 'ec25b77bc54df637392d6a0f542de65f45020405d0f36ced723bff2870c378b1'  # the CAT with most trades
BIG_PUZZLE = ("select layered_puzzle_fingerprint from puzzles order by length(example_puzzle_reveal) desc limit 1",
              'db/DBiller_puzzles.db')
# the pool puzzle: its curried values are puzzle hashes with 87,000 coins
BUSY_PUZZLE = '24e044101e57b3d8c908b8a38ad57848afd29d3eecc439dba45f4412df4954fd|a8490702e333ddd831a3ac9c22d0fa26d2bfeaf2d33608deb22f0e0123eb0494'
MANY_TAIL = ("select tail_fingerprint from tails group by 1 order by count(*) desc limit 1", 'db/DBiller_tails.db')
BIG_BUNDLE = ("select '0x' || lower(hex(b.spend_bundle_hash)) from coin_spends s join spend_bundles b "
              "on b.id = s.spend_bundle_id group by s.spend_bundle_id order by count(*) desc limit 1",
              'db/DBiller_spend_bundles.db')
BIG_UNKNOWN = ("select mod_hash from unknown_mods order by length(code) desc limit 1", 'db/DBiller_puzzles.db')


def first_value(query):
    """A value picked in the databases of the run: (sql, path); a text is itself"""
    if isinstance(query, str):
        return query
    import sqlite3
    sql, path = query
    conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        return conn.execute(sql).fetchone()[0]
    finally:
        conn.close()


def _screen(S, state, screen, **data):
    S.open_child_screen(state.activeScope, state, screen, getattr(S, screen), **data)


def _under(S, state):
    """A scope to open from, as the table of a screen (some openers read the name of its parent)"""
    from src.TYPEStiller import Scope
    table = Scope('speed_table', None, state)
    table.parent_scope = state.activeScope
    return table


OPEN = {
    'screen': _screen,
    'address': lambda S, state, address: S.scopeAction_address_loader(_under(S, state), state, address),
    'link': lambda S, state, address: S.scopeAction_address_loader(_under(S, state), state, address, follow=False),
    'block': lambda S, state, height, tab=None: S.open_block(_under(S, state), state, height, tab),
    'bundle': lambda S, state, bundle: S.open_spend_bundle(_under(S, state), state, first_value(bundle)),
    'puzzle': lambda S, state, puzzle: S.scopeAction_open_puzzle(_under(S, state), state, first_value(puzzle)),
    'unknown': lambda S, state, mod: _screen(S, state, 'screen_unknown_mod_detail', mod_hash=first_value(mod)),
    'tail_cats': lambda S, state, tail: _screen(S, state, 'screen_tail_cats', fingerprint=first_value(tail), label=''),
    'pair': lambda S, state, base, quote: _screen(S, state, 'screen_trading_pair', base=base, quote=quote,
                                                 base_label=base[:8], quote_label=quote.upper()),
    'coin': lambda S, state, coin: _screen(S, state, 'screen_coin_record', coin_name=coin),
}

MOVE = [('table', ['table']), ('scroll', [PAGE_DOWN] * 5 + [DOWN] * 5)]  # into the table, then down in it


def tabs(n):
    return [(f'tab {i}', [RIGHT]) for i in range(1, n + 1)]


BLOCK_TABS = [(name, [f'block_tab={tab}']) for name, tab in (
    ('added', 'block_coins_added'), ('removed', 'block_coins_removed'), ('types', 'block_puzzle_types'),
    ('bundles', 'block_spend_bundles'))]


def menu(screen, why='', steps=MOVE, **more):
    return dict(name=screen.removeprefix('screen_'), open='screen', args={'screen': screen}, why=why, steps=steps,
                **more)


SCENARIOS = [
    dict(name='main_menu', open='screen', args={'screen': 'screen_main_menu'}, why='the biggest figlet menu', steps=[]),
    # full node
    menu('screen_blocks', 'the peak', [('next block', [RIGHT])]),
    dict(name='block_big', open='block', args={'height': BIG_BLOCK}, why='4,771 coins created', steps=BLOCK_TABS),
    menu('screen_blocks_vdf'),
    menu('screen_mempool', live=True),
    menu('screen_reorgs'),
    menu('screen_live_log', 'the whole chia log', live=True),
    menu('screen_log_heatmap', 'the whole chia log', tabs(3)),
    menu('screen_full_node_search'),
    menu('screen_node_scout', 'every node found', tabs(4)),
    menu('screen_spend_bundles', 'the mempool'),
    menu('screen_spend_bundles_all', '339,000 saved bundles'),
    menu('screen_spend_bundles_watch_later'),
    dict(name='bundle_big', open='bundle', args={'bundle': BIG_BUNDLE}, why='651 spends', steps=tabs(6)),
    # addresses and coins
    menu('screen_address_watchlist'),
    menu('screen_coin_watchlist'),
    dict(name='address_millions', open='address', args={'address': MILLIONS}, why='4.2 million coins, in the cache',
         live=True,
         steps=tabs(5)),
    dict(name='address_store', open='address', args={'address': STORE}, why='3,997 hinted coins', steps=tabs(5)),
    dict(name='address_mirrors', open='address', args={'address': MIRRORS}, why='hinted to 1,187 stores', steps=tabs(5)),
    dict(name='address_vault', open='address', args={'address': VAULT}, why='CATs of many kinds', steps=tabs(5)),
    dict(name='address_nfts', open='address', args={'address': NFT_HOLDER}, why='NFTs', steps=tabs(5)),
    dict(name='address_first_time', open='link', args={'address': POOL_NFT}, empty=['DBiller_cached_blockchain.db'],
         why='130,000 coins, not in the cache', steps=[]),
    dict(name='coin_nft', open='coin',
         args={'coin': '0xb827ccf5c46db9c45fda9946e9c6d67f3516ddbf34ca352e99b43eeee75a7149'}, steps=tabs(4), why='an NFT'),
    # puzzles
    menu('screen_puzzles_all'),
    menu('screen_puzzles_unknown_mods', '623 unknown mods'),
    menu('screen_name_the_unknown', 'the actions tab reads blocks of the node', tabs(2)),
    menu('screen_puzzle_classification'),
    dict(name='puzzle_big', open='puzzle', args={'puzzle': BIG_PUZZLE}, why='a reveal of 71,000 bytes', steps=tabs(4)),
    dict(name='puzzle_busy', open='puzzle', args={'puzzle': BUSY_PUZZLE}, why='2,955,000 spends, values with 87,000 coins',
         steps=tabs(4)),
    dict(name='unknown_mod_big', open='unknown', args={'mod': BIG_UNKNOWN}, why='58,000 bytes of code', steps=tabs(3)),
    # CATs
    menu('screen_cats'),
    menu('screen_cat_watchlist'),
    menu('screen_tails'),
    dict(name='tail_cats', open='tail_cats', args={'tail': MANY_TAIL}, why='2,060 CATs', steps=MOVE),
    dict(name='cat_price', open='screen', args={'screen': 'screen_cat_price', 'asset': MEMECOIN, 'ticker': None,
                                                'name': None}, why='43,000 trades', steps=tabs(3)),
    dict(name='cat_detail', open='screen', args={'screen': 'screen_cat_detail', 'asset': MEMECOIN, 'ticker': None,
                                                 'name': None}, why='43,000 trades', steps=tabs(1)),
    menu('screen_trading'),
    dict(name='trading_pair', open='pair', args={'base': MEMECOIN, 'quote': 'xch'}, why='43,000 trades', steps=[]),
    # services, offers, storage
    menu('screen_splash_saved', 'the saved offers'),
    menu('screen_splash_live'),
    menu('screen_services_overview'),
    menu('screen_services_network', '', tabs(1)),
    menu('screen_services_scanners', '', tabs(2)),
    menu('screen_services_index', '', tabs(2)),
    menu('screen_services_setup'),
    menu('screen_disk_use'),
    menu('screen_cache_db', '4.6 GB'),
    menu('screen_storage_spend_bundles', '339,000 saved bundles'),
    menu('screen_storage_splash_offers'),
]

# what a screen may take (README.md): at rest and while it loads
LIMIT = {'first_ms': 100, 'longest_frame_ms': 250, 'most_s': 1.0, 'all_s': 5.0, 'drawing_percent': 25}
LIMITS = {}  # scenario -> the limits it has in place of LIMIT, with the reason
