"""ctrl-r with a dev flag: UI.reload_path saves the way to the screen (from the first scope without
a parent, the main menu), UI.reload_step walks it again"""
from types import SimpleNamespace

import src.UItiller as UI
from src.TYPEStiller import Scope


def tree():
    """intro > main_menu > full node > blocks (a table in it), and a banner outside the sub scopes"""
    state = SimpleNamespace(scopes={}, activeScope=None)
    names = ['intro', 'main_menu', 'full node', 'blocks']
    scopes = [Scope(name, None, state) for name in names]
    for parent, child in zip(scopes, scopes[1:]):
        child.parent_scope = parent
        parent.sub_scopes[child.name] = child
    blocks = scopes[-1]
    table = Scope('7_blocks_table', None, state)
    table.parent_scope = blocks
    blocks.sub_scopes['blocks_table'] = table  # its key is not its name
    banner = Scope('save_coin_banner', None, state)
    banner.parent_scope = table
    return state, scopes, table, banner


def test_the_path_keeps_the_keys_cursors_and_tab_and_stops_at_a_banner():
    state, scopes, table, banner = tree()
    scopes[2].cursor = 3
    scopes[3].cursor_x, scopes[3].data['tab'] = 2, 5
    table.cursor = 40
    path = UI.reload_path(banner)
    assert [s['key'] for s in path] == ['main_menu', 'full node', 'blocks', 'blocks_table']
    assert path[1]['cursor'] == 3 and path[2]['cursor_x'] == 2 and path[2]['tab'] == 5
    assert path[3]['cursor'] == 40 and 'tab' not in path[3]


def test_a_step_waits_for_its_scope_then_activates_it_with_its_cursors():
    state, scopes, table, _ = tree()
    path = UI.reload_path(table)
    del scopes[2].sub_scopes['blocks']  # not made yet by the full node menu
    for scope in scopes[1:] + [table]:
        scope.cursor = scope.cursor_x = 0
    state.activeScope = scopes[0]
    assert UI.reload_step(state, path) and UI.reload_step(state, path)
    assert state.activeScope is scopes[2]
    assert not UI.reload_step(state, path) and state.activeScope is scopes[2]  # it waits
    scopes[2].sub_scopes['blocks'] = scopes[3]
    assert UI.reload_step(state, path) and UI.reload_step(state, path)
    assert state.activeScope is table and path == []


def test_a_scope_the_screen_went_into_by_itself_takes_its_cursors():
    state, scopes, table, _ = tree()
    table.cursor = 7
    path = UI.reload_path(table)[-1:]  # only the table step left
    table.cursor = 0
    state.activeScope = table  # the blocks screen made its table active when it opened
    assert UI.reload_step(state, path) and state.activeScope is table and table.cursor == 7
