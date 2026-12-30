"""The example spend page of the puzzle detail: the conditions as rows, in groups"""
import src.SCREENStiller as SCREENS
import src.TYPEStiller as TYPES

PH, OTHER = b'\x01' * 32, b'\x02' * 32


def rows(conditions, ticker=None, amount=1):
    coin = {'puzzle_hash': '0x' + PH.hex(), 'parent_coin_info': '0x' + OTHER.hex(), 'amount': amount}
    spend = dict(coin=coin, conditions=conditions, ticker=ticker, solution='()', solution_hex='80', cost=5)
    return SCREENS.example_spend_rows(spend, 'ab' * 32, 7)


def sections(table):
    return [r[0].title for r in table if isinstance(r[0], TYPES.TableSection) and r[0].title]


def test_only_the_groups_with_something():
    assert sections(rows([])) == ['coins', 'raw data']
    table = rows([('CREATE_COIN_ANNOUNCEMENT', [b'\x05']), ('AGG_SIG_ME', [b'\x0a' * 48, OTHER]), ('ASSERT_MY_COIN_ID', [PH])])
    assert sections(table) == ['coins', 'signatures', 'requires', 'announces', 'raw data']


def test_coins():
    amount = (875_000_000_000).to_bytes(6, 'big')
    table = rows([('RESERVE_FEE', [b'\x32']), ('CREATE_COIN', [OTHER, amount]), ('CREATE_COIN', [PH, b'\x01', '(2)'])])
    coins = [r[:2] for r in table[1:5]]
    assert coins == [['spent coin', '1 ω'], ['creates', '0.875 XCH'], ['creates', '1 ω'], ['fee', '50 ω']]
    assert 'it continues' in table[3][2] and 'memos (2)' in table[3][2] and 'it continues' not in table[2][2]


def test_a_cat_is_not_xch():
    table = rows([('CREATE_COIN', [OTHER, b'\x07\xd0']), ('RESERVE_FEE', [b'\x32'])], ticker='SBX', amount=2000)
    assert [r[1] for r in table[1:4]] == ['2.000 SBX', '2.000 SBX', '50 ω']


def test_the_hint_of_a_cat_goes_first():
    from src.PUZZLEtiller import puzzle_hash_to_address
    coin, hint = puzzle_hash_to_address(OTHER), puzzle_hash_to_address(PH)
    spend = [('CREATE_COIN', [OTHER, b'\x01', f'(0x{PH.hex()} 0x05)'])]
    assert rows(spend, ticker='SBX')[2][2] == f'hint {hint} | coin at {coin} | memos 0x05'
    assert rows(spend)[2][2] == f'{coin} | hint {hint} | memos 0x05'


def test_every_condition_gives_a_row():
    from chia.types.condition_opcodes import ConditionOpcode
    for args in ([], [b''], [b'\x05'], [OTHER], ['(1 2)'], [b'\x05', b'hello', OTHER]):
        table = rows([(c.name, args) for c in ConditionOpcode] + [('opcode 200', args)])
        shown = [r for r in table if not isinstance(r[0], TYPES.TableSection)]
        assert len(shown) == 1 + len(ConditionOpcode) + 1 + 7
        assert all(isinstance(cell, str) for r in shown for cell in r)
