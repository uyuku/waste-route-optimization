"""W4: fixture dışındaki ad eşleme durumları."""
from paths import ROOT  # noqa: F401
import pathlib

import pytest

from src.simulation.neighborhood_pipeline import NeighborhoodPipeline
from src.street_names import is_area_description, match_street, parse, split_csv_name

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_no_raw_control_bytes_in_sources():
    """Teslim edilen dosyada '\\b' yerine ham 0x08 baytı vardı; kısaltma açılımı bu yüzden hiç çalışmıyordu."""
    for f in list((ROOT / "src").rglob("*.py")) + list(ROOT.glob("*.py")):
        bad = [b for b in f.read_bytes() if b < 32 and b not in (9, 10, 13)]
        assert not bad, f"{f}: kontrol baytları {bad[:5]}"


@pytest.mark.parametrize("short,full", [("CD", "CADDESI"), ("CAD.", "CADDESI"), ("SK.", "SOKAGI"), ("SOK", "SOKAGI"),
                                        ("BLV", "BULVARI"), ("BUL", "BULVARI"), ("Sokağı", "SOKAGI"), ("Bulvarı", "BULVARI")])
def test_type_abbreviations_expand(short, full):
    assert parse(f"ALFA {short}") == parse(f"Alfa {full}") and parse(f"ALFA {short}").kind == full


@pytest.mark.parametrize("csv_name,osm,tier", [
    ("1418.SOKAK(449.SK)", "449. Sokak", "alias"),
    ("Ş.MUSTAFA DOĞAN CADDE", "Şehit Mustafa Doğan Caddesi", "alias"),
    ("M.FEVZİ ÇAKMAK CD.", "Mareşal Fevzi Çakmak Caddesi", "alias"),
    ("G.M.K BULVARI", "Gazi Mustafa Kemal Bulvarı", "alias"),
    ("MİLLİ MÜDAFAA CD.", "Millî Müdafaa Caddesi", "exact"),
    ("494/1 SOKAK", "494/1. Sokak", "exact"),
    ("ATAÇ1 SOKAK", "Ataç 1 Sokak", "exact"),
    ("1800.CADDE", "1800. Sokak", "fuzzy"),
    ("NENEHATUN CD.", "Nene Hatun Caddesi", "fuzzy"),
    ("AŞKAABAT CD.(7.CD)", "Aşkabat Caddesi", "fuzzy"),
    ("NİMET CADDE", "Niyet Caddesi", "none"),
    ("494/1 SOKAK", "494. Sokak", "none"),
    ("1481.SOKAK", "1418. Sokak", "none"),
    ("KEMAL SK.", "Namık Kemal Sokak", "none"),
    ("ŞEHİT KUŞDEMİR SK.", "Şehit Güler Sokak", "none"),
    ("M.KEMAL CD.", "Mehmet Akif Caddesi", "none"),
])
def test_tiers(csv_name, osm, tier):
    assert match_street(csv_name, [osm]).tier == tier


def test_type_is_the_last_type_word():
    assert parse("ESKİ YOL SOKAK").kind == "SOKAGI"
    assert split_csv_name("428. CADDE (3.CD)") == ("428. CADDE", ["3.CD"])


def test_two_conflicting_types_are_not_guessed():
    assert match_street("AZERBAYCAN BULVARI", ["Azerbaycan Sokağı", "Azerbaycan Caddesi"]).tier == "none"


def test_all_spellings_of_one_street_are_returned():
    names = ["Karanfil Sokak", "Karanfil Sokağı", "Karanfil Caddesi"]
    assert set(match_street("KARANFİL SK.", names).osm_names) == set(names[:2])


def test_fuzzy_match_never_reaches_find_osm_edges():
    p = NeighborhoodPipeline("TEST")
    p.osm_street_edges = {"1800. Sokak": [(1, 2, {})]}
    assert p._find_osm_edges_with_tier("1800.CADDE")[1] == "fuzzy"
    assert p._find_osm_edges("1800.CADDE") == []


def test_area_descriptions():
    assert is_area_description("KÖYİÇİ MEVKİ") and is_area_description("KÜMEEVLERİ")
    assert not is_area_description("KÖPRÜ SOKAK") and not is_area_description("1240.SOKAK(5.SK)")
