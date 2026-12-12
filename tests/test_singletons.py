"""Singletons in the address viewer: the NFT and DID ids searched, and what an NFT's puzzle and its
last spend say (PUZ.singleton_state), read in a thread like the DETAILS tab does"""
import threading

import src.PUZZLEtiller as PUZ
import src.UTILStiller as UTILS
from chia.types.blockchain_format.program import Program as PyProgram
from chia.wallet.nft_wallet.nft_puzzle_utils import (create_nft_layer_puzzle_with_curry_params,
                                                      create_ownership_layer_puzzle, metadata_to_program)
from chia.wallet.nft_wallet.nft_puzzles import NFT_METADATA_UPDATER
from chia.wallet.puzzles.singleton_top_layer_v1_1 import puzzle_for_singleton

LAUNCHER = bytes(range(32))
DID = b'\xdd' * 32
ROYALTY = b'\xaa' * 32


def test_nft_and_did_ids_give_the_launcher_id_and_back():
    for puzzle_type in ('NFT', 'DID'):
        singleton_id = UTILS.launcher_to_singleton_id(LAUNCHER, puzzle_type)
        assert singleton_id.startswith('nft1' if puzzle_type == 'NFT' else 'did:chia:1')
        assert UTILS.singleton_id_to_launcher(singleton_id) == (puzzle_type, LAUNCHER)
    assert UTILS.launcher_to_singleton_id(LAUNCHER, None) == '0x' + LAUNCHER.hex()
    assert UTILS.singleton_id_to_launcher('xch1' + 'q' * 58) is None
    assert UTILS.singleton_id_to_launcher('nft1notbech32') is None


def nft_spend(conditions: list) -> tuple:
    """(puzzle, solution) of an NFT with an owner DID and royalties, whose p2 puzzle is `1`: it
    outputs its solution, so the spend makes the conditions given"""
    metadata = metadata_to_program({b'u': ['https://a.example/1.png'], b'h': b'\x01' * 32, b'sn': 3, b'st': 10})
    ownership = create_ownership_layer_puzzle(LAUNCHER, DID, PyProgram.to(1), 250, royalty_puzzle_hash=ROYALTY)
    state = create_nft_layer_puzzle_with_curry_params(metadata, NFT_METADATA_UPDATER.get_tree_hash(), ownership)
    puzzle = puzzle_for_singleton(LAUNCHER, state)
    # singleton solution (lineage proof, amount, state layer solution ((ownership solution (p2 solution))))
    solution = PyProgram.to([[], 1, [[conditions]]])
    return puzzle, solution


def state_in_a_thread(puzzle, solution) -> dict:
    """singleton_state in another thread than the one that loaded chia's programs (a program of
    chia_rs can not be used in another thread: chia's NFT helpers crashed the DETAILS tab). The
    thread reads the puzzle and solution from bytes, as it does from the node (read_spend)"""
    out = {}
    puzzle, solution = bytes(puzzle), bytes(solution)
    thread = threading.Thread(target=lambda: out.update(
        PUZ.singleton_state(PyProgram.from_bytes(puzzle), PyProgram.from_bytes(solution))))
    thread.start()
    thread.join()
    return out


def test_an_nft_state_is_read_in_a_thread():
    puzzle, solution = nft_spend([[51, b'\x02' * 32, 1]])
    assert PUZ.outer_facts(puzzle) == {'family': 'SINGLETON', 'launcher_id': LAUNCHER}
    state = state_in_a_thread(puzzle, solution)
    assert state['puzzle_type'] == 'NFT'
    assert state['owner_did'] == DID
    assert (state['royalty_address'], state['royalty_bps']) == (ROYALTY, 250)
    assert state['metadata'] == {'data_uris': ['https://a.example/1.png'], 'data_hash': '01' * 32,
                                 'edition_number': 3, 'edition_total': 10}
    assert 'state_error' not in state


def test_the_last_spend_adds_a_uri_and_changes_the_owner_did():
    new_did = b'\xee' * 32
    puzzle, solution = nft_spend([[-24, NFT_METADATA_UPDATER, (b'u', b'https://b.example/1.png')],
                                  [-10, new_did, [], b'\x03' * 32]])
    state = state_in_a_thread(puzzle, solution)
    assert state['metadata']['data_uris'] == ['https://b.example/1.png', 'https://a.example/1.png']
    assert state['owner_did'] == new_did
    puzzle, solution = nft_spend([[-10, [], [], b'\x03' * 32]])  # the DID taken away
    assert state_in_a_thread(puzzle, solution)['owner_did'] is None


def test_a_puzzle_that_is_no_singleton_has_no_state():
    assert PUZ.outer_facts(PyProgram.to(1)) == {}
    assert PUZ.singleton_state(PyProgram.to(1), PyProgram.to([])) == {'puzzle_type': None}
