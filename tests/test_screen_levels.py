import src.CONFtiller as CONF
import src.SCREENStiller as SCREENS


def _shown(items):
    return [item[0] for item in items if SCREENS.screen_visible(item[1])]


def test_without_a_flag_only_the_ready_screens_and_their_menus(monkeypatch):
    monkeypatch.setattr(CONF, 'SHOW_LEVEL', 'ready')
    assert _shown(SCREENS.main_menu_items()) == ['full node', 'puzzles', 'CATs']  # the others: no ready screen yet
    assert _shown(SCREENS.full_node_menu_items()) == ['blocks', 'mempool', 'spend bundles', 'watchlist',
                                                      'blocks and vdf chains', 'heat maps', 'live log']
    assert _shown(SCREENS.watchlist_menu_items()) == ['addresses', 'coins']
    assert _shown(SCREENS.spend_bundles_menu_items()) == ['patterns', 'all spend bundles', 'watch later']
    assert _shown(SCREENS.heatmaps_menu_items()) == ['reorgs', 'errors and warnings']
    puzzles = [(name, screen, None, None) for name, screen in SCREENS.puzzles_menu_items()]
    assert _shown(puzzles) == ['all puzzles', 'unknown puzzle mods', 'name the unknown', 'classification', 'tails']
    cats = [(name, screen, None, None) for name, screen in SCREENS.cats_menu_items()]
    assert _shown(cats) == ['all CATs']  # the CAT watchlist: preview until it is reviewed
    assert SCREENS.screen_visible(SCREENS.screen_puzzle_detail) and SCREENS.screen_visible(SCREENS.screen_cat_price)
    assert not SCREENS.screen_visible(SCREENS.screen_storage)  # a menu with nothing ready
    assert SCREENS.screen_visible(SCREENS.screen_transaction)  # the spend bundle, from the mempool
    assert not SCREENS.screen_visible(SCREENS.screen_coin_record)  # a link to it: not in this version
    assert not SCREENS.screen_visible(SCREENS.screen_colors)  # dev
    assert SCREENS.screen_visible(SCREENS.screen_intro) and SCREENS.screen_visible(SCREENS.screen_main_menu)


def test_dev_adds_the_preview_screens_not_the_dev_ones(monkeypatch):
    monkeypatch.setattr(CONF, 'SHOW_LEVEL', 'preview')
    assert SCREENS.screen_visible(SCREENS.screen_coin_record)  # preview
    assert SCREENS.screen_visible(SCREENS.screen_storage)  # a menu of preview screens
    assert not SCREENS.screen_visible(SCREENS.screen_colors)  # dev
    assert not SCREENS.screen_visible(SCREENS.screen_dex)


def test_deep_dev_every_screen(monkeypatch):
    monkeypatch.setattr(CONF, 'SHOW_LEVEL', 'dev')
    assert _shown(SCREENS.main_menu_items()) == [item[0] for item in SCREENS.main_menu_items()]
    assert SCREENS.screen_visible(SCREENS.screen_coin_record) and SCREENS.screen_visible(SCREENS.screen_colors)
    assert SCREENS.screen_level(SCREENS.screen_storage) == 'preview'  # the ! in its menu
    assert SCREENS.screen_level(SCREENS.screen_colors) == 'dev'  # the ##
    assert SCREENS.screen_released(SCREENS.screen_full_node)


def test_a_screen_not_listed_is_preview():
    def screen_new(*args):
        pass
    assert SCREENS.SCREEN_LEVELS.get(screen_new) is None and SCREENS.screen_level(screen_new) == 'preview'
