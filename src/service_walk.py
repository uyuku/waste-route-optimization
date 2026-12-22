"""
Bir sokağın tamamını kat eden hizmet turu.

Önceki sürüm sokağın en uzak iki düğümü arasındaki en kısa yolu "hizmet" sayıyordu. O yol
sokağın kollarını, bölünmüş yolun karşı şeridini ve kopuk parçaları atlıyor, kimi zaman
başka sokaklardan geçiyordu. Burada adı eşleşen her yol parçası en az bir kez geçilir:

  * İki yönlü parça bir kez geçilir (VARSAYIM: iki yaka tek geçişte toplanır).
  * Tek yönlü parça kendi yönünde geçilir; bölünmüş yolun iki şeridi ayrı ayrı hizmet alır.
  * Parçalar arası bağlantılar (dönüş, atlama) `connector_m` olarak ayrıca raporlanır.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Sequence, Set, Tuple

import networkx as nx

from src.road_network import Router

EXACT_LIMIT = 8  # Bu kadar zincire kadar en iyi sıra kesin (Held-Karp) bulunur.


@dataclass
class ServiceWalk:
    path: List[int]
    length_m: float
    street_m: float          # sokağın kendi parçalarının uzunluğu
    connector_m: float       # parçalar arası bağlantı
    reversible: bool         # tersine de aynı uzunlukta geçilebilir mi
    unreachable_street_m: float = 0.0
    chains: int = 1


@dataclass
class _Chain:
    nodes: List[int]
    length: float
    two_way: bool
    ends: Tuple[int, int] = field(init=False)

    def __post_init__(self):
        self.ends = (self.nodes[0], self.nodes[-1])


def _edge_length(g: nx.MultiDiGraph, u: int, v: int) -> float:
    data = g.get_edge_data(u, v)
    return min((float(d.get("length", math.inf)) for d in data.values()), default=math.inf) if data else math.inf


def _two_way(g: nx.MultiDiGraph, u: int, v: int) -> bool:
    return abs(_edge_length(g, u, v) - _edge_length(g, v, u)) < 0.5


def street_chains(g: nx.MultiDiGraph, edges: Sequence[Tuple[int, int]]) -> List[_Chain]:
    """Sokağın kenarlarını, dallanma noktaları arasında kesintisiz zincirlere toplar."""
    arcs: Set[Tuple[int, int]] = {(u, v) for u, v in edges if u != v}
    undirected = {(min(u, v), max(u, v)) for u, v in arcs if _two_way(g, u, v)}
    oneway = {(u, v) for u, v in arcs if (min(u, v), max(u, v)) not in undirected}

    chains: List[_Chain] = []
    nbrs: Dict[int, Set[int]] = {}
    for u, v in undirected:
        nbrs.setdefault(u, set()).add(v)
        nbrs.setdefault(v, set()).add(u)
    left = set(undirected)

    def walk(start: int, nxt: int) -> List[int]:
        nodes = [start, nxt]
        left.discard((min(start, nxt), max(start, nxt)))
        while len(nbrs[nodes[-1]]) == 2:
            cand = [w for w in sorted(nbrs[nodes[-1]]) if (min(nodes[-1], w), max(nodes[-1], w)) in left]
            if not cand:
                break
            left.discard((min(nodes[-1], cand[0]), max(nodes[-1], cand[0])))
            nodes.append(cand[0])
        return nodes

    for n in sorted(k for k, s in nbrs.items() if len(s) != 2):
        for w in sorted(nbrs[n]):
            if (min(n, w), max(n, w)) in left:
                chains.append(walk(n, w))
    while left:  # yalnızca kapalı halkalar kaldı
        u, v = min(left)
        chains.append(walk(u, v))

    outs: Dict[int, List[int]] = {}
    ins: Dict[int, List[int]] = {}
    for u, v in sorted(oneway):
        outs.setdefault(u, []).append(v)
        ins.setdefault(v, []).append(u)
    remaining = set(oneway)
    through = {n for n in outs if len(outs[n]) == 1 and len(ins.get(n, [])) == 1}

    def follow(u: int, v: int) -> List[int]:
        nodes = [u, v]
        remaining.discard((u, v))
        while nodes[-1] in through and (nodes[-1], outs[nodes[-1]][0]) in remaining:
            w = outs[nodes[-1]][0]
            remaining.discard((nodes[-1], w))
            nodes.append(w)
        return nodes

    directed: List[List[int]] = []
    for u, v in sorted(oneway):
        if u not in through and (u, v) in remaining:
            directed.append(follow(u, v))
    while remaining:
        directed.append(follow(*min(remaining)))

    def length(nodes: List[int]) -> float:
        return sum(_edge_length(g, a, b) for a, b in zip(nodes, nodes[1:]))

    result = [_Chain(n, length(n), True) for n in chains] + [_Chain(n, length(n), False) for n in directed]
    return sorted(result, key=lambda c: (-c.length, c.nodes[0], c.nodes[-1]))


def _order(states: List[Tuple[int, int, int]], n: int, cost) -> List[int]:
    """Her zinciri bir kez, seçilen yönde gezen en kısa sıra. states = (zincir, giriş, çıkış)."""
    m = len(states)
    conn = [[cost(states[i][2], states[j][1]) for j in range(m)] for i in range(m)]
    if n <= EXACT_LIMIT:
        best = {(1 << states[i][0], i): (0.0, -1) for i in range(m)}
        layer = dict(best)
        for _ in range(n - 1):
            nxt: Dict[Tuple[int, int], Tuple[float, int]] = {}
            for (mask, i), (c, _p) in sorted(layer.items()):
                for j in range(m):
                    bit = 1 << states[j][0]
                    if mask & bit:
                        continue
                    total = c + conn[i][j]
                    key = (mask | bit, j)
                    if key not in nxt or total < nxt[key][0] - 1e-9:
                        nxt[key] = (total, i)
            best.update(nxt)
            layer = nxt
        full = (1 << n) - 1
        end = min((i for i in range(m) if (full, i) in best), key=lambda i: (best[(full, i)][0], i))
        seq, mask = [end], full
        while best[(mask, seq[-1])][1] != -1:
            i = seq[-1]
            seq.append(best[(mask, i)][1])
            mask ^= 1 << states[i][0]
        return seq[::-1]

    def total(seq: List[int]) -> float:
        return sum(conn[a][b] for a, b in zip(seq, seq[1:]))

    def greedy(start: int) -> List[int]:
        seq, used = [start], {states[start][0]}
        while len(used) < n:
            j = min((j for j in range(m) if states[j][0] not in used), key=lambda j: (conn[seq[-1]][j], j))
            seq.append(j)
            used.add(states[j][0])
        return seq

    seq = min((greedy(s) for s in range(m)), key=lambda q: (total(q), q))
    improved = True
    while improved:  # tek zinciri başka yere (iki yönde) taşı
        improved = False
        base = total(seq)
        for i in range(n):
            chain = states[seq[i]][0]
            rest = seq[:i] + seq[i + 1:]
            for s in (k for k in range(m) if states[k][0] == chain):
                for at in range(n):
                    cand = rest[:at] + [s] + rest[at:]
                    if total(cand) < base - 1e-6:
                        seq, base, improved = cand, total(cand), True
                        break
                if improved:
                    break
            if improved:
                break
    return seq


def build_walk(g: nx.MultiDiGraph, router: Router, edges: Sequence[Tuple[int, int]]) -> ServiceWalk:
    """Verilen yönlü kenarların tümünü kapsayan tur. Ulaşılamayan parçalar ayrıca raporlanır, uydurulmaz."""
    chains = street_chains(g, edges)
    if not chains:
        raise ValueError("sokakta kenar yok")

    # Karşılıklı ulaşılabilen zincirler bir sınıf oluşturur; en uzun sınıf hizmet alır.
    # Çıkmaz tek yön gibi, gidilip dönülemeyen parçalar sınıf dışında kalır ve raporlanır.
    def mutual(a: _Chain, b: _Chain) -> bool:
        return math.isfinite(router.distance(a.ends[1], b.ends[0])) and math.isfinite(router.distance(b.ends[1], a.ends[0]))

    groups: List[List[_Chain]] = []
    for c in chains:
        home = next((g_ for g_ in groups if mutual(g_[0], c)), None)
        if home is None:
            groups.append([c])
        else:
            home.append(c)
    served = max(groups, key=lambda g_: sum(c.length for c in g_))
    dropped = sum(c.length for c in chains) - sum(c.length for c in served)

    states: List[Tuple[int, int, int]] = []
    oriented: List[List[int]] = []
    for i, c in enumerate(served):
        states.append((i, c.nodes[0], c.nodes[-1]))
        oriented.append(c.nodes)
        if c.two_way:
            states.append((i, c.nodes[-1], c.nodes[0]))
            oriented.append(c.nodes[::-1])
    seq = _order(states, len(served), router.distance)

    path, connector = list(oriented[seq[0]]), 0.0
    for a, b in zip(seq, seq[1:]):
        hop = router.path(states[a][2], states[b][1])
        if hop is None:
            raise ValueError("hizmet turu bağlantısı kurulamadı")
        connector += hop[1]
        path.extend(hop[0][1:])
        path.extend(oriented[b][1:])
    street = sum(c.length for c in served)
    return ServiceWalk(
        path=path, length_m=street + connector, street_m=street, connector_m=connector,
        reversible=len(path) > 1 and all(_two_way(g, a, b) for a, b in zip(path, path[1:])),
        unreachable_street_m=dropped, chains=len(served),
    )
