"""Every color of rototiller (docs/ui-rules.md rule 15), by what it is for:
- the interface palette (RGB): the colors of the screens, each with its role;
- graphs: the candles, the price graphs, the drawing defaults of UIgraph;
- block band: the palettes of the blocks by fullness;
- heat maps: the ramps and the special cells;
- the old UIgraph demo (UIgraph.menu, run on its own).
No other module writes a color value: it asks for one of these by name.
This module imports nothing of src, so every module can import it."""
import curses


# --- the interface palette ----------------------------------------------------------------------
# the palette (docs/ui-rules.md rule 15): every color of the screens is here, by name, with
# its role. A screen asks for a color by name (screen_state.colors), never by value
RGB = {
    'chia_green': (47, 165, 67),  # text, selected row, screen title, confirm button that loses nothing
    'dark_green': (17, 48, 53),  # text field, panel
    'dark_green_button': (21, 58, 63),  # (not in use)
    'light_green': (80, 160, 80),  # (not in use)
    'mini_block': (100, 200, 100),  # block band: block without transactions (data)
    'yellow_bee': (255, 190, 0),  # warning; cancel of a banner that loses nothing
    'red': (200, 30, 30),  # error, confirm button that deletes, turn everything off; the screens without a view (no node, too small terminal)
    'orange_ee': (254, 133, 13),  # second warning, beside yellow: syncing, off the candle's scale, quit
    'background': (0, 10, 45),  # screen background
    'background_header': (20, 30, 65),  # header and footer; heat map cell with no count (data)
    'azure_up': (80, 150, 210),  # graph bars: up (data); a tag: what it is (the type)
    'light_azure': (150, 215, 250),  # VDF chains: icc (data); the creation line of a bundle's coins; a tag: who holds it
    'white_down': (250, 245, 245),  # graph bars: down (data)
    'tab_dark': (0, 10, 45),  # table rows, dark
    'tab_soft': (28, 36, 68),  # table rows, light; tab titles; cancel button
    'tab_softer': (38, 46, 78),  # banners; a tag: a value (an address, a coin id)
    'tab_even_softer': (58, 66, 98),  # text field in a banner; the notes in the keys banner
    'tab_selected': (244, 43, 3),  # table: rows marked in a multiple selection
    'bar_dark': (20, 25, 50),  # (not in use)
    'bar_soft': (35, 40, 80),  # (not in use)
    'orange_btc': (247, 148, 19),  # BTC; VDF chains: long sub slot (data); the announcement line of a bundle's coins
    'white': (244, 245, 250),  # title text, banner text, button text; text a filter found (dark on it)
    'gray': (204, 205, 200),  # selection frame (reads as white), not available text
    'dark_gray': (104, 105, 100),  # VDF chains: dim (data)
    'blue_dollar': (46, 121, 204),  # (not in use)
    'green_dollar': (107, 128, 104),  # (not in use)
    'mid_gray': (140, 141, 137),  # menu title, volume bars, hint of a text field (between gray and dark_gray)
}


# --- graphs -------------------------------------------------------------------------------------
CANDLE_UP = RGB['azure_up']  # a candle that closes up
CANDLE_DOWN = (255, 255, 255)  # a candle that closes down
CANDLE_VOLUME = RGB['mid_gray']  # the volume bars
GRAPH_POINT = (255, 255, 255)  # UIgraph: a sub pixel without a color of its own
GRAPH_LINE_TEST = ((255, 0, 255), (1, 1, 1))  # UIgraph.drawPriceGraph: its test line

# --- block band ---------------------------------------------------------------------------------
# the color of a block by its fullness, from the empty block (also the blocks without
# transactions) to the full one; the block colors screen chooses one (ELEMENTS.block_band_palette)
BLOCK_FULLNESS_PALETTES = [
    ('now', [RGB['mini_block'], RGB['chia_green']]),  # the two colors before
    ('light mint', [(175, 235, 180), RGB['chia_green']]),
    ('pale to deep', [(200, 240, 205), (24, 128, 54)]),
    ('sea to chia', [(150, 220, 215), RGB['chia_green']]),
    ('lime to forest', [(215, 240, 140), (90, 200, 80), (30, 120, 60)]),
    ('mint to gold', [(175, 235, 180), RGB['chia_green'], RGB['yellow_bee']]),  # full blocks stand out
]
# a projected mempool block by its fullness: light azure (empty) to dark azure (full)
MEMPOOL_FULLNESS = [RGB['light_azure'], (35, 105, 185)]
# the delays on the node map, a short one to a long one: the median ones, the best ones
NODE_DELAY = [RGB['azure_up'], RGB['white']]
NODE_BEST_DELAY = [RGB['chia_green'], RGB['white']]

# --- tags beside a title (EXPLORING: UI tests, the tag colors screen) ------------------------------
# candidate ways to color the boxes beside a title (the address viewer: the address, the type,
# who holds it, the hinted flag), by the kind of the tag: (text, background), names of RGB or of
# TAG_TRY. 'type XCH', 'type CAT', 'type singleton': the type by its family, when the scheme has them.
# All variants of 'by role': the title green, the address neutral, the type and who holds it
# each its own color, not known gray, the flag dark on yellow
TAG_TRY = {  # colors to try, not in the palette: only for the tag colors screen
    'deep_azure': (35, 105, 185),  # the full end of MEMPOOL_FULLNESS
    'teal': (60, 175, 165),
    'violet': (130, 105, 205),
    'lavender': (185, 170, 235),
    'rose': (225, 115, 150),
    'slate': (70, 80, 115),
    'amber': (230, 165, 50),
    'pale_yellow': (250, 225, 130),
    'olive': (140, 125, 35),
    'lime': (185, 215, 85),
}
TAG_KINDS = ['title', 'address', 'type', 'held by', 'not known', 'flag']
_BY_ROLE = {
    'title': ('white', 'chia_green'), 'address': ('white', 'tab_softer'), 'type': ('white', 'azure_up'),
    'held by': ('background', 'light_azure'), 'not known': ('gray', 'tab_soft'), 'flag': ('background', 'yellow_bee')}
TAG_SCHEMES_ROLE = [  # the type, who holds it and the address in other colors
    ('by role', _BY_ROLE),
    ('deep type', {**_BY_ROLE, 'type': ('white', 'deep_azure')}),  # the type darker, held by stands out more
    ('held teal', {**_BY_ROLE, 'held by': ('background', 'teal')}),  # who holds it: another hue than the type
    ('held violet', {**_BY_ROLE, 'held by': ('white', 'violet')}),
    ('held rose', {**_BY_ROLE, 'held by': ('background', 'rose')}),
    ('quiet address', {**_BY_ROLE, 'address': ('gray', 'background')}),  # the address as text, no box color
    ('slate address', {**_BY_ROLE, 'address': ('white', 'slate'), 'type': ('white', 'deep_azure'),
                       'held by': ('background', 'lavender')}),
    ('type by family', {**_BY_ROLE, 'type XCH': ('white', 'azure_up'), 'type CAT': ('background', 'teal'),
                        'type singleton': ('white', 'violet')}),  # held by stays light azure
]
TAG_SCHEMES_FLAG = [  # the flag (hinted) in other colors
    ('by role', _BY_ROLE),
    ('yellow text', {**_BY_ROLE, 'flag': ('yellow_bee', 'tab_softer')}),  # a box like the address, yellow text
    ('yellow, no box', {**_BY_ROLE, 'flag': ('yellow_bee', 'background')}),  # only the word, in yellow
    ('amber', {**_BY_ROLE, 'flag': ('background', 'amber')}),  # a warmer, less bright yellow
    ('pale yellow', {**_BY_ROLE, 'flag': ('background', 'pale_yellow')}),
    ('olive', {**_BY_ROLE, 'flag': ('white', 'olive')}),  # a dark yellow, white text reads on it
    ('orange', {**_BY_ROLE, 'flag': ('background', 'orange_ee')}),  # the second warning
    ('lime', {**_BY_ROLE, 'flag': ('background', 'lime')}),  # not a warning: a note, near the green
    ('violet', {**_BY_ROLE, 'flag': ('white', 'violet')}),  # not a warning: its own color
]
TAG_SCHEME_GROUPS = [('flag', TAG_SCHEMES_FLAG), ('type, held by, address', TAG_SCHEMES_ROLE)]

# --- the screens without a view (EXPLORING: UI tests, the no node colors screen) ------------------
# candidate colors for the screen without a node ('no active full node founded') and the one of a
# too small terminal ('What am I, some dinky puppy terminal?'), both white on red now (the
# pairs 'footer' and 'nonode', chosen 2026-12-17): (name, background, text), names of RGB or of NO_NODE_TRY
NO_NODE_TRY = {  # colors to try, not in the palette: only for the no node colors screen
    'orange_red': (244, 43, 3),  # the no node screen before red
    'bright_red': (255, 0, 0),  # red before 2026-12-17
    'deep_orange': (235, 110, 0),
    'burnt_orange': (210, 90, 20),
    'rust': (175, 70, 25),
    'brown_orange': (130, 60, 20),
}
NO_NODE_SCHEMES = [
    ('now', 'red', 'white'),
    ('before', 'orange_red', 'white'),
    ('orange', 'orange_ee', 'white'),  # the second warning; white reads less on it
    ('orange btc', 'orange_btc', 'white'),
    ('deep orange', 'deep_orange', 'white'),
    ('burnt orange', 'burnt_orange', 'white'),
    ('rust', 'rust', 'white'),
    ('brown orange', 'brown_orange', 'white'),
    ('dark', 'background', 'white'),  # no color: the background of the screens
]

# --- the buttons of a banner (EXPLORING: UI tests, the colors screen, elements, b) ----------------
# candidate palettes for the buttons (docs/ui-rules.md rule 5): a button: (button, label), names of
# RGB or of BUTTON_TRY or NO_NODE_TRY. The red of delete is the one of the no node screen (red)
BUTTON_TRY = {  # colors to try, not in the palette: only for the colors screen
    'crimson': (215, 25, 60),
    'brick': (175, 50, 40),
    'coral': (235, 90, 70),
    'amber': (230, 165, 50),  # as in TAG_TRY
}
_BUTTONS_NOW = {'delete': ('red', 'white'), 'ok': ('chia_green', 'white'),
                'quit': ('orange_ee', 'background'), 'cancel': ('yellow_bee', 'background')}
BUTTON_SCHEMES = [
    ('now', _BUTTONS_NOW),
    ('bright red', {**_BUTTONS_NOW, 'delete': ('bright_red', 'white')}),  # red before 2026-12-17
    ('orange red', {**_BUTTONS_NOW, 'delete': ('orange_red', 'white')}),  # the no node screen before
    ('crimson', {**_BUTTONS_NOW, 'delete': ('crimson', 'white')}),
    ('brick', {**_BUTTONS_NOW, 'delete': ('brick', 'white')}),
    ('coral', {**_BUTTONS_NOW, 'delete': ('coral', 'white')}),
    ('rust', {**_BUTTONS_NOW, 'delete': ('rust', 'white')}),  # an orange red, near quit
    ('softer quit', {**_BUTTONS_NOW,
                     'quit': ('burnt_orange', 'white'), 'cancel': ('amber', 'background')}),
    ('brick, softer quit', {**_BUTTONS_NOW, 'delete': ('brick', 'white'),
                            'quit': ('burnt_orange', 'white'), 'cancel': ('amber', 'background')}),
]

# --- heat maps ----------------------------------------------------------------------------------
HEAT_ZERO = RGB['background_header']  # a cell with no count
HEAT_OVER = (245, 245, 238)  # over the scale
HEAT_NO_DATA = RGB['tab_soft']  # before the source starts
HEAT_FUTURE = RGB['background']  # after now
HEAT_CURSOR = (250, 250, 250)  # the selected cell
HEAT_TINT = (255, 255, 255)  # the light end of a ramp made from one color (HEAT.ramp_from_seed)
HEAT_FORK_SEED = (230, 120, 50)  # reorgs: forks per cell
HEAT_DEPTH_STOPS = [(70, 130, 200), (240, 170, 40), (235, 75, 45)]  # reorgs: deepest fork
HEAT_HARVEST_STOPS = [(224, 50, 44), (240, 140, 26), (242, 211, 60)]  # chiaharvestgraph: none, few, as expected
HEAT_COUNT_SEED = RGB['azure_up']  # log lines per cell

# --- the old UIgraph demo (UIgraph.menu, run on its own) ----------------------------------------
UIGRAPH_DEMO = {
    'white_c': (50, 120, 175), 'white_w': (255, 255, 255), 'blue_c': RGB['azure_up'], 'black_c': (0, 0, 0),
    'darkBlue_c': (60, 70, 120), 'red': (255, 0, 0), 'green': (0, 255, 0), 'yellow': (255, 255, 5),
}


# --- the curses colors and pairs of the palette --------------------------------------------------
def init_colors(screen_state):  # UItiller.ScreenState
    import src.UIgraph as UIgraph  # here, not at the top: UIgraph imports this module
    screen_state.cursesColors = UIgraph.CustomColors(10)
    for name, rgb in RGB.items():
        screen_state.colors[name] = UIgraph.addCustomColor(rgb, screen_state.cursesColors)

    screen_state.colorPairs["intro"] = UIgraph.addCustomColorTuple(
        (curses.COLOR_WHITE, screen_state.colors["chia_green"]),
        screen_state.cursesColors)
    screen_state.colorPairs["chia_wallet"] = UIgraph.addCustomColorTuple(
        (curses.COLOR_WHITE, screen_state.colors["chia_green"]),
        screen_state.cursesColors)
    screen_state.colorPairs["chia_wallet_bg"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["chia_green"], screen_state.colors["background"]),
        screen_state.cursesColors)
    screen_state.colorPairs["header"] = UIgraph.addCustomColorTuple(
        (curses.COLOR_BLACK, screen_state.colors["yellow_bee"]),
        screen_state.cursesColors)
    screen_state.colorPairs["header_W"] = UIgraph.addCustomColorTuple(
        (screen_state.colors['gray'], screen_state.colors["background_header"]),
        screen_state.cursesColors)
    screen_state.colorPairs["body"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["chia_green"], screen_state.colors["background"]),
        screen_state.cursesColors)

    screen_state.colorPairs["text_field"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["chia_green"], screen_state.colors["dark_green"]),
        screen_state.cursesColors)
    screen_state.colorPairs["text_field_banner"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["white"], screen_state.colors["tab_even_softer"]),
        screen_state.cursesColors)

    screen_state.colorPairs["body_sel"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["background"], screen_state.colors["chia_green"]),
        screen_state.cursesColors)
    screen_state.colorPairs["footer"] = UIgraph.addCustomColorTuple(
        (curses.COLOR_BLACK, screen_state.colors["red"]),
        screen_state.cursesColors)
    screen_state.colorPairs["nonode"] = UIgraph.addCustomColorTuple(
        (curses.COLOR_WHITE, screen_state.colors["red"]),
        screen_state.cursesColors)
    screen_state.colorPairs["test"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["yellow_bee"], screen_state.colors["red"]),
        screen_state.cursesColors)
    screen_state.colorPairs["test_red"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["red"], screen_state.colors["red"]),
        screen_state.cursesColors)
    screen_state.colorPairs["up"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["azure_up"], screen_state.colors["background"]),
        screen_state.cursesColors)
    screen_state.colorPairs["down"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["white_down"], screen_state.colors["background"]),
        screen_state.cursesColors)
    screen_state.colorPairs["tab_dark"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["chia_green"], screen_state.colors["tab_dark"]),
        screen_state.cursesColors)
    screen_state.colorPairs["tab_soft"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["chia_green"], screen_state.colors["tab_soft"]),
        screen_state.cursesColors)
    screen_state.colorPairs["tab_soft_bg"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["tab_soft"], screen_state.colors["tab_dark"]),
        screen_state.cursesColors)
    screen_state.colorPairs["tab_dark_bg"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["tab_dark"], screen_state.colors["tab_soft"]),
        screen_state.cursesColors)
    screen_state.colorPairs["tab_select"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["background"], screen_state.colors["chia_green"]),
        screen_state.cursesColors)
    screen_state.colorPairs["tab_selected"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["chia_green"], screen_state.colors["tab_selected"]),
        screen_state.cursesColors)
    screen_state.colorPairs["error"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["red"], screen_state.colors["background"]),
        screen_state.cursesColors)
    screen_state.colorPairs["error_white"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["white"], screen_state.colors["red"]),
        screen_state.cursesColors)
    # a label over a table that warns (SCREENS.table_labels: the mempool while the node syncs): red on white
    screen_state.colorPairs["error_label"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["red"], screen_state.colors["white"]),
        screen_state.cursesColors)
    # the text a filter found, in a table (TableLook.highlight, ui rule 19): dark on white, as / in vim
    screen_state.colorPairs["filter_match"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["background"], screen_state.colors["white"]),
        screen_state.cursesColors)
    # the next transaction block (SCREENStiller: next_block_pair_name): the palette's colors as
    # backgrounds, white text (dark on white, where white text would not show)
    screen_state.colorPairs["next_block_green"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["white"], screen_state.colors["chia_green"]),
        screen_state.cursesColors)
    screen_state.colorPairs["next_block_white"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["background"], screen_state.colors["white"]),
        screen_state.cursesColors)
    screen_state.colorPairs["next_block_orange"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["white"], screen_state.colors["orange_ee"]),
        screen_state.cursesColors)
    screen_state.colorPairs["bar_dark"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["chia_green"], screen_state.colors["bar_dark"]),
        screen_state.cursesColors)
    screen_state.colorPairs["bar_soft"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["chia_green"], screen_state.colors["bar_soft"]),
        screen_state.cursesColors)
    screen_state.colorPairs["xch"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["white"], screen_state.colors["chia_green"]),
        screen_state.cursesColors)
    screen_state.colorPairs["btc"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["white"], screen_state.colors["orange_btc"]),
        screen_state.cursesColors)
    screen_state.colorPairs["btc_inv"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["orange_btc"], screen_state.colors["white"]),
        screen_state.cursesColors)
    screen_state.colorPairs["btc_text"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["orange_btc"], screen_state.colors["background"]),
        screen_state.cursesColors)
    screen_state.colorPairs["dollar"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["white"], screen_state.colors["green_dollar"]),
        screen_state.cursesColors)

    # win select
    screen_state.colorPairs["win_selected"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["gray"], screen_state.colors["background"]),
        screen_state.cursesColors)

    # use for selected block
    screen_state.colorPairs["win_selected_inactive"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["tab_softer"], screen_state.colors["white_down"]),
        screen_state.cursesColors)

    screen_state.colorPairs["copy_banner"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["white"], screen_state.colors["tab_softer"]),
        screen_state.cursesColors)
    screen_state.colorPairs["block_band"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["chia_green"], screen_state.colors["background"]),
        screen_state.cursesColors)
    screen_state.colorPairs["block_band_mini"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["mini_block"], screen_state.colors["background"]),
        screen_state.cursesColors)
    screen_state.colorPairs["block_band_synced"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["chia_green"], screen_state.colors["background"]),
        screen_state.cursesColors)
    screen_state.colorPairs["block_band_syncing"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["orange_ee"], screen_state.colors["background"]),
        screen_state.cursesColors)
    screen_state.colorPairs["block_band_no_sync"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["red"], screen_state.colors["background"]),
        screen_state.cursesColors)
    screen_state.colorPairs["scope_selected"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["gray"], screen_state.colors["tab_dark"]),
        screen_state.cursesColors)
    # vdf chains
    screen_state.colorPairs["vdf_cc"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["azure_up"], screen_state.colors["background"]),
        screen_state.cursesColors)
    screen_state.colorPairs["vdf_icc"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["light_azure"], screen_state.colors["background"]),
        screen_state.cursesColors)
    screen_state.colorPairs["vdf_rc"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["azure_up"], screen_state.colors["background"]),
        screen_state.cursesColors)
    screen_state.colorPairs["vdf_overflow"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["yellow_bee"], screen_state.colors["background"]),
        screen_state.cursesColors)
    screen_state.colorPairs["vdf_dim"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["dark_gray"], screen_state.colors["background"]),
        screen_state.cursesColors)
    screen_state.colorPairs["vdf_sub_slot_a"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["chia_green"], screen_state.colors["background"]),
        screen_state.cursesColors)
    screen_state.colorPairs["vdf_sub_slot_b"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["mini_block"], screen_state.colors["background"]),
        screen_state.cursesColors)
    screen_state.colorPairs["vdf_block_tx"] = UIgraph.addCustomColorTuple(
        (curses.COLOR_BLACK, screen_state.colors["chia_green"]),
        screen_state.cursesColors)
    screen_state.colorPairs["vdf_block_no_tx"] = UIgraph.addCustomColorTuple(
        (curses.COLOR_BLACK, screen_state.colors["mini_block"]),
        screen_state.cursesColors)
    screen_state.colorPairs["vdf_block_tx_half"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["chia_green"], screen_state.colors["background"]),
        screen_state.cursesColors)
    screen_state.colorPairs["vdf_block_no_tx_half"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["mini_block"], screen_state.colors["background"]),
        screen_state.cursesColors)
    screen_state.colorPairs["vdf_selected"] = UIgraph.addCustomColorTuple(
        (curses.COLOR_BLACK, screen_state.colors["white"]),
        screen_state.cursesColors)
    screen_state.colorPairs["vdf_selected_half"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["white"], screen_state.colors["background"]),
        screen_state.cursesColors)
    # title white on soft background
    screen_state.colorPairs["title"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["white"], screen_state.colors["tab_soft"]),
        screen_state.cursesColors)
    # the boxes beside a title (ELEMENTS.create_tag, ui rule 15), by what they say: the address
    # or coin id neutral, what it is azure, who holds it light azure, not known gray; the flag
    # (hinted) is the header pair, dark on yellow
    screen_state.colorPairs["tag_value"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["white"], screen_state.colors["tab_softer"]),
        screen_state.cursesColors)
    screen_state.colorPairs["tag_type"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["white"], screen_state.colors["azure_up"]),
        screen_state.cursesColors)
    screen_state.colorPairs["tag_held"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["background"], screen_state.colors["light_azure"]),
        screen_state.cursesColors)
    screen_state.colorPairs["tag_not_known"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["gray"], screen_state.colors["tab_soft"]),
        screen_state.cursesColors)
    # the title of a sub menu (where we are)
    screen_state.colorPairs["menu_title"] = UIgraph.addCustomColorTuple(
        (screen_state.colors["mid_gray"], screen_state.colors["background"]),
        screen_state.cursesColors)
