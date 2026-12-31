import src.CONFtiller as CONF
import src.SCREENStiller as SCREENS


def screen_preview(*args):
    """A screen not in SCREEN_LEVELS"""


def _shown(items):
    return [item[0] for item in items if SCREENS.screen_visible(item[1])]


def test_without_a_flag_only_the_ready_screens_and_their_menus(monkeypatch):
    monkeypatch.setattr(CONF, 'SHOW_LEVEL', 'ready')
    assert _shown(SCREENS.main_menu_items()) == ['full node', 'puzzles', 'CATs', 'offers', 'services', 'storage']
    assert _shown(SCREENS.full_node_menu_items()) == ['blocks', 'mempool', 'spend bundles', 'search', 'watchlist',
                                                      'blocks and vdf chains', 'heat maps', 'live log', 'node scout']
    assert _shown(SCREENS.storage_menu_items()) == ['disk use overview', 'cache blockchain DB', 'spend bundles DB',
                                                    'Splash offers DB']
    assert _shown(SCREENS.watchlist_menu_items()) == ['addresses', 'coins']
    assert _shown(SCREENS.spend_bundles_menu_items()) == ['patterns', 'all spend bundles', 'watch later']
    assert _shown(SCREENS.heatmaps_menu_items()) == ['reorgs', 'errors and warnings']
    services = [(name, screen, None, None) for name, screen in SCREENS.services_menu_items()]
    assert _shown(services) == ['overview', 'network services', 'chain scanners', 'catalog & index', 'setup wizard']
    assert SCREENS.screen_visible(SCREENS.screen_services_overview)
    assert SCREENS.screen_visible(SCREENS.screen_services_network)
    assert SCREENS.screen_visible(SCREENS.screen_services_scanners)
    assert SCREENS.screen_visible(SCREENS.screen_services_index)
    assert SCREENS.screen_visible(SCREENS.screen_services_setup)
    puzzles = [(name, screen, None, None) for name, screen in SCREENS.puzzles_menu_items()]
    assert _shown(puzzles) == ['all puzzles', 'unknown puzzle mods', 'name the unknown', 'classification', 'tails']
    cats = [(name, screen, None, None) for name, screen in SCREENS.cats_menu_items()]
    assert _shown(cats) == ['all CATs', 'watchlist']
    assert SCREENS.screen_visible(SCREENS.screen_puzzle_detail) and SCREENS.screen_visible(SCREENS.screen_cat_price)
    assert SCREENS.screen_visible(SCREENS.screen_cat_detail)
    assert SCREENS.screen_visible(SCREENS.screen_splash_live)  # the screens opened from services
    assert SCREENS.screen_visible(SCREENS.screen_splash_install)
    assert SCREENS.screen_visible(SCREENS.screen_splash_uninstall)
    assert SCREENS.screen_visible(SCREENS.screen_transaction)  # the spend bundle, from the mempool
    assert SCREENS.screen_visible(SCREENS.screen_coin_record)  # from the search, a block, the address viewer
    assert not SCREENS.screen_visible(screen_preview)  # a link to it: not in this version
    assert not SCREENS.screen_visible(SCREENS.screen_colors)  # dev
    assert SCREENS.screen_visible(SCREENS.screen_intro) and SCREENS.screen_visible(SCREENS.screen_main_menu)


def test_dev_adds_the_preview_screens_not_the_dev_ones(monkeypatch):
    monkeypatch.setattr(CONF, 'SHOW_LEVEL', 'preview')
    assert SCREENS.screen_visible(screen_preview)  # preview
    assert not SCREENS.screen_visible(SCREENS.screen_colors)  # dev
    assert not SCREENS.screen_visible(SCREENS.screen_dex)
    assert not SCREENS.screen_visible(SCREENS.screen_trading)
    assert not SCREENS.screen_visible(SCREENS.screen_trading_pair)


def test_deep_dev_every_screen(monkeypatch):
    monkeypatch.setattr(CONF, 'SHOW_LEVEL', 'dev')
    assert _shown(SCREENS.main_menu_items()) == [item[0] for item in SCREENS.main_menu_items()]
    assert SCREENS.screen_visible(screen_preview) and SCREENS.screen_visible(SCREENS.screen_colors)
    assert SCREENS.screen_level(screen_preview) == 'preview'  # the ! in a menu
    assert SCREENS.screen_level(SCREENS.screen_colors) == 'dev'  # the ##
    assert SCREENS.screen_released(SCREENS.screen_full_node)


def test_a_menu_takes_the_lowest_level_of_its_items(monkeypatch):
    def menu(*args):
        pass
    items = [('preview', screen_preview), ('colors', SCREENS.screen_colors)]
    monkeypatch.setitem(SCREENS.MENU_ITEMS, menu, lambda: items)
    monkeypatch.setattr(CONF, 'SHOW_LEVEL', 'ready')
    assert SCREENS.screen_level(menu) == 'preview' and not SCREENS.screen_visible(menu)  # nothing ready


def test_a_screen_not_listed_is_preview():
    def screen_new(*args):
        pass
    assert SCREENS.SCREEN_LEVELS.get(screen_new) is None and SCREENS.screen_level(screen_new) == 'preview'
