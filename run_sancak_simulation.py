"""Sancak Mahallesi, Pazartesi gece vardiyası: çözer ve tek dosyalık haritasını yazar (output/sancak_map.html)."""

import sys

from run_simulation import run

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    run("SANCAK")
