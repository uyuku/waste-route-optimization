"""Haftalık çalıştırma: gün grupları, kamyon alt sınırı ve kapsama hesabı."""
import itertools
import random

from paths import ROOT  # noqa: F401
import pytest

from src.benchmark.weekly import min_trucks, plan
from src.schedule import load_schedule, shift_of

CSV = "data/raw/cankaya_cop_takvimi.csv"


@pytest.mark.parametrize("mahalle", ["SANCAK", "BEYTEPE (LODUMLU)", "DOĞUŞ", "KIZILAY"])
def test_plan_covers_every_day_and_shift_once(mahalle):
    rows = load_schedule(CSV)
    rows = rows[rows["mahalle"] == mahalle]
    want = {(d, shift_of(t)) for d, t in zip(rows["gun"], rows["baslama_saati"])}
    got = [(d, shift) for shift, days in plan(mahalle) for d in days]
    assert len(got) == len(set(got)) and set(got) == want


def feasible(visits, times, k):
    """Kaba kuvvet: yol süresi sıfırken k kamyon bütün işlere zamanında başlayabilir mi."""
    for order in itertools.permutations(range(len(visits))):
        free = [0.0] * k
        for i in order:
            t = min(range(k), key=lambda q: free[q])
            begin = max(free[t], visits[i]["start_min"])
            if begin > visits[i]["end_min"] + 1e-9:
                break
            free[t] = begin + times[i]
        else:
            return True
    return False


@pytest.mark.parametrize("seed", range(25))
def test_min_trucks_is_a_valid_lower_bound(seed):
    rnd = random.Random(seed)
    n = rnd.randint(2, 6)
    visits = []
    for _ in range(n):
        a = rnd.choice([0, 15, 30])
        visits.append({"start_min": a, "end_min": a + rnd.choice([0, 15, 30])})
    times = [rnd.choice([4, 9, 20, 35]) for _ in range(n)]
    true = next(k for k in range(1, n + 1) if feasible(visits, times, k))
    assert 1 <= min_trucks(visits, times) <= true


def test_min_trucks_sees_simultaneous_work():
    same_moment = [{"start_min": 60, "end_min": 60}] * 4
    assert min_trucks(same_moment, [5, 5, 5, 5]) == 4
    assert min_trucks([], []) == 0
