"""The solution of a spend: its items (option 1) and its arguments named by the layers (option 2)"""
from chia.types.blockchain_format.program import Program

from src import CONFtiller as CONF
from src.PUZZLEtiller import (ModParams, mod_params, name_solution, solution_by_layer, solution_items)

CAT_SOURCE = """
(mod (
    MOD_HASH  ;; curried into puzzle
    TAIL_PROGRAM_HASH  ;; "a string ; with a semicolon"
    INNER_PUZZLE
    inner_puzzle_solution  ;; if invalid, INNER_PUZZLE will fail
    lineage_proof
    prev_coin_id
  )
  (include cat_truths.clib)
  (defun helper (a b) (+ a b))
  ()
)
"""


def p(value):
    return Program.to(value)


def test_mod_params_reads_the_first_mod():
    params = mod_params(CAT_SOURCE)
    assert params.items == ['MOD_HASH', 'TAIL_PROGRAM_HASH', 'INNER_PUZZLE', 'inner_puzzle_solution',
                            'lineage_proof', 'prev_coin_id']
    assert params.rest is None
    assert mod_params("(mod notarized_payments (x))") == 'notarized_payments'
    rest = mod_params("(mod (A b . others) ())")
    assert rest.items == ['A', 'b'] and rest.rest == 'others'
    nested = mod_params("(mod (A (x y) z) ())")
    assert nested.items[1] == ModParams(['x', 'y']) and nested.items[1].text() == '(x y)'
    assert mod_params("(defun f (a) a)") is None and mod_params(None) is None


def test_solution_items():
    assert [label for label, _ in solution_items(p([1, 2, 3]))] == ['arg 0', 'arg 1', 'arg 2']
    dotted = solution_items(p((1, (2, 3))))  # (1 2 . 3)
    assert [label for label, _ in dotted] == ['arg 0', 'arg 1', 'rest'] and dotted[2][1] == p(3)
    assert solution_items(p(7)) == [('solution', p(7))]


def test_name_solution_after_the_curried():
    params = mod_params(CAT_SOURCE)
    named = name_solution(params, 3, p([10, 20, 30]))
    assert [n for n, _ in named] == ['inner_puzzle_solution', 'lineage_proof', 'prev_coin_id']
    # shorter: the other parameters are nil; longer: extra items numbered
    assert [n for n, _ in name_solution(params, 3, p([10]))] == ['inner_puzzle_solution']
    assert [n for n, _ in name_solution(params, 3, p([1, 2, 3, 4, 5]))][-2:] == ['extra 0', 'extra 1']
    # a rest parameter takes what is left
    rest = name_solution(mod_params("(mod (A b . others) ())"), 1, p([1, 2, 3]))
    assert rest[0] == ('b', p(1)) and rest[1] == ('others', p([2, 3]))
    # one name for the whole environment: only without curried arguments
    assert name_solution('notarized_payments', 0, p([1])) == [('notarized_payments', p([1]))]
    assert name_solution('env', 2, p([1])) is None
    assert name_solution(mod_params("(mod (A) ())"), 2, p([1])) is None


def node(level, mod_hash, name, args, path=''):
    return {'level': level, 'hash': mod_hash, 'puzz_name': name, 'args': args, 'path': path}


def test_solution_by_layer(monkeypatch):
    monkeypatch.setattr(CONF, 'KNOWN_PUZZLES', {
        'outer': {'clvm': "(mod (MOD INNER_PUZZLE inner_solution my_amount) ())"},
        'owner': {'clvm': "(mod (TRANSFER_PROGRAM INNER_PUZZLE inner_solution) ())"},
        'leaf': {'clvm': "(mod (KEY delegated_puzzle solution) ())"},
    })
    # two layers: the outer's inner_solution goes to the inner one
    nodes = [node(1, 'outer', 'outer', ['m', 'leaf']), node(2, 'leaf', 'leaf', ['key'], '(R_1), (L_0),')]
    layers, note = solution_by_layer(nodes, p([[5, 6], 100]))
    assert note is None
    assert layers[0] == (0, [('inner_solution', p([5, 6])), ('my_amount', p(100))], True)
    assert layers[1] == (1, [('delegated_puzzle', p(5)), ('solution', p(6))], True)
    # two puzzles curried in: the one in INNER_PUZZLE (the path says its curried argument)
    nodes = [node(1, 'owner', 'owner', ['transfer', 'leaf']),
             node(2, 'transfer', 'transfer', ['x'], '(R_0), (L_0),'),
             node(2, 'leaf', 'leaf', ['key'], '(R_1), (L_0),')]
    layers, note = solution_by_layer(nodes, p([[7, 8]]))
    assert note is None and [i for i, _, _ in layers] == [0, 2]
    # a layer without a source: numbered, the split stops there
    nodes = [node(1, 'outer', 'outer', ['m', 'x']), node(2, 'unknown', 'unknown', ['a'], '(R_1), (L_0),'),
             node(3, 'leaf', 'leaf', ['key'], '(R_1), (R_0), (L_0),')]
    layers, note = solution_by_layer(nodes, p([[1, 2], 3]))
    assert layers[1] == (1, [('arg 0', p(1)), ('arg 1', p(2))], False)
    assert 'no Chialisp source' in note and 'the 1 layer inside' in note
