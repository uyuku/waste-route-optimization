"""W5 / W6: sıra kararlılığı ve kapsama hesabı (fixture dışı durumlar)."""
import collections
import random

from paths import ROOT  # noqa: F401
import networkx as nx
import pandas as pd
import pytest

from src.road_network import haversine_m
from src.schedule import InvalidWindow, parse_window
from src.simulation.neighborhood_pipeline import NeighborhoodPipeline

COLS = ["mahalle", "cadde_sokak", "gun", "baslama_saati", "bitis_saati", "cop_tipi"]


def chain(names):
    g = nx.MultiDiGraph()
    for i in range(len(names) + 1):
        g.add_node(i, y=39.9 + i * 0.0004, x=32.8)
    for i, nm in enumerate(names):
        d = haversine_m(g.nodes[i]["y"], 32.8, g.nodes[i + 1]["y"], 32.8)
        g.add_edge(i, i + 1, length=d, name=nm)
        g.add_edge(i + 1, i, length=d, name=nm)
    return g


def load(tmp_path, rows, names, **kw):
    f = tmp_path / "s.csv"
    pd.DataFrame(rows, columns=COLS).to_csv(f, index=False)
    p = NeighborhoodPipeline("TESTMAH", schedule_csv=str(f), **kw)
    p.G = chain(names)
    p._index_osm_edges()
    p._load_and_match_schedule()
    return p


def row(name, start, end, day="Pazartesi", mah="TESTMAH"):
    return (mah, name, day, start, end, "Çöp")


@pytest.mark.parametrize("seed", range(5))
def test_every_row_is_accounted_for_on_random_schedules(tmp_path, seed):
    rnd = random.Random(seed)
    names = [f"BETA{i} SOKAK" for i in range(12)]
    pool = names + ["YOK BİR SOKAK", "KÖYİÇİ MEVKİ", "BETA3 CADDE"]
    rows = []
    for _ in range(70):
        h, m = rnd.choice([21, 22, 23, 0, 1, 6, 9]), rnd.choice([0, 15, 30, 45])
        t = h * 60 + m + 15
        rows.append(row(rnd.choice(pool), f"{h:02d}:{m:02d}", f"{t // 60 % 24:02d}:{t % 60:02d}", rnd.choice(["Pazartesi", "Salı"])))
    p = load(tmp_path, rows, names)
    todays = [r for r in rows if r[2] == "Pazartesi"]
    c = p.coverage
    assert c["scheduled_rows"] == len(todays) == c["modeled_visits"] + len(c["unmodeled"])
    seen = collections.Counter(s["csv_row"] for s in p.streets) + collections.Counter(u["csv_row"] for u in c["unmodeled"])
    assert set(seen.values()) == {1} and len(seen) == len(todays)
    order = [(s["start_min"], s["csv_row"]) for s in p.streets]
    assert order == sorted(order)


def test_each_window_is_its_own_visit_with_csv_end(tmp_path):
    p = load(tmp_path, [row("BETA0 SOKAK", "08:00", "08:45"), row("BETA0 SOKAK", "10:00", "14:00"), row("BETA1 SOKAK", "08:10", "08:20")],
             ["BETA0 SOKAK", "BETA1 SOKAK"])
    assert [(s["street"], s["start_min"], s["end_min"]) for s in p.streets] == [
        ("BETA0 SOKAK", 480, 525), ("BETA1 SOKAK", 490, 500), ("BETA0 SOKAK", 600, 840)]


def test_reasons_are_specific(tmp_path):
    rows = [row("BETA0 SOKAK", "21:00", "21:15"), row("BETA1 SOKAK", "21:15", "21:30"), row("BETA0 SOKAK", "09:00", "09:15"),
            row("YOKTUR SOKAK", "21:30", "21:45"), row("KÜMEEVLERİ", "21:30", "21:45"), row("BETA1 SOKAK", "??", "21:45")]
    p = load(tmp_path, rows, ["BETA0 SOKAK", "BETA1 SOKAK"])
    assert collections.Counter(u["reason"] for u in p.coverage["unmodeled"]) == {
        "other_shift": 1, "not_in_road_graph": 1, "not_a_street": 1, "invalid_window": 1}


def test_other_shift_can_be_modelled_in_its_own_run(tmp_path):
    rows = [row("BETA0 SOKAK", "21:00", "21:15"), row("BETA1 SOKAK", "00:15", "00:30"), row("BETA0 SOKAK", "09:00", "09:15")]
    night = load(tmp_path, rows, ["BETA0 SOKAK", "BETA1 SOKAK"])
    day = load(tmp_path, rows, ["BETA0 SOKAK", "BETA1 SOKAK"], shift="Gündüz")
    assert night.shift == "Gece" and [s["start_min"] for s in night.streets] == [1260, 1455]
    assert [s["start_min"] for s in day.streets] == [540] and day.coverage["scheduled_rows"] == 3


def test_missing_day_is_an_error_not_a_silent_switch(tmp_path):
    with pytest.raises(ValueError, match="Pazar"):
        load(tmp_path, [row("BETA0 SOKAK", "08:00", "08:15")], ["BETA0 SOKAK"], day="Pazar")


def test_window_edge_cases():
    assert parse_window("23:45", "00:00", "Gece").end_min == 1440
    assert parse_window("00:15", "00:30", "Gece").start_min == 1455
    assert parse_window("10:00", "09:45", "Gündüz").flag == "end_before_start"
    assert parse_window("10:30", "10:30", "Gündüz").flag == "zero_width"
    assert parse_window("05:00", "14:00", "Gündüz").flag is None
    with pytest.raises(InvalidWindow):
        parse_window("8.30", "09:00", "Gündüz")


def test_street_outside_boundary_is_named_as_such(tmp_path):
    from shapely.geometry import box
    f = tmp_path / "s.csv"
    pd.DataFrame([row("BETA0 SOKAK", "08:00", "08:15"), row("BETA9 SOKAK", "08:15", "08:30")], columns=COLS).to_csv(f, index=False)
    p = NeighborhoodPipeline("TESTMAH", schedule_csv=str(f))
    p.G = chain([f"BETA{i} SOKAK" for i in range(10)])
    p.area = box(32.79, 39.89, 32.81, 39.9015)
    p._index_osm_edges()
    p._load_and_match_schedule()
    assert [s["street"] for s in p.streets] == ["BETA0 SOKAK"]
    assert p.coverage["unmodeled"][0]["reason"] == "outside_neighborhood_boundary"
