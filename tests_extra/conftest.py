"""Sözleşme testlerinin (tests/) DIŞINDAKİ ek testler. tests/ salt okunurdur; oradaki yardımcılar yalnızca içe aktarılır."""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
for path in (ROOT, os.path.join(ROOT, "tests")):
    if path not in sys.path:
        sys.path.insert(0, path)
