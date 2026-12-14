"""Typing the number of a menu item moves the cursor to it (SCREENS.menu_number_jump)."""
from types import SimpleNamespace

import src.SCREENStiller as SCREENS

WAIT = SCREENS.MENU_NUMBER_WAIT


def menu(n_items):
    return SimpleNamespace(sub_scopes={f"item {i}": None for i in range(n_items)}, data={}, cursor=0)


def press(scope, keys, now):
    SCREENS.menu_number_jump(scope, SimpleNamespace(keys=list(keys)), now)


def test_short_menu_moves_at_once():
    scope = menu(9)
    press(scope, '3', 0)
    assert scope.cursor == 3
    press(scope, '9', 0.01)  # no item 9: the cursor stays
    assert scope.cursor == 3
    press(scope, 'x0', 0.02)
    assert scope.cursor == 0


def test_long_menu_waits_for_a_second_digit():
    scope = menu(25)
    press(scope, '1', 0)
    assert scope.cursor == 0  # it waits: 1 can start 10 to 19
    press(scope, '2', 0.1)
    assert scope.cursor == 12

    press(scope, '2', 1)
    press(scope, '', 1 + WAIT / 2)
    assert scope.cursor == 12
    press(scope, '', 1 + WAIT + 0.001)  # no second digit in time: item 2
    assert scope.cursor == 2

    press(scope, '3', 2)  # no item 30 or more: at once
    assert scope.cursor == 3
    press(scope, '0', 3)  # 0 starts no number
    assert scope.cursor == 0
    press(scope, '24', 4)  # both digits in the same frame
    assert scope.cursor == 24
    press(scope, '2', 5)
    press(scope, '7', 5.1)  # no item 27: 7 is a new number
    assert scope.cursor == 7
