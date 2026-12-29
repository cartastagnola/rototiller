"""The time each screen takes to show its data and the CPU it uses, against its limits (tests/speed):
only with `pytest --speed`, it opens a roto for each screen. The rest checks the tool itself"""
import pytest

from tests.speed import runner
from tests.speed.scenarios import LIMIT, LIMITS, OPEN, SCENARIOS


@pytest.fixture(scope='module')
def folder(request):
    if not request.config.getoption('--speed'):
        pytest.skip('only with --speed')
    with runner.prepared() as work:
        yield work


@pytest.mark.parametrize('scenario', SCENARIOS, ids=[s['name'] for s in SCENARIOS])
def test_screen_speed(scenario, folder):
    result = runner.run(scenario, folder)
    print('\n'.join([runner.HEADER] + runner.lines(result)))
    over = runner.over_limits(result, {**LIMIT, **LIMITS.get(scenario['name'], {})})
    assert not over, '\n'.join(over)


def test_every_ready_screen_is_measured():
    """A new screen needs a scenario: a screen of SCREEN_LEVELS shown without a flag"""
    import src.SCREENStiller as SCREENS
    by_opener = {'address': 'screen_address_viewer', 'block': 'screen_blocks', 'bundle': 'screen_transaction',
                 'puzzle': 'screen_puzzle_detail', 'unknown': 'screen_unknown_mod_detail', 'coin': 'screen_coin_record',
                 'tail_cats': 'screen_tail_cats', 'pair': 'screen_trading_pair'}
    measured = {s['args'].get('screen') or by_opener.get(s['open']) for s in SCENARIOS}
    ready = {screen.__name__ for screen, level in SCREENS.SCREEN_LEVELS.items() if level == 'ready'}
    # no data of their own: the title, two banners; the selector needs a cell of a heat map
    ready -= {'screen_intro', 'screen_splash_install', 'screen_splash_uninstall', 'screen_heatmap_selector'}
    assert ready <= measured, f"no scenario in tests/speed/scenarios.py: {sorted(ready - measured)}"


def test_the_scenarios_are_well_made():
    names = [s['name'] for s in SCENARIOS]
    assert len(set(names)) == len(names) and set(LIMITS) <= set(names)
    assert all(s['open'] in OPEN for s in SCENARIOS)
    assert all(set(limit) <= set(LIMIT) for limit in LIMITS.values())


def test_over_limits_says_which_step_takes_too_much():
    phase = dict(phase='tab 1', first_ms=5, longest_frame_ms=900, most_s=0.1, all_s=0.2, drawing_percent=4,
                 timed_out=False)
    assert runner.over_limits({'phases': [phase]}, LIMIT) == ['tab 1: longest_frame_ms 900.0 > 250']
    assert runner.over_limits({'phases': [{**phase, 'longest_frame_ms': 9, 'timed_out': True}]}, LIMIT) == \
        ['tab 1: never at rest']
    assert runner.over_limits({'phases': [], 'error': 'a\nboom'}, LIMIT) == ['error: boom']
