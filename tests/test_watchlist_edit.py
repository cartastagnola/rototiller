"""r and d in the watchlist: ScopeActions.rename_in_watchlist rewrites the name of one entry,
SCREENS.remove_watchlist_entry removes one"""
from types import SimpleNamespace

import src.WDBtiller as WDB
from src.TYPEStiller import ScopeActions


def rename(path, value, name, old_name, *note):
    """Run the rename button: (the lines after, the prompt data); note: the notes field, if any"""
    screen = SimpleNamespace(activeScope=None, footer_message='')
    banner = SimpleNamespace(parent_scope=SimpleNamespace(name='table'))
    button = SimpleNamespace(parent_scope=banner)
    prompt = SimpleNamespace(data={'prompt': name})
    ScopeActions.rename_in_watchlist(path, 'renamed', old_name)(button, screen, value, name, prompt, *note)
    return WDB.load_csv_no_comments(path), prompt.data


def test_rename_one_entry_and_keep_the_notes(tmp_path):
    path = tmp_path / 'watchlist.csv'
    path.write_text("#address, name, 'some notes'\nxch1a,plain xch,'a note, with a comma'\nxch1b,vault,\n")
    lines, data = rename(path, 'xch1a', 'pool reward', 'plain xch')
    assert lines == [['xch1a', 'pool reward', 'a note, with a comma'], ['xch1b', 'vault', '']]
    assert data['prompt'] == ''
    assert WDB.load_csv(path)[0][0] == '#address'  # the comment line stays


def test_a_name_used_by_another_entry_or_empty_is_refused(tmp_path):
    path = tmp_path / 'watchlist.csv'
    path.write_text("xch1a,plain xch,\nxch1b,vault,\n")
    for name, message in (('vault', 'name exist'), ('  ', 'no name')):
        lines, data = rename(path, 'xch1a', name, 'plain xch')
        assert lines[0][1] == 'plain xch'
        assert data['valid_data'] is False and data['short_invalid_data_message'] == message
    assert rename(path, 'xch1a', 'plain xch', 'plain xch')[0][0][1] == 'plain xch'  # its own name again: fine


def test_an_address_twice_renames_only_the_entry_chosen(tmp_path):
    path = tmp_path / 'watchlist.csv'
    path.write_text("xch1a,cat usdc,\nxch1a,cat in a vault,\n")
    lines, _ = rename(path, 'xch1a', 'usdc', 'cat usdc')
    assert [line[1] for line in lines] == ['usdc', 'cat in a vault']


def test_delete_removes_only_the_entry_chosen(tmp_path):
    from src.SCREENStiller import remove_watchlist_entry
    path = tmp_path / 'watchlist.csv'
    path.write_text("#address, name, 'some notes'\nxch1a,cat usdc,'a note, with a comma'\nxch1a,cat in a vault,\n")
    remove_watchlist_entry(path, 'xch1a', 'cat in a vault')
    assert WDB.load_csv_no_comments(path) == [['xch1a', 'cat usdc', 'a note, with a comma']]
    assert WDB.load_csv(path)[0][0] == '#address'


def test_rename_with_the_notes_field_writes_the_note(tmp_path):
    path = tmp_path / 'watchlist.csv'
    path.write_text("xch1a,plain xch,old note\nxch1b,vault,\n")
    lines, _ = rename(path, 'xch1a', 'pool reward', 'plain xch', ' a new note, with a comma ')
    assert lines == [['xch1a', 'pool reward', 'a new note, with a comma'], ['xch1b', 'vault', '']]
    assert rename(path, 'xch1a', 'pool reward', 'pool reward', '')[0][0] == ['xch1a', 'pool reward', '']


def test_save_writes_the_name_and_the_note(tmp_path):
    path = tmp_path / 'coins.csv'
    path.write_text("#coin id,name,some notes\n")
    screen = SimpleNamespace(activeScope=None, footer_message='')
    banner = SimpleNamespace(parent_scope=SimpleNamespace(name='coin', parent_scope=SimpleNamespace(name='screen')))
    prompt = SimpleNamespace(data={'prompt': 'reward'})
    ScopeActions.save_to_watchlist(path, 'saved')(SimpleNamespace(parent_scope=banner), screen,
                                                   'abcd', 'reward', prompt, 'farmed, block 1')
    assert WDB.load_csv_no_comments(path) == [['abcd', 'reward', 'farmed, block 1']]
