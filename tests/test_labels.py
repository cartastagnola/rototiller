"""The label of a layered puzzle (docs/classification.md, "The label"), on catalog puzzles"""
import src.PUZZLEtiller as PUZ

CAT_V2 = '37bef360ee858133b69d595a906dc45d01af50379dad515eb9518abb7c1d2a7a'
SETTLEMENT = 'cfbfdeed5c4ca2de3d0bf520b9cb4bb7743a359bd2e6a188d19ce7dffc21d3e7'
SINGLETON = '24e044101e57b3d8c908b8a38ad57848afd29d3eecc439dba45f4412df4954fd'
POOL_MEMBER = 'a8490702e333ddd831a3ac9c22d0fa26d2bfeaf2d33608deb22f0e0123eb0494'
POOL_WAITING = 'a317541a765bf8375e1c6e7c13503d0d2cbf56cacad5182befe947e78e2c0307'
UNKNOWN = 'ab' * 32


def label(*layers, custody=None):
    """custody: (custody, origin), as the walk of an example would give it (the custody cache)"""
    fp = '|'.join(layers)
    PUZ._custody_cache.pop(fp, None)
    if custody:
        PUZ._custody_cache[fp] = custody
    try:
        return PUZ.classification_label(PUZ.classify_fingerprint(fp), fp)
    finally:
        PUZ._custody_cache.pop(fp, None)


def test_project_of_the_naming_source_not_the_copies():
    assert PUZ.owner_projects(CAT_V2) == {'chia'}  # also built by crypto_utils and wallet_lib
    assert label(CAT_V2, SETTLEMENT, custody=('OFFER', 'walk')) == 'cni/CAT offer (auto)'


def test_the_subtype_tells_the_plot_nft_states_apart():
    member = label(SINGLETON, POOL_MEMBER, custody=('CONTRACT', 'walk'))
    waiting = label(SINGLETON, POOL_WAITING, custody=('CONTRACT', 'walk'))
    assert member == 'cni/plot NFT contract · pool member (auto)'
    assert waiting == 'cni/plot NFT contract · waiting room (auto)'


def test_unknown_layers_no_project_and_a_guess_only_when_shown():
    assert label(CAT_V2, UNKNOWN, custody=('UNKNOWN', 'walk')) == 'CAT + ?abababab'  # no type: the family
    assert label(CAT_V2, UNKNOWN, custody=('ANYONE', 'inferred')) == 'CAT anyone + ?abababab (guess)'
    assert label(UNKNOWN) == '?abababab'
