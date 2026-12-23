"""
Zaman pencereli, kapasiteli sıra bulma (W1). OR-Tools yönlendirme modeli.

Amaç, tek ölçekte metredir:

    toplam mesafe (m) + LATENESS_PENALTY_M_PER_MIN x toplam gecikme (dk)

  * `Time` boyutu: geçiş = çıkılan sokağın hizmet süresi + seyir süresi; bekleme boşluktur (slack).
  * Pencere açılışı katıdır: araç erken gelirse bekler. Kapanış yumuşaktır; gerçek çizelge tek
    kamyonla çoğu yerde tutmaz, bu yüzden her gecikme ağır cezalanır ve ayrıca raporlanır.
  * İki yönlü sokağın iki yönü iki düğümdür, tam olarak biri seçilir.
  * Kapasite aşılıyorsa ve depo tanımlıysa boşaltma durakları modele girer.

Arama, sabit tohumlu ve sabit tur sayılı yinelemeli yerel aramadır: her tur rotayı bozar, OR-Tools
yerel en iyiye indirir. Süre sınırı yoktur, bu yüzden sonuç makine yüküne bağlı değildir.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Callable, Iterable, List, Optional, Sequence, Tuple

from ortools.constraint_solver import pywrapcp, routing_enums_pb2
from ortools.util import optional_boolean_pb2

LATENESS_PENALTY_M_PER_MIN = 6000.0
ROUNDS = 60
SEED = 20261222
NEVER_S = 10 ** 8  # yaklaşık üç yıl
ACCEPT_WORSE = 0.01
DEPOT_STOP = -1
DM = 10       # mesafe birimi: desimetre
TICK = 600    # zaman birimi: 0,1 saniye (bir dakikada 600)


@dataclass(frozen=True)
class Visit:
    entry: int
    exit: int
    reversible: bool
    service_min: float
    start_min: float
    end_min: float
    demand_kg: float


@dataclass(frozen=True)
class Plan:
    sequence: Tuple[int, ...]   # ziyaret indisleri ve DEPOT_STOP
    reverse: frozenset


def best_directions(visits: Sequence[Visit], sequence: Sequence[int], depot: Optional[int],
                    leg_m: Callable[[int, int], float]) -> frozenset:
    """Sabit sırada, iki yönlü sokakların toplam mesafeyi en aza indiren yönleri (kesin dinamik programlama)."""
    layers: List[List[Tuple[int, int, bool]]] = []
    for i in sequence:
        if i == DEPOT_STOP:
            layers.append([(depot, depot, False)])
        else:
            v = visits[i]
            layers.append([(v.entry, v.exit, False)] + ([(v.exit, v.entry, True)] if v.reversible else []))
    cost = [0.0] * len(layers[0])
    back: List[List[int]] = []
    for prev, cur in zip(layers, layers[1:]):
        new, choice = [], []
        for entry, _exit, _rev in cur:
            options = [cost[k] + leg_m(prev[k][1], entry) for k in range(len(prev))]
            k = min(range(len(options)), key=lambda q: (options[q], q))
            new.append(options[k])
            choice.append(k)
        cost = new
        back.append(choice)
    k = min(range(len(cost)), key=lambda q: (cost[q], q))
    picks = [k]
    for choice in reversed(back):
        picks.append(choice[picks[-1]])
    picks.reverse()
    return frozenset(i for i, layer, k in zip(sequence, layers, picks) if i != DEPOT_STOP and layer[k][2])


def solve(visits: Sequence[Visit], hint: Plan, depot: Optional[int], capacity_kg: float, speed_kmh: float,
          unload_min: float, leg_m: Callable[[int, int], float], rounds: Optional[int] = None) -> List[Plan]:
    """İlk ve son ziyaret sabittir. Farklı başlangıçlardan bulunan aday planları döndürür (boş olabilir)."""
    n = len(visits)
    if n <= 2:
        return []

    first, last = 0, n - 1
    nodes: List[Tuple[int, int, int, bool]] = []       # (ziyaret, giriş, çıkış, ters)
    of_visit: List[List[int]] = [[] for _ in range(n)]
    for i, v in enumerate(visits):
        if i in (first, last):
            variants = [i in hint.reverse]             # uçların yönü ipucundan; sonra kesin DP ile yeniden seçilir
        else:
            variants = [False, True] if v.reversible else [False]
        for rev in variants:
            of_visit[i].append(len(nodes))
            nodes.append((i, v.exit, v.entry, True) if rev else (i, v.entry, v.exit, False))

    total_demand = sum(v.demand_kg for v in visits)
    use_depot = depot is not None and total_demand > capacity_kg
    reload_nodes: List[int] = []
    if use_depot:
        for _ in range(2 * math.ceil(total_demand / capacity_kg)):  # sıradan doldurma en çok bu kadar sefer ister
            reload_nodes.append(len(nodes))
            nodes.append((DEPOT_STOP, depot, depot, False))

    size = len(nodes)
    service_t = [(unload_min if v == DEPOT_STOP else visits[v].service_min) * TICK for v, *_ in nodes]
    dist = [[0] * size for _ in range(size)]
    time = [[0] * size for _ in range(size)]
    for a in range(size):
        for b in range(size):
            if a != b and not (nodes[a][0] == nodes[b][0]):
                meters = leg_m(nodes[a][2], nodes[b][1])
                dist[a][b] = int(round(meters * DM))
                time[a][b] = int(math.ceil(service_t[a] + meters / 1000.0 / speed_kmh * 60.0 * TICK))

    manager = pywrapcp.RoutingIndexManager(size, 1, [of_visit[first][0]], [of_visit[last][0]])
    routing = pywrapcp.RoutingModel(manager)
    routing.SetArcCostEvaluatorOfAllVehicles(routing.RegisterTransitMatrix(dist))

    def index(node: int) -> int:
        if node == of_visit[first][0]:
            return routing.Start(0)
        if node == of_visit[last][0]:
            return routing.End(0)
        return manager.NodeToIndex(node)

    opens = [None if v == DEPOT_STOP else int(math.ceil(visits[v].start_min * TICK)) for v, *_ in nodes]
    # Ufuk: en geç açılış + en kötü geçişlerin toplamı. Hiçbir sıra bu süreyi aşamaz, model ufuk yüzünden çözümsüz kalmaz.
    horizon = max(t for t in opens if t is not None) + sum(max(row) for row in time) + TICK
    routing.AddDimension(routing.RegisterTransitMatrix(time), horizon, horizon, False, "Time")
    clock = routing.GetDimensionOrDie("Time")
    penalty = max(1, int(round(LATENESS_PENALTY_M_PER_MIN * DM / TICK)))
    for node, (v, *_rest) in enumerate(nodes):
        if v == DEPOT_STOP:
            continue
        clock.CumulVar(index(node)).SetMin(opens[node])
        clock.SetCumulVarSoftUpperBound(index(node), int(visits[v].end_min * TICK), penalty)
    clock.CumulVar(routing.Start(0)).SetValue(opens[of_visit[first][0]])

    for i in range(n):
        if i not in (first, last):
            routing.AddDisjunction([manager.NodeToIndex(k) for k in of_visit[i]], -1, 1)  # tam olarak biri
    if use_depot:
        unit = [0 if v == DEPOT_STOP else int(math.ceil(visits[v].demand_kg)) for v, *_ in nodes]
        cap = int(capacity_kg)
        demand = [-cap if v == DEPOT_STOP else u for (v, *_), u in zip(nodes, unit)]
        routing.AddDimension(routing.RegisterUnaryTransitVector(demand), cap, cap, True, "Load")
        load = routing.GetDimensionOrDie("Load")
        for node, (v, *_rest) in enumerate(nodes):
            if v != DEPOT_STOP and node != of_visit[last][0]:
                load.SlackVar(index(node)).SetValue(0)
        # Yük, düğüme varınca değil ayrılınca artar; son sokağın yükü de sığmalı.
        load.CumulVar(routing.End(0)).SetMax(cap - unit[of_visit[last][0]])
        for node in reload_nodes:
            routing.AddDisjunction([manager.NodeToIndex(node)], 0)

    params = search_parameters()
    routing.CloseModelWithParameters(params)

    def read(solution) -> List[int]:
        route, at = [], routing.Start(0)
        while not routing.IsEnd(at):
            route.append(manager.IndexToNode(at))
            at = solution.Value(routing.NextVar(at))
        return route[1:]

    def descend(route: Optional[List[int]]) -> Optional[Tuple[int, List[int]]]:
        """Verilen rotadan (None: en ucuz bağlantı kuralından) yerel en iyiye iner."""
        if route is None:
            found = routing.SolveWithParameters(params)
        else:
            start = routing.ReadAssignmentFromRoutes([[manager.NodeToIndex(k) for k in route]], True)
            found = routing.SolveFromAssignmentWithParameters(start, params) if start is not None else None
        return (found.ObjectiveValue(), read(found)) if found else None

    def refill(route: Iterable[int]) -> List[int]:
        """Boşaltma duraklarını kapasite kuralına göre yeniden yerleştirir; bozulan rota uygulanabilir kalır."""
        visits_only = [k for k in route if nodes[k][0] != DEPOT_STOP]
        if not use_depot:
            return visits_only
        out, spare, on_board = [], list(reload_nodes), visits[first].demand_kg
        for k in [*visits_only, of_visit[last][0]]:
            demand = visits[nodes[k][0]].demand_kg
            if on_board + demand > capacity_kg:
                out.append(spare.pop(0))
                on_board = 0.0
            on_board += demand
            out.append(k)
        return out[:-1]

    def nearest_route() -> List[int]:
        """Her adımda en yakın girişe gider. Kapasite varken OR-Tools'un kurucu kuralı üstel geri dönüşe girdiği için kullanılır."""
        left, at, route = set(range(n)) - {first, last}, of_visit[first][0], []
        while left:
            at = min((k for i in left for k in of_visit[i]), key=lambda k: (dist[at][k], k))
            left.discard(nodes[at][0])
            route.append(at)
        return refill(route)

    if use_depot and max(v.demand_kg for v in visits) > capacity_kg:
        return []  # tek sokağı kamyona sığmayan plan modellenemez; simülatör bunu uyarı olarak yazar
    middle = refill(next(k for k in of_visit[i] if nodes[k][3] == (i in hint.reverse)) for i in hint.sequence[1:-1] if i != DEPOT_STOP)
    starts = [r for r in (descend(middle), descend(nearest_route() if use_depot else None)) if r is not None]
    if not starts:
        return []
    best = current = min(starts)
    rng = random.Random(SEED)
    for _ in range(rounds_for(n) if rounds is None else rounds):
        candidate = descend(refill(_perturb(current[1], rng)))
        if candidate is None:
            continue
        # Az kötüleşme kabul edilir; arama tek bir yerel çukurda takılmaz.
        if candidate[0] <= current[0] * (1 + ACCEPT_WORSE):
            current = candidate
        best = min(best, candidate)

    def plan(route: List[int]) -> Plan:
        full = [of_visit[first][0], *route, of_visit[last][0]]
        return Plan(tuple(nodes[k][0] for k in full), frozenset(nodes[k][0] for k in full if nodes[k][3]))

    return [plan(route) for route in dict.fromkeys(tuple(r[1]) for r in [best, *starts])]


def search_parameters():
    """Yerel arama ayarı. Sonuç saate bağlı olmamalıdır.

    `lns_time_limit` adına rağmen her aday rotanın tamamlanmasını sınırlar ve varsayılanı 0,1 saniyedir: yüklü
    makinede takılan bir aday sessizce elenir, sonuç değişir. Bu yüzden hiç dolmayacak kadar uzun tutulur.
    `*_lns` hamleleri 221 çalıştırmanın hiçbirinde sonucu iyileştirmedi; süre kazanmak için kapalıdır.
    """
    params = pywrapcp.DefaultRoutingSearchParameters()
    params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    params.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GREEDY_DESCENT
    params.lns_time_limit.FromSeconds(NEVER_S)
    for move in params.local_search_operators.DESCRIPTOR.fields:
        if move.name.endswith("_lns"):
            setattr(params.local_search_operators, move.name, optional_boolean_pb2.BOOL_FALSE)
    return params


def rounds_for(visits: int) -> int:
    """40 ziyarete kadar 60 tur; sonra ziyaret sayısının karesiyle azalır, en az 6. Büyük rotada tek iniş dakikaya yaklaşır."""
    return max(6, min(ROUNDS, ROUNDS * 40 * 40 // (visits * visits)))


def _perturb(route: List[int], rng: random.Random) -> List[int]:
    """Rastgele bir bölümü başka yere taşır (or-3opt); sabit tohumla her koşuda aynı sıra."""
    out = list(route)
    for _ in range(rng.randint(1, 3)):
        if len(out) < 3:
            break
        length = rng.randint(1, max(1, min(8, len(out) // 2)))
        at = rng.randrange(len(out) - length + 1)
        block, rest = out[at:at + length], out[:at] + out[at + length:]
        to = rng.randrange(len(rest) + 1)
        out = rest[:to] + block + rest[to:]
    return out
