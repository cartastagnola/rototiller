"""The next blocks estimated from the mempool (SCAN.mempool_blocks): made the way the node makes one
(chia-blockchain 2.7.6): the minimum fee, the order by fee per virtual cost, a transaction that does
not fit skipped (up to max_skipped_items), the spends per block; the rules from the node (block_rules_of)"""
from dataclasses import replace

import src.CONFtiller as CONF
import src.SCANtiller as SCAN

MAX = CONF.BLOCK_MAX_COST
RULES = SCAN.BUILT_IN_BLOCK_RULES


def rules(minimum):
    return replace(RULES, minimum_fee_per_cost=minimum)


def tx(name, cost, fee, spends=1, added_at=0.0):
    return SCAN.MempoolTx(name, cost, fee, spends, spends, ['fp'] * spends, [], {}, added_at)


def names(blocks):
    return [[t.tx_id for t in b.transactions] for b in blocks]


def test_a_transaction_under_the_minimum_fee_is_in_no_block():
    txs = [tx('paid', 10_000_000, 40_000_000), tx('free', 10_000_000, 0), tx('just under', 10_000_000, 39_999_999)]
    assert names(SCAN.mempool_blocks(txs, rules(4))) == [['paid']]
    assert [t.tx_id for t in SCAN.under_minimum_fee(txs, rules(4))] == ['free', 'just under']
    assert names(SCAN.mempool_blocks(txs, rules(0))) == [['paid', 'just under', 'free']]


def test_the_minimum_ends_with_the_policy():
    assert SCAN.block_minimum_fee_per_cost(RULES, now=RULES.minimum_fee_expiration - 1) == 4
    assert SCAN.block_minimum_fee_per_cost(RULES, now=RULES.minimum_fee_expiration) == 0


def test_the_order_is_the_fee_per_virtual_cost_then_the_oldest():
    # same fee per cost, but many spends weigh more: it goes after
    one = tx('one spend', 10_000_000, 100_000_000)
    many = tx('many spends', 10_000_000, 100_000_000, spends=20)
    old, new = tx('old', 10_000_000, 50_000_000, added_at=1), tx('new', 10_000_000, 50_000_000, added_at=2)
    assert names(SCAN.mempool_blocks([new, many, old, one], rules(0))) == [
        ['one spend', 'many spends', 'old', 'new']]


def test_a_transaction_that_does_not_fit_is_skipped_and_a_smaller_one_taken():
    big = [tx(f'big{i}', MAX // 2 - 2_000_000, 10 * MAX) for i in range(3)]  # two fit, the third does not
    small = tx('small', 1_000_000, 1_000_000)  # lower priority, but it fits beside the first two
    blocks = SCAN.mempool_blocks(big + [small], rules(0))
    assert names(blocks) == [['big0', 'big1', 'small'], ['big2']]
    assert blocks[0].total_cost == 2 * (MAX // 2 - 2_000_000) + 1_000_000


def test_a_block_stops_after_the_skipped_transactions():
    first = tx('first', MAX - 1_000, 10 * MAX)
    too_big = [tx(f'skip{i}', 2_000, 2_000 * (100 - i)) for i in range(RULES.max_skipped_items)]
    fits = tx('would fit', 500, 1)  # after the skips: not looked at for this block
    blocks = SCAN.mempool_blocks([first] + too_big + [fits], rules(0))
    assert names(blocks)[0] == ['first']
    assert 'would fit' in names(blocks)[1]


def test_the_spends_of_a_block_are_limited():
    txs = [tx(f'tx{i}', 1_000_000, 10_000_000, spends=2_500, added_at=i) for i in range(3)]
    assert names(SCAN.mempool_blocks(txs, rules(0))) == [['tx0', 'tx1'], ['tx2']]


def test_an_empty_mempool_is_one_empty_block():
    blocks = SCAN.mempool_blocks([], rules(4))
    assert len(blocks) == 1 and blocks[0].transactions == []


def test_the_rules_come_from_the_node_its_config_and_its_rpc():
    node = {'MAX_SKIPPED_ITEMS': 7, 'MAX_SPENDS_PER_BLOCK': 5_000, 'DEFAULT_MINIMUM_BLOCK_FEE_PER_COST': 4,
            'MINIMUM_BLOCK_FEE_EXPIRATION': 1_900_000_000, 'SPEND_PENALTY_COST': 400_000, 'version': '2.8.0'}
    r = SCAN.block_rules_of(node, None, 12_000_000_000)
    assert (r.minimum_fee_per_cost, r.max_skipped_items, r.max_spends_per_block, r.spend_penalty_cost,
            r.minimum_fee_expiration, r.block_max_cost) == (4, 7, 5_000, 400_000, 1_900_000_000, 12_000_000_000)
    assert '2.8.0' in r.source
    assert SCAN.block_rules_of(node, 0, None).minimum_fee_per_cost == 0  # the config turns it off
    assert SCAN.block_rules_of(node, 10, None).minimum_fee_per_cost == 10
    assert SCAN.block_rules_of(node, None, None).block_max_cost == CONF.BLOCK_MAX_COST


def test_an_older_node_has_no_minimum_and_orders_by_fee_per_cost():
    old = {'MAX_SKIPPED_ITEMS': 10, 'version': '2.5.7'}  # before the minimum fee and the spend penalty
    r = SCAN.block_rules_of(old, 4, None)  # a minimum in the config means nothing to it
    assert (r.minimum_fee_per_cost, r.spend_penalty_cost, r.max_spends_per_block) == (0, 0, None)
    one, many = tx('one spend', 10_000_000, 100_000_000), tx('many spends', 10_000_000, 100_000_001, spends=20)
    assert names(SCAN.mempool_blocks([one, many], r)) == [['many spends', 'one spend']]


def test_without_the_node_the_built_in_rules():
    assert SCAN.block_rules_of(None, None, None) == RULES
