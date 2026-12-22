"""Çizelge satırlarını dakikaya çevirir ve şüpheli zaman aralıklarını işaretler."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

import pandas as pd

from src.street_names import fold

DAYS = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]
DAY_MIN = 24 * 60
NIGHT_FROM_H, NIGHT_TO_H = 19, 5


class InvalidWindow(ValueError):
    """Saat alanı okunamıyor. Satır varsayılan bir saatle doldurulmaz, modele girmez."""


@dataclass(frozen=True)
class Window:
    start_min: int
    end_min: int
    flag: Optional[str] = None  # "end_before_start" | "zero_width"


def clock_to_min(text) -> int:
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})(?::\d{2})?\s*", str(text))
    if not m or int(m[1]) > 24 or int(m[2]) > 59:
        raise InvalidWindow(f"saat okunamadı: {text!r}")
    return int(m[1]) * 60 + int(m[2])


def shift_of(start_text) -> str:
    h = clock_to_min(start_text) // 60
    return "Gece" if h >= NIGHT_FROM_H or h < NIGHT_TO_H else "Gündüz"


def parse_window(start_text, end_text, shift: str) -> Window:
    """Bitiş saati her zaman CSV'den gelir. Gece vardiyasında 05:00 öncesi ertesi güne yazılır."""
    start, end = clock_to_min(start_text), clock_to_min(end_text)
    if shift == "Gece" and start < NIGHT_TO_H * 60:
        start += DAY_MIN
    while end < start:
        end += DAY_MIN
    if end == start:
        return Window(start, end, "zero_width")
    # "10:00-09:45" gibi kayıtlar: harfi harfine okunursa 23 sa 45 dk. Düzeltilmez, işaretlenir.
    return Window(start, end, "end_before_start" if end - start > 12 * 60 else None)


def window_text(row) -> str:
    return f"{row['baslama_saati']} - {row['bitis_saati']}"


def load_schedule(csv_path: str) -> pd.DataFrame:
    info = os.stat(csv_path)
    return _read(str(csv_path), info.st_mtime_ns, info.st_size)


@lru_cache(maxsize=4)
def _read(csv_path: str, _mtime_ns: int, _size: int) -> pd.DataFrame:
    df = pd.read_csv(csv_path, dtype=str, keep_default_na=False)
    df["csv_row"] = range(2, len(df) + 2)  # başlık 1. satır
    df["mahalle_key"] = df["mahalle"].map(fold)
    return df
