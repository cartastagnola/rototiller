"""Links (docs/ui-rules.md rule 17): which rows of the coin record and of the block DETAILS open something"""
import curses

from src import SCREENStiller as S
from src.CONFtiller import ADD_PREFIX


def coin(spent=10, coinbase=False, parent_hash=b'\x02' * 32):
    # the cached coin record: coin id, confirmed, spent, coinbase, puzzle hash, parent, amount,
    # timestamp, record type, parent puzzle hash
    return (b'\x01' * 32, 5, spent, coinbase, b'\x03' * 32, b'\x04' * 32, 1, 0, 0, parent_hash)


ROWS = [['Coin_id / coin_name', 'x'], ['Confirmed Index', '5'], ['Spent Index', '10'], ['Coinbase', 'False'],
        ['Puzzle Hash', '0x..'], ['Parent Coin Info / Coin_id', '0x..'], ['Parent Puzzle Hash', '0x..'],
        ['Hint', f'{ADD_PREFIX}1abc'], ['Raw Hint', '0x..']]


def test_coin_record_links():
    links = S.coin_record_links(ROWS, coin())
    assert links[0] is None and links[3] is None and links[8] is None
    assert links[1] == ('block', 5, 'block_coins_added', '0x' + '01' * 32)
    assert links[2] == ('block', 10, 'block_coins_removed', '0x' + '01' * 32)
    assert links[4] == ('address', '0x' + '03' * 32)
    assert links[5] == ('coin', '0x' + '04' * 32)
    assert links[6] == ('address', '0x' + '02' * 32)
    assert links[7] == ('address', f'{ADD_PREFIX}1abc')
    assert S.link_cell_attrs(links) == {(i, 1): curses.A_UNDERLINE for i in (1, 2, 4, 5, 6, 7)}


def test_no_link_when_nothing_to_open():
    # unspent: no spent block; a reward coin: no parent coin, no parent puzzle hash
    links = S.coin_record_links(ROWS, coin(spent=0, coinbase=True, parent_hash=None))
    assert links[2] is None and links[5] is None and links[6] is None


def test_block_details_links():
    labels = ['header_hash', 'farmer_puzzle_hash', 'pool_puzzle_hash', 'prev_transaction_block_height', 'cost']
    values = ['0xaa', '0xbb', '0xcc', 99, 7]
    assert S.block_details_links([labels, values]) == [
        None, ('address', '0xbb'), ('address', '0xcc'), ('block', 99, 'current_bloc'), None]
    assert S.block_details_links([['block'], ['loading...']]) == [None]
    assert S.block_details_links([labels[3:4], [0]]) == [None]  # no previous transaction block


def test_the_first_block_does_not_ask_for_the_unspent_coins(tmp_path):
    """In the node DB a spent height of 0 is a coin not spent: millions of them"""
    import sqlite3
    from src import WDBtiller as WDB
    path = str(tmp_path / 'node.sqlite')
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE coin_record (coin_name BLOB, confirmed_index INT, spent_index INT, coinbase INT, "
                 "puzzle_hash BLOB, amount BLOB)")
    conn.executemany("INSERT INTO coin_record VALUES (?, ?, ?, 0, ?, ?)",
                     [(bytes([n]) * 32, made, spent, b'\x09' * 32, (1).to_bytes(8, 'big'))
                      for n, made, spent in ((1, 0, 0), (2, 5, 0), (3, 5, 7))])
    conn.commit()
    conn.close()
    added, removed = WDB.block_coins(path, 0)
    assert len(added) == 1 and removed == []
    assert [len(coins) for coins in WDB.block_coins(path, 7)] == [0, 1]
