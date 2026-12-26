"""The values the code sets from the mod hashes of the layers (docs/classification.md): the
asset, the type of a held coin, the vault rule and held_by"""
import src.PUZZLEtiller as PUZ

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
