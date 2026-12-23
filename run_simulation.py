"""
Tek mahallenin bir gününü çözer; output/<mahalle>_day_report.json ve output/<mahalle>_map.html yazar.

    python3 run_simulation.py --mahalle KIZILAY --day Salı --shift Gece
    python3 run_simulation.py --mahalle BİRLİK --depot-node 123456 --truck-capacity-kg 14000
"""

import argparse
import logging
import sys

from src.assumptions import DEPOT_LATLON, is_assumed
from src.simulation.neighborhood_pipeline import NeighborhoodPipeline, print_summary


def run(mahalle: str, day: str = "Pazartesi", shift: str | None = None, depot_node: int | None = None, truck_capacity_kg: float | None = None):
    depot = {"depot_node": depot_node} if depot_node else {"depot_latlon": DEPOT_LATLON, "depot_is_assumed": is_assumed("depot")}
    p = NeighborhoodPipeline(mahalle, day=day, shift=shift, truck_capacity_kg=truck_capacity_kg, **depot)
    report, audit = p.run_full_cycle()
    print_summary(report, audit)
    print(f"  Rapor: {p.output_json_path}\n  Harita: {p.output_html_path}")
    return report, audit


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mahalle", default="KIZILAY")
    parser.add_argument("--day", default="Pazartesi")
    parser.add_argument("--shift", choices=["Gece", "Gündüz"], help="verilmezse satır sayısı çok olan vardiya")
    parser.add_argument("--depot-node", type=int, help="gerçek deponun OSM düğümü; verilmezse konum ASSUMED")
    parser.add_argument("--truck-capacity-kg", type=float, help="gerçek kapasite; verilmezse 20000 kg ASSUMED")
    args = parser.parse_args()
    run(args.mahalle, args.day, args.shift, args.depot_node, args.truck_capacity_kg)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.WARNING)
    main()
