"""The values the code sets from the mod hashes of the layers (docs/classification.md): the
asset, the type of a held coin, the vault rule and held_by"""
import src.PUZZLEtiller as PUZ
import src.SCANtiller as SCAN

STANDARD = 'e9aaa49f45bad5c889b86ee3341550c155cfdd10c3a6757de618d20612fffd52'
SINGLETON = '7faa3253bfddd1e0decb0906b2dc6247bbc4cf608f58345d173adb63e8b47c9f'  # singleton_top_layer_v1_1
ONE_OF_N = 'bcb9aa74893bebcfa2da87271b0330bf2773b6391144ae72262b6824d9c55939'
POOL_REWARD = 'adb656e0211e2ab4f42069a4c5efc80dc907e7062be08bf1628c8e5b6d94d25b'  # p2_singleton_or_delayed_puzhash
MIPS = PUZ.MIPS_PREFIX


def classify(*layers, custody):
    """The classification and label of a combination, with the custody its walk would give, as
    if no person had saved it (its entry in the layered overrides is hidden)"""
    fp = '|'.join(layers)
    PUZ._custody_cache[fp] = custody
    saved = PUZ.CONF.KNOWN_LAYERED_PUZZLES.pop(fp, None)
    try:
        c = PUZ.classify_fingerprint(fp)
        return c, PUZ.classification_label(c, fp)
    finally:
        PUZ._custody_cache.pop(fp, None)
        if saved is not None:
            PUZ.CONF.KNOWN_LAYERED_PUZZLES[fp] = saved


def test_the_asset_from_the_outer_layer():
    walk = ('KEY', 'walk')
    assert classify(PUZ.CAT_V1_MOD_HASH, STANDARD, custody=walk)[0]['asset'] == ('CAT1', 'layer 1')
    assert classify(PUZ.CAT_V2_MOD_HASH, STANDARD, custody=walk)[0]['asset'] == ('CAT2', 'layer 1')
    assert classify(PUZ.CAT_V2_MOD_HASH, PUZ.REVOCATION_LAYER_MOD_HASH,
                    custody=('HIDDEN', 'walk'))[0]['asset'] == ('REVOCABLE_CAT', 'layer 2')
    assert classify(STANDARD, custody=walk)[0]['asset'] == ('XCH', 'no family layer')
    assert classify(SINGLETON, STANDARD, custody=walk)[0]['asset'] == (None, 'singleton')


def test_a_held_coin_has_the_type_of_its_asset():
    assert classify(PUZ.CAT_V1_MOD_HASH, STANDARD, custody=('KEY', 'walk'))[1] == 'cni/CAT1 key (auto)'
    assert classify(PUZ.CAT_V2_MOD_HASH, STANDARD, custody=('KEY', 'walk'))[0]['puzzle_type'] == ('CAT2', 'held')
    # a revocable CAT: its inner puzzle is only a hash (HIDDEN), someone still holds it
    c, label = classify(PUZ.CAT_V2_MOD_HASH, PUZ.REVOCATION_LAYER_MOD_HASH, custody=('HIDDEN', 'walk'))
    assert c['puzzle_type'] == ('REVOCABLE_CAT', 'held') and label == 'cni/rCAT hidden (auto)'
    # a singleton with no purpose layer has no asset: its type is SINGLETON
    assert classify(SINGLETON, STANDARD, custody=('KEY', 'walk'))[0]['puzzle_type'] == ('SINGLETON', 'held')


def test_the_vault_rule():
    c, label = classify(SINGLETON, *MIPS, ONE_OF_N, custody=('KEYS', 'walk'))
    assert c['puzzle_type'] == ('VAULT', 'vault rule') and c['held_by'][0] is None  # it is the vault
    assert label == 'cni/vault keys · 1 of n (auto)'


def test_held_by_a_vault():
    member = PUZ.MIPS_SINGLETON_MEMBER_MOD_HASH
    c, label = classify(PUZ.CAT_V2_MOD_HASH, *MIPS, member, custody=('SINGLETON', 'walk'))
    assert c['held_by'] == ('VAULT', 'vault rule') and c['puzzle_type'] == ('CAT2', 'held')
    assert label == 'cni/CAT2 singleton · vault (auto)'
    c, label = classify(*MIPS, member, custody=('SINGLETON', 'walk'))
    assert c['held_by'] == ('VAULT', 'vault rule') and label == 'cni/XCH singleton · vault (auto)'
    # an NFT: the MIPS layers come after its NFT layers
    nft = [SINGLETON, 'a04d9f57764f54a43e4030befb4d80026e870519aaa66334aef8304f5d0393c2']  # nft_state_layer
    assert classify(*nft, *MIPS, member, custody=('SINGLETON', 'walk'))[0]['held_by'] == ('VAULT', 'vault rule')
    # MIPS keys without the singleton member: no vault holds it
    assert classify(PUZ.CAT_V2_MOD_HASH, *MIPS, ONE_OF_N, custody=('KEYS', 'walk'))[0]['held_by'][0] is None


def test_a_pool_reward_is_held_by_a_pool_contract_not_a_vault():
    c, label = classify(POOL_REWARD, custody=('SINGLETON', 'layer 1'))
    assert c['held_by'] == ('POOL', 'pool contract rule') and label == 'cni/XCH singleton · pool reward (auto)'


NFT_STATE = 'a04d9f57764f54a43e4030befb4d80026e870519aaa66334aef8304f5d0393c2'
NFT_UPDATER = 'fe8a4b4e27a2e29a4d3fc7ce9d527adbcaccbab6ada3903ccf3ba9a769d2d78b'
P2_PARENT = 'b10ce2d0b18dcf8c21ddfaf55d9b9f0adcbf1e0beb55b1a8b9cad9bbff4e5f22'


def state_layer_singleton(updater: str):
    """A singleton around the NFT state layer around the standard transaction"""
    inner = PUZ.catalog_program(STANDARD).curry(PUZ.PyProgram.to(b'\x01' * 48))
    state = PUZ.catalog_program(NFT_STATE)
    state = state.curry(bytes.fromhex(NFT_STATE), PUZ.PyProgram.to((b'r' * 32, None)), bytes.fromhex(updater), inner)
    struct = PUZ.PyProgram.to((bytes.fromhex(SINGLETON), (b'l' * 32, b'p' * 32)))
    return PUZ.catalog_program(SINGLETON).curry(struct, state)


def test_a_datalayer_store_and_an_nft_have_the_same_layers_the_updater_tells():
    store, nft = state_layer_singleton(PUZ.STORE_METADATA_UPDATER_HASH), state_layer_singleton(NFT_UPDATER)
    fp = SCAN.classify_puzzle(store)[0]
    assert fp == SCAN.classify_puzzle(nft)[0] == '|'.join([SINGLETON, NFT_STATE, STANDARD])
    c = SCAN.catalog_classification(fp, bytes(store))
    assert c['puzzle_type'] == ('DATALAYER', 'DataLayer rule') and c['label'] == 'cni/DataLayer store key'
    c = SCAN.catalog_classification(fp, bytes(nft))
    assert c['puzzle_type'][0] == 'NFT' and c['label'] == 'cni/NFT key'
    # one with the same layers does not tell what a coin is: the name of both
    for reveal in (store, nft):
        assert SCAN.catalog_classification(fp, bytes(reveal), example=True)['label'] == 'DataLayer store / NFT'
        assert SCAN.catalog_label(fp, bytes(reveal), example=True)[0] == 'DataLayer store / NFT'
    # an address with no coin spent yet is told from the last spend of its singleton
    assert PUZ.singleton_state(store, PUZ.PyProgram.to([])) == {'puzzle_type': 'DATALAYER'}


def test_a_datalayer_mirror():
    mirror = PUZ.catalog_program(P2_PARENT).curry(1)
    assert mirror.get_tree_hash().hex() == '03c8adaf87e5af0e4087c9b5271feff4d17f33b68fba84bf1c0846f4e649abee'
    c = SCAN.catalog_classification(SCAN.classify_puzzle(mirror)[0], bytes(mirror))
    assert (c['label'], c['puzzle_type'][0]) == ('DataLayer mirror', 'DATALAYER_MIRROR')
    # inside a CAT it is another combination, the name is not for it
    assert classify(PUZ.CAT_V2_MOD_HASH, P2_PARENT, custody=('CONTRACT', 'walk'))[0]['puzzle_type'][0] is None
