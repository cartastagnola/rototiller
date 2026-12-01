"""Memos: which CREATE_COIN of the parent's spend is a coin's, and how they are saved"""
from chia.types.blockchain_format.program import Program

from src.WDBtiller import full_memo_items, memos_from_spend, memos_to_json

PH = b'\x01' * 32
HINT = b'\x02' * 32


def spend(*conditions):
    """A puzzle that returns the conditions whatever the solution: (q . conditions)"""
    return Program.to((1, list(conditions))), Program.to(0)


def child(n, puzzle_hash=PH, amount=5):
    # rows: coin_name, confirmed_index, coin_parent, puzzle_hash, amount (bytes, as in the node)
    return (bytes([n]) * 32, 10, b'\x09' * 32, puzzle_hash, amount.to_bytes(8, 'big'))


def test_the_coin_is_the_create_coin_with_its_puzzle_hash_and_amount():
    puzzle, solution = spend([51, PH, 7, [HINT, b'hello']], [51, PH, 5, [HINT]], [51, b'\x03' * 32, 5, [b'x']])
    found = dict((name, memo) for memo, name in memos_from_spend(puzzle, solution, [child(1)]))
    assert full_memo_items(found[bytes([1]) * 32]) == ([HINT], True)


def test_no_memos_nil_and_not_found():
    puzzle, solution = spend([51, PH, 5], [51, PH, 6, 0])
    found = dict((name, memo) for memo, name in memos_from_spend(puzzle, solution, [child(1), child(2, amount=6), child(3, amount=9)]))
    assert found[bytes([1]) * 32] == b'[]' and found[bytes([2]) * 32] == b'[]'  # no 4th argument, nil
    assert bytes([3]) * 32 not in found  # its CREATE_COIN is not in this spend
    assert memos_to_json(b'') == b'[]'
