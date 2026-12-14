"""The colors of a count heat map: one very busy cell does not make the others all alike."""
import src.HEATMAPtiller as HEAT

RAMP = [(i, i, i) for i in range(7)]


def levels(style, counts):
    top = style.view_top(counts)
    return [RAMP.index(style.color(c, 3600, top)) for c in counts], top


def test_quantile_log_scale_keeps_the_cells_apart():
    # warnings an hour on a real log: most in the hundreds or thousands, one flood of ~500,000
    counts = [31] * 20 + [40] * 20 + [566] * 40 + [1183] * 30 + [4400] * 18 + [498570] * 2
    style = HEAT.HeatmapStyle(RAMP, zero=(9, 9, 9), top_quantile=0.95, log_scale=True)
    got, top = levels(style, counts)
    assert top == 4400
    assert sorted(set(got)) == [2, 3, 5, 6], got  # 31, 40, then 566 and 1183, then 4400 and the flood
    assert got[-1] == 6 and got[-3] == 6  # the flood takes the last color, as the cap

    # the old way: compared with the busiest cell, all but the flood are the first color
    plain = HEAT.HeatmapStyle(RAMP, zero=(9, 9, 9))
    got, _ = levels(plain, counts)
    assert set(got[:-2]) == {0}


def test_legend_says_when_the_busiest_cells_are_above_the_last_color():
    style = HEAT.HeatmapStyle(RAMP, zero=(9, 9, 9), top_quantile=0.95, log_scale=True, count_name='warnings')
    labels = [label for _, label in style.legend(4400, 498570)]
    assert labels[:3] == ['no warnings', '66', '4,400+']
    labels = [label for _, label in style.legend(4400, 4400)]
    assert labels[2] == 'busiest 4,400'
    assert style.color(1, 60, 1) == RAMP[-1]  # a top of 1: every event is the last color
