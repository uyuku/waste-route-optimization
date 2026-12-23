"""W1: zaman pencereleri çözücü kısıtıdır (fixture'ın çeşitlendirilmiş hâlleri ve kaba kuvvet karşılaştırması)."""
import itertools
import random

import pytest
from paths import ROOT  # noqa: F401
from instances import random_pipeline
from src.simulation.neighborhood_pipeline import NeighborhoodPipeline

import importlib.util
import pathlib

_spec = importlib.util.spec_from_file_location("contract_conftest", pathlib.Path(ROOT) / "tests" / "conftest.py")
contract = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(contract)


def fixture_like(rows, start, step, width, depot=None, cap=None, grid=9, oneway_seed=None):
    """Sözleşme fixture'ının parametreli hâli: sokak sayısı, saat, aralık, depo ve tek yönler değişebilir."""
    kw = {"depot_node": depot}
    if cap is not None:
        kw["truck_capacity_kg"] = cap
    p = NeighborhoodPipeline("TEST", **kw)
    p.G = contract.make_grid(grid)
    if oneway_seed is not None:
        rnd = random.Random(oneway_seed)
        for i in range(1, grid - 1):  # iç düşey caddeler tek yönlü olur, satırlar iki yönlü kalır
            up = rnd.random() < 0.5
            for r in range(grid - 1):
                a, b = r * grid + i, (r + 1) * grid + i
                p.G.remove_edge(*((b, a) if up else (a, b)))
    p.G_undirected = p.G.to_undirected()
    p.streets = []
    for k, r in enumerate(rows):
        a, b = r * grid, r * grid + grid - 1
        if k % 2:
            a, b = b, a
        path, dist = p._directed_path(a, b)
        st = start + step * k
        p.streets.append(dict(id=k + 1, street=f"V{k}", time_window_str="x", start_min=st, end_min=st + width, entry_node=a, exit_node=b,
                              service_path=path, service_dist_m=dist, lat=39.9, lon=32.8, demand_kg=400.0, is_control_target=k == 0,
                              matched_by_name=True, direction_forced_undirected=False))
    return p


def check_common(p, b, o):
    visits = [s for s in o["steps"] if s.get("type") != "DEPOT_TRIP"]
    assert sorted(s["visit"] for s in visits) == list(range(len(p.streets)))
    assert visits[0]["visit"] == 0 and visits[-1]["visit"] == len(p.streets) - 1
    assert abs(o["service_distance_km"] - b["service_distance_km"]) < 1e-6
    for s in visits:
        st = p.streets[s["visit"]]
        assert s["service_start_min"] >= st["start_min"] - 1e-6
        assert abs(s["sla_violation_min"] - max(0.0, s["service_start_min"] - st["end_min"])) < 0.11
    assert o["objective_m"] <= b["objective_m"]
    if b["total_delay_minutes"] == 0 and b["unreachable_legs"] == 0:
        assert o["total_delay_minutes"] == 0 and o["total_distance_km"] <= b["total_distance_km"] + 1e-6


@pytest.mark.parametrize("rows,start,step,width,oneway", [
    ([0, 8, 1, 7, 2, 6, 3, 5, 4, 0, 8, 3], 480, 30, 15, None),
    ([4, 0, 7, 2], 300, 25, 10, 1),
    ([3, 3, 3, 8, 0, 5, 1], 1290, 40, 60, 2),
    ([8, 0] * 9, 615, 28, 5, 3),
    ([1, 6, 2, 7, 3, 8, 4, 0, 5], 480, 5, 240, 4),
    ([5, 1, 6], 0, 60, 0, None),
])
def test_contract_fixture_variations(rows, start, step, width, oneway):
    p = fixture_like(rows, start, step, width, oneway_seed=oneway)
    b, o = p._run_baseline(), p._run_fixed_endpoint_carp()
    check_common(p, b, o)


@pytest.mark.parametrize("seed", range(4))
def test_random_instances(seed):
    p = random_pipeline(seed, streets=14, start=[480, 1260, 300, 0][seed], spacing=[14, 9, 20, 4][seed])
    check_common(p, p._run_baseline(), p._run_fixed_endpoint_carp())


def test_infeasible_windows_are_reported_one_by_one():
    p = random_pipeline(11, streets=16, tight=True, width=(5, 15))
    b, o = p._run_baseline(), p._run_fixed_endpoint_carp()
    check_common(p, b, o)
    assert o["late_visits"] == len(o["window_violations"]) > 0
    assert abs(sum(v["minutes_late"] for v in o["window_violations"]) - o["total_delay_minutes"]) < 0.11
    assert o["total_delay_minutes"] < b["total_delay_minutes"]


def test_wide_windows_let_the_optimizer_shorten_the_route():
    """Pencereler gevşekse çözücü sırayı değiştirebilmelidir; hep mevcut sırayı döndüren bir çözücü burada kalır."""
    p = random_pipeline(21, streets=14, spacing=0, width=(900, 901))
    b, o = p._run_baseline(), p._run_fixed_endpoint_carp()
    check_common(p, b, o)
    assert o["total_delay_minutes"] == b["total_delay_minutes"] == 0
    assert o["deadhead_distance_km"] < 0.75 * b["deadhead_distance_km"] and not o["kept_clock_order"]


@pytest.mark.parametrize("seed,tight", [(s, t) for s in range(5) for t in (False, True)])
def test_matches_brute_force_on_small_instances(seed, tight):
    p = random_pipeline(40 + seed, streets=6, spacing=7, width=(3, 25), tight=tight)
    o = p._run_fixed_endpoint_carp()
    n, best = len(p.streets), float("inf")
    free = [i for i in range(n) if p.streets[i]["reversible"]]
    for middle in itertools.permutations(range(1, n - 1)):
        for bits in itertools.product((False, True), repeat=len(free)):
            r = p._simulate_route([0, *middle, n - 1], "bf", reverse={i for i, b in zip(free, bits) if b})
            best = min(best, r["objective_m"])
    assert o["objective_m"] <= best * 1.001 + 1.0


@pytest.mark.parametrize("seed", [0, 3])
def test_same_input_same_output(seed):
    runs = []
    for _ in range(2):
        p = random_pipeline(seed, streets=16, depot=0, cap=1500.0, tight=seed == 3)
        runs.append(p._run_fixed_endpoint_carp())
    assert runs[0] == runs[1]


def test_depot_time_is_inside_the_plan():
    """Boşaltma süresi pencereleri etkiler; çözücü depo sırasını bilerek seçmeli, simülatör sonradan eklememelidir."""
    p = random_pipeline(8, streets=16, depot=27, cap=1200.0, spacing=18)
    b, o = p._run_baseline(), p._run_fixed_endpoint_carp()
    check_common(p, b, o)
    assert o["objective_m"] < b["objective_m"]


def test_the_search_never_looks_at_the_clock():
    """OR-Tools'un her aday için gizli 0,1 sn'lik sınırı, yüklü makinede farklı rota veriyordu (Üniversiteler, Ahlatlıbel, Yaşamkent)."""
    from ortools.util.optional_boolean_pb2 import BOOL_FALSE

    from src.simulation.route_solver import search_parameters

    params = search_parameters()
    assert not params.HasField("time_limit") and params.secondary_ls_time_limit_ratio == 0
    assert params.lns_time_limit.ToSeconds() >= 10 ** 6
    moves = params.local_search_operators
    timed = [f.name for f in moves.DESCRIPTOR.fields if f.name.endswith("_lns")]
    assert len(timed) >= 5 and all(getattr(moves, name) == BOOL_FALSE for name in timed)
    assert params.use_cp_sat == BOOL_FALSE and params.use_generalized_cp_sat == BOOL_FALSE
