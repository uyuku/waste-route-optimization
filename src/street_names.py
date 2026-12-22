"""
Sokak adı eşleme (W4).

Ad, boşlukla ayrılmış bütün sözcükler (token) olarak karşılaştırılır; alt dize araması yoktur.
Sokak türü (cadde, sokak, bulvar...) ayrı bir alandır. Sonuç her zaman bir kademe taşır:

  exact   Ad sözcükleri ve tür aynı.
  alias   Takvimin parantez içinde verdiği öteki ad aynı, ya da fark yalnızca kısaltma
          ("Ş. MUSTAFA DOĞAN" = "Şehit Mustafa Doğan").
  fuzzy   Ad güçlü biçimde benzer ama aynı değil: tür farklı (CADDE / Sokak), yazım bitişik
          ya da bir-iki harf farklı. İnsan onayı gerektirir; matched_by_name sayılmaz.
  none    Aday yok. Sokak modele girmez, coverage.unmodeled listesine yazılır.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

STREET_TYPES = {
    "CD": "CADDESI", "CAD": "CADDESI", "CADDE": "CADDESI", "CADDESI": "CADDESI",
    "SK": "SOKAGI", "SOK": "SOKAGI", "SOKAK": "SOKAGI", "SOKAGI": "SOKAGI",
    "BLV": "BULVARI", "BULV": "BULVARI", "BUL": "BULVARI", "BL": "BULVARI",
    "BULVAR": "BULVARI", "BULVARI": "BULVARI",
    "YOL": "YOLU", "YOLU": "YOLU",
    "CIKMAZ": "CIKMAZI", "CIKMAZI": "CIKMAZI",
    "MEYDAN": "MEYDANI", "MEYDANI": "MEYDANI",
}

# Yalnızca harfleri tek tek kısaltılan, bu yüzden baş harf kuralının güvenle çözemeyeceği adlar.
FULL_ABBREVIATIONS = {("G", "M", "K"): ("GAZI", "MUSTAFA", "KEMAL")}

# Baş harfle değil, yerleşik kısaltmayla yazılan unvanlar.
TITLE_ABBREVIATIONS = {
    "SHT": "SEHIT", "DR": "DOKTOR", "PROF": "PROFESOR", "ORD": "ORDINARYUS", "GEN": "GENERAL",
    "OGR": "OGRETMEN", "AV": "AVUKAT", "MAR": "MARESAL",
}

# Takvimde sokak değil, yerleşim ya da nokta tarifi olan kayıtlar.
AREA_WORDS = {
    "MEVKI", "MEVKII", "SITESI", "LOJMANLARI", "KUMEEVLER", "KUMEEVLERI", "KOYICI", "IMARLI", "IMARSIZ",
    "SERPMELERI", "SERPMELER", "MAHALLESI", "MAH", "KOPRU", "EVLERI", "KEVLERI", "KUME",
}


def fold(text: str) -> str:
    """Türkçe harfleri ve şapkalı ünlüleri ASCII büyük harfe indirger."""
    s = str(text).replace("ı", "i").replace("İ", "i").replace("I", "i").lower()
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    return s.upper()


def tokenize(text: str) -> List[str]:
    """Harf ve rakam öbekleri. '1418.SOKAK' -> ['1418', 'SOKAK'], 'ATAÇ1' -> ['ATAC', '1']."""
    return re.findall(r"[A-Z]+|[0-9]+", fold(text))


@dataclass(frozen=True)
class StreetName:
    base: Tuple[str, ...]
    kind: Optional[str]

    @property
    def digits(self) -> Tuple[str, ...]:
        return tuple(t for t in self.base if t.isdigit())

    @property
    def joined(self) -> str:
        return "".join(self.base)


def parse(text: str) -> StreetName:
    """Tür, addaki SON tür sözcüğüdür: 'ESKİ YOL SOKAK' bir sokaktır, yol değil."""
    tokens = tokenize(text)
    at = next((i for i in range(len(tokens) - 1, -1, -1) if tokens[i] in STREET_TYPES), None)
    if at is None:
        return StreetName(tuple(tokens), None)
    return StreetName(tuple(tokens[:at] + tokens[at + 1:]), STREET_TYPES[tokens[at]])


def split_csv_name(csv_name: str) -> Tuple[str, List[str]]:
    """'1418.SOKAK(449.SK)' -> ('1418.SOKAK', ['449.SK'])"""
    raw = str(csv_name)
    return re.sub(r"\(.*?\)", " ", raw).strip(), [p.strip() for p in re.findall(r"\((.*?)\)", raw) if p.strip()]


def is_area_description(csv_name: str) -> bool:
    """Kayıt bir sokağı değil bir yerleşimi ya da noktayı tarif ediyorsa True."""
    main, _ = split_csv_name(csv_name)
    name = parse(main)
    return name.kind is None and any(t in AREA_WORDS for t in tokenize(csv_name))


def _expand(base: Tuple[str, ...]) -> Tuple[str, ...]:
    for short, full in FULL_ABBREVIATIONS.items():
        if base[: len(short)] == short:
            base = full + base[len(short):]
    return tuple(TITLE_ABBREVIATIONS.get(t, t) for t in base)


def _same_with_abbreviations(a: Tuple[str, ...], b: Tuple[str, ...]) -> bool:
    """Sözcük sayısı eşit; her sözcük aynı ya da biri ötekinin baş harfi. En az bir uzun sözcük birebir aynı."""
    a, b = _expand(a), _expand(b)
    if len(a) != len(b):
        return False
    anchor = False
    for x, y in zip(a, b):
        if x == y:
            anchor = anchor or (len(x) >= 4 and not x.isdigit())
        elif x.isdigit() or y.isdigit() or not (
            (len(x) == 1 and y.startswith(x)) or (len(y) == 1 and x.startswith(y))
        ):
            return False
    return anchor


def edit_distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[-1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _typo_limit(length: int) -> int:
    """Kısa adlarda tek harf farkı başka bir sokak demektir (NİMET / NİYET); bu yüzden 8 harften önce tolerans yok."""
    return 0 if length < 8 else (1 if length < 14 else 2)


@dataclass(frozen=True)
class Match:
    tier: str
    rule: str
    osm_names: Tuple[str, ...] = ()


NO_MATCH = Match("none", "no_candidate")


def _fuzzy(main: StreetName, parsed: Dict[str, StreetName]) -> Match:
    same = [n for n, p in parsed.items() if p.base == main.base]
    kinds = {parsed[n].kind for n in same}
    if same:
        # Aynı ad, farklı tür. Birden çok farklı tür varsa hangisi olduğu bilinemez.
        if len(kinds) > 1:
            return Match("none", "ambiguous_street_type")
        rule = "street_type_missing" if main.kind is None or None in kinds else "street_type_differs"
        return Match("fuzzy", rule, tuple(same))
    pool = {n: p for n, p in parsed.items() if p.kind == main.kind and p.digits == main.digits}
    joined = [n for n, p in pool.items() if p.joined == main.joined]
    if joined:
        return Match("fuzzy", "spacing_differs", tuple(joined))
    limit = _typo_limit(len(main.joined))
    if limit:
        scored = sorted((edit_distance(main.joined, p.joined), p.joined, n) for n, p in pool.items())
        near = [s for s in scored if s[0] <= limit]
        if near and len({s[1] for s in near if s[0] == near[0][0]}) == 1:
            return Match("fuzzy", "spelling_differs", tuple(s[2] for s in near if s[1] == near[0][1]))
    return NO_MATCH


def match_street(csv_name: str, osm_names: Iterable[str]) -> Match:
    """Takvim adını OSM adlarıyla eşler. Aynı sokağın farklı yazımları birlikte döner."""
    parsed = {n: parse(n) for n in osm_names}
    main_text, alias_texts = split_csv_name(csv_name)
    main = parse(main_text)
    if not main.base:
        return NO_MATCH
    exact = tuple(n for n, p in parsed.items() if p.base == main.base and p.kind == main.kind)
    if exact:
        return Match("exact", "same_name", exact)
    for text in alias_texts:
        alias = parse(text)
        hits = tuple(n for n, p in parsed.items() if alias.base and p.base == alias.base and p.kind == alias.kind)
        if hits:
            return Match("alias", "alternate_name_in_schedule", hits)
    short = tuple(n for n, p in parsed.items() if p.kind == main.kind and _same_with_abbreviations(main.base, p.base))
    if short and len({_expand(parsed[n].base)[-1] for n in short}) == 1:
        return Match("alias", "abbreviation", short)
    return _fuzzy(main, parsed)
