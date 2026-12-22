"""Ek testlerin yolu ve kökü. tests/ salt okunurdur; bu dosyanın adı bilerek conftest.py değildir (tests/conftest.py ile çakışırdı)."""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
