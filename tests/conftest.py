"""pytest runs from the repo root: `src` is imported from there, and CONF opens its files with
relative paths (resources/, db/)"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.chdir(ROOT)


def pytest_addoption(parser):
    parser.addoption('--speed', action='store_true', help='measure the screens too (tests/speed): minutes, '
                     'with the node running')
