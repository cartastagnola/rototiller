"""The example spend in the sheets of a guess pack: the puzzles in its solution, its conditions"""
import sys
from types import SimpleNamespace

from chia.types.blockchain_format.coin import Coin
from chia.types.blockchain_format.program import Program

from src import CONFtiller as CONF, PUZZLEtiller as PUZ

sys.path.insert(0, str(CONF.Path('resources/puzzles')))
import guess

STANDARD = 'e9aaa49f45bad5c889b86ee3341550c155cfdd10c3a6757de618d20612fffd52'


def spend(puzzle, solution):
    return SimpleNamespace(coin=Coin(b'\x04' * 32, puzzle.get_tree_hash(), 5), puzzle_reveal=puzzle, solution=solution)


def test_the_puzzles_of_a_solution_known_and_unknown():
    known = PUZ.catalog_program(STANDARD).curry(Program.to(b'\x01' * 48))
    mod = Program.to([4, [1] + [b'\x07' * 32] * 8, 1])  # a program that is not in the catalog
    names, unknown = guess.solution_puzzles(Program.to([7, [known], [[mod.curry(3)]]]))
    assert CONF.KNOWN_PUZZLES[STANDARD]['name'] in names
    assert unknown == [mod.get_tree_hash().hex()]
    assert guess.solution_puzzles(Program.to([1, [2, 3]])) == ([], [])


def test_the_conditions_are_shown_with_their_values():
    text = '\n'.join(guess.spend_lines(spend(Program.to(1), Program.to([[51, b'\x03' * 32, 5], [73, 5]]))))
    assert 'CREATE_COIN `0x' + '03' * 32 + ' 5`' in text and 'ASSERT_MY_AMOUNT `5`' in text


def test_a_spend_that_does_not_run_or_is_missing():
    assert 'does not run' in guess.spend_lines(spend(Program.to([8]), Program.to(0)))[-1]
    assert guess.spend_lines(None) == ["(the example spend could not be read from the node DB)"]
