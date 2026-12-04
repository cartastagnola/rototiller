"""The XCH amounts cut their hidden decimals, never round them up (ui rule 18)"""
import src.UTILStiller as UTILS

XCH = 1_000_000_000_000


def test_human_amount_cuts():
    assert UTILS.human_amount(49_999_999_999_999).strip() == '49.999<>'
    assert UTILS.human_amount(50 * XCH).strip() == '50'
    assert UTILS.human_amount(1_234_500_000_000_000).strip() == '1_234.5'
    assert UTILS.human_amount(999_999_999).strip() == '999_999_999 ω'


def test_xch_cut():
    assert UTILS.xch_cut(49_999_999_999_999, 4, ',') == '49.9999'
    assert UTILS.xch_cut(1_234 * XCH + 999_999, 6) == '1_234.000000'
    assert UTILS.xch_cut(999_999, 6) == '0.000000'
