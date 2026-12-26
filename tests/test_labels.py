"""The label of a layered puzzle (docs/classification.md, "The label"), on catalog puzzles"""
import src.PUZZLEtiller as PUZ

CAT_V2 = '37bef360ee858133b69d595a906dc45d01af50379dad515eb9518abb7c1d2a7a'
SETTLEMENT = 'cfbfdeed5c4ca2de3d0bf520b9cb4bb7743a359bd2e6a188d19ce7dffc21d3e7'
SINGLETON = '24e044101e57b3d8c908b8a38ad57848afd29d3eecc439dba45f4412df4954fd'
POOL_MEMBER = 'a8490702e333ddd831a3ac9c22d0fa26d2bfeaf2d33608deb22f0e0123eb0494'
POOL_WAITING = 'a317541a765bf8375e1c6e7c13503d0d2cbf56cacad5182befe947e78e2c0307'
UNKNOWN = 'ab' * 32


def label(*layers, custody=None):
    """The label the layers give, as if no person had saved the combination (its entry in the
    layered overrides is hidden: the rules are tested, not the names saved).
    custody: (custody, origin), as the walk of an example would give it (the custody cache)"""
    fp = '|'.join(layers)
    PUZ._custody_cache.pop(fp, None)
    if custody:
        PUZ._custody_cache[fp] = custody
    saved = PUZ.CONF.KNOWN_LAYERED_PUZZLES.pop(fp, None)
    try:
        return PUZ.classification_label(PUZ.classify_fingerprint(fp), fp)
    finally:
        PUZ._custody_cache.pop(fp, None)
        if saved is not None:
            PUZ.CONF.KNOWN_LAYERED_PUZZLES[fp] = saved


def test_project_of_the_naming_source_not_the_copies():
    assert PUZ.owner_projects(CAT_V2) == {'chia'}  # also built by crypto_utils and wallet_lib
    assert label(CAT_V2, SETTLEMENT, custody=('OFFER', 'walk')) == 'cni/CAT2 offer (auto)'


def test_the_subtype_tells_the_plot_nft_states_apart():
    member = label(SINGLETON, POOL_MEMBER, custody=('CONTRACT', 'walk'))
    waiting = label(SINGLETON, POOL_WAITING, custody=('CONTRACT', 'walk'))
    assert member == 'cni/plot NFT contract · pool member (auto)'
    assert waiting == 'cni/plot NFT contract · waiting room (auto)'


def test_unknown_layers_no_project_and_a_guess_only_when_shown():
    assert label(CAT_V2, UNKNOWN, custody=('UNKNOWN', 'walk')) == 'CAT + ?abababab'  # no type: the family
    assert label(CAT_V2, UNKNOWN, custody=('ANYONE', 'inferred')) == 'CAT2 anyone + ?abababab (guess)'
    assert label(UNKNOWN) == '?abababab'


def test_an_unknown_layer_named_by_its_code_match(monkeypatch):
    monkeypatch.setattr(PUZ, 'CODE_GUESSES', {UNKNOWN: SETTLEMENT})
    name = PUZ.catalog_short_name(SETTLEMENT, ' ')
    assert label(CAT_V2, UNKNOWN, custody=('UNKNOWN', 'walk')) == f'CAT + ~{name} (guess)'
    assert label(CAT_V2, UNKNOWN, 'cd' * 32, custody=('UNKNOWN', 'walk')) == f'CAT + ~{name} ?cdcdcdcd (guess)'
    assert label(UNKNOWN, UNKNOWN) == f'~{name} (guess)'  # a compiled mod: body and table, one name


def test_a_code_match_names_a_layer_only_when_it_is_a_build_with_half_its_code():
    big = PUZ.CODE_MATCH_MIN_SUBTREES * 10
    assert PUZ.code_guess([('a', 0.79, 0.71)], big) == 'a'
    assert PUZ.code_guess([('a', 0.45, 0.30)], big) is None  # less than half of its code
    assert PUZ.code_guess([('a', 1.00, 0.07)], big) is None  # its code is inside a much bigger puzzle
    assert PUZ.code_guess([('a', 0.90, 0.95)], PUZ.CODE_MATCH_MIN_SUBTREES - 1) is None  # too small
    assert PUZ.code_guess([('a', 0.55, 0.40), ('b', 0.80, 0.60), ('c', 1.0, 0.05)], big) == 'b'


def test_the_body_of_a_guessed_compiled_mod_takes_its_guess(tmp_path):
    import sqlite3
    import src.SCANtiller as SCAN
    from chia.types.blockchain_format.program import Program as PyProgram
    body = PyProgram.to([2, [1, 5], 1])  # some code
    compiled = body.curry(PyProgram.to(7))  # a compiled mod: its body with a table of constants
    mod_hash, body_hash = compiled.get_tree_hash().hex(), body.get_tree_hash().hex()
    conn = sqlite3.connect(tmp_path / 'p.db')
    SCAN.create_puzzles_db(conn)
    conn.execute("INSERT INTO unknown_mods (mod_hash, code, first_height) VALUES (?,?,1)", (mod_hash, bytes(compiled)))
    conn.execute("INSERT INTO unknown_mod_matches VALUES (?,0,?,0.8,0.7)", (mod_hash, SETTLEMENT))
    conn.execute("INSERT INTO mod_sizes VALUES (?, 100)", (mod_hash,))
    try:
        SCAN.load_code_guesses(conn)
        assert (PUZ.CODE_GUESSES, PUZ.CODE_GUESS_BODIES) == ({mod_hash: SETTLEMENT}, {body_hash: SETTLEMENT})
        name = PUZ.catalog_short_name(SETTLEMENT, ' ')
        assert label(SINGLETON, mod_hash, body_hash) == f'singleton + ~{name} (guess)'
        # the same body under a mod with no guess: not named (its mod may be something else)
        assert label(SINGLETON, UNKNOWN, body_hash) == f'singleton + ?abababab ?{body_hash[:8]}'
    finally:
        PUZ.set_code_guesses({})
