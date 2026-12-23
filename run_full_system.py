"""
Bütün sistemi baştan sona çalıştırır: 124 mahallenin haftası, denetim özeti ve harita arayüzü.

    python3 run_full_system.py                 kaldığı yerden sürer, güncel raporları yeniden çözmez
    python3 run_full_system.py --fresh         her şeyi yeniden çözer
"""

import argparse
import os
import sys

# Sayısal kitaplıklar her işçide çekirdek sayısı kadar iş parçacığı ve bellek ayırır; burada işe yaramaz.
# Tek iş parçacığı, işçi başına belleği yaklaşık 1,3 GB'den 0,4 GB'ye indirir. Sonucu değiştirmez.
for _name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_name, "1")

from src.benchmark import weekly
from src.benchmark.summary import build, print_summary
from src.visualization.build_unified_app import build_app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workers", type=int, default=weekly.MAX_WORKERS)
    parser.add_argument("--fresh", action="store_true")
    args = parser.parse_args()
    weekly.run(workers=args.workers, fresh=args.fresh)
    print_summary(build())
    print(f"\nArayüz: {build_app()} (çift tıklayarak açılır, internet gerekmez)")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
