"""Triaje inicial por reglas: determinista, explicable y sin coste.

Propone categoría, gravedad, riesgo vital, necesidades y zona a partir del texto del aviso.
Es una sugerencia: el operador puede corregir cualquier campo. Las palabras clave se comparan
sin tildes ni mayúsculas y por inicio de palabra («sangr» encaja con «sangrando»).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field

from resqval.domain import DEFAULT_NEEDS, Category, Role, Severity

LIFE_THREAT = (
    "no respira",
    "no reacciona",
    "inconsciente",
    "parada cardi",
    "infarto",
    "convulsi",
    "hemorragia",
    "sangra mucho",
    "mucha sangre",
    "apunal",
    "acuchill",
    "navaja",
    "pistola",
    "arma",
    "asfixi",
    "atragant",
    "sobredosis",
    "coma etilico",
    "aplastad",
    "avalancha",
)

KEYWORDS: dict[Category, tuple[str, ...]] = {
    Category.incendio: ("fuego", "incendio", "humo", "llamas", "arde", "ardiendo", "explosi"),
    Category.sanitaria: (
        "herid",
        "sangr",
        "desmay",
        "mare",
        "inconsciente",
        "no respira",
        "no reacciona",
        "infarto",
        "parada cardi",
        "convulsi",
        "golpe",
        "caido",
        "caida",
        "se ha caido",
        "dolor",
        "fractura",
        "roto",
        "quemadura",
        "intoxica",
        "coma etilico",
        "borrach",
        "sobredosis",
        "ansiedad",
        "panico",
        "alergi",
        "vomit",
        "golpe de calor",
        "deshidrat",
        "embarazada",
        "asfixi",
        "atragant",
        "medico",
        "ambulancia",
        "hemorragia",
    ),
    Category.seguridad: (
        "pelea",
        "peleando",
        "agresi",
        "agredi",
        "robo",
        "robado",
        "hurto",
        "amenaz",
        "acoso",
        "tocamiento",
        "droga",
        "sospechos",
        "punetazo",
        "apunal",
        "acuchill",
        "navaja",
        "pistola",
        "arma",
        "violen",
    ),
    Category.aglomeracion: (
        "aglomeraci",
        "avalancha",
        "empuj",
        "aplastad",
        "mucha gente",
        "demasiada gente",
        "no se puede pasar",
        "tapon",
        "colapso",
        "embudo",
        "estampida",
    ),
    Category.persona_perdida: (
        "perdid",
        "desaparecid",
        "no encuentro",
        "no encontramos",
        "busco a",
        "extraviad",
    ),
    Category.tecnica: (
        "apagon",
        "sin luz",
        "electric",
        "cable",
        "valla",
        "estructura",
        "generador",
        "fuga",
        "inundad",
        "atasc",
        "sonido",
        "pantalla",
    ),
}

# Desempate cuando dos categorías tienen las mismas coincidencias: la más peligrosa primero.
PRECEDENCE = (
    Category.incendio,
    Category.sanitaria,
    Category.seguridad,
    Category.aglomeracion,
    Category.persona_perdida,
    Category.tecnica,
)

BASE_SEVERITY: dict[Category, int] = {
    Category.incendio: Severity.HIGH,
    Category.aglomeracion: Severity.HIGH,
    Category.sanitaria: Severity.MEDIUM,
    Category.seguridad: Severity.MEDIUM,
    Category.persona_perdida: Severity.MEDIUM,
    Category.tecnica: Severity.LOW,
    Category.otra: Severity.LOW,
}

INTENSIFIERS = (
    "grave",
    "urgente",
    "rapido",
    "muchos",
    "varios",
    "varias",
    "heridos",
    "nino",
    "nina",
    "menor",
    "bebe",
    "embarazada",
    "anciano",
    "anciana",
)


@dataclass(frozen=True)
class QuickReport:
    """Aviso de un toque: en la sala y en los botones del bot. El texto pasa por el triaje."""

    key: str
    label: str
    text: str


QUICK_REPORTS = (
    QuickReport("inconsciente", "🆘 Inconsciente", "Persona inconsciente, no reacciona"),
    QuickReport("herido", "🩹 Herido o malestar", "Persona herida o con malestar"),
    QuickReport("pelea", "👊 Pelea o agresión", "Pelea o agresión"),
    QuickReport("fuego", "🔥 Fuego o humo", "Fuego o humo"),
    QuickReport("aglomeracion", "👥 Aglomeración", "Aglomeración: demasiada gente y empujones"),
    QuickReport("perdida", "🔎 Persona perdida", "Persona perdida"),
    QuickReport("averia", "🔧 Avería o peligro", "Avería: valla, cable o estructura en mal estado"),
)

SEVERITY_LABELS = {1: "baja", 2: "media", 3: "alta", 4: "crítica"}


@dataclass(frozen=True)
class ZoneRef:
    id: str
    name: str
    aliases: tuple[str, ...] = ()


@dataclass
class TriageResult:
    category: Category
    severity: int
    life_threat: bool
    needs: dict[Role, int]
    zone_id: str | None
    matches: list[str] = field(default_factory=list)
    explanation: str = ""


def normalize(text: str) -> str:
    """Minúsculas, sin tildes, solo letras/números separados por un espacio, con bordes."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " " + " ".join(re.sub(r"[^a-z0-9]+", " ", plain).split()) + " "


def _found(text: str, keywords: Iterable[str]) -> list[str]:
    return [k for k in keywords if " " + normalize(k).strip() in text]


def detect_zone(text: str, zones: Iterable[ZoneRef]) -> tuple[str | None, str]:
    """Devuelve (id, término encontrado) de la zona mencionada con el término más largo."""
    norm = normalize(text)
    best: tuple[int, str | None, str] = (0, None, "")
    for zone in zones:
        for term in (zone.name, zone.id.replace("_", " "), *zone.aliases):
            key = normalize(term).strip()
            if key and f" {key} " in norm and len(key) > best[0]:
                best = (len(key), zone.id, term)
    return best[1], best[2]


def triage(text: str, zones: Iterable[ZoneRef] = ()) -> TriageResult:
    norm = normalize(text)
    hits = {cat: _found(norm, words) for cat, words in KEYWORDS.items()}
    scored = [(len(hits[cat]), -PRECEDENCE.index(cat), cat) for cat in PRECEDENCE if hits[cat]]
    category = max(scored)[2] if scored else Category.otra

    life = _found(norm, LIFE_THREAT)
    severity = BASE_SEVERITY[category]
    intensifiers = _found(norm, INTENSIFIERS)
    if intensifiers:
        severity = min(Severity.CRITICAL, severity + 1)
    if life:
        severity = Severity.CRITICAL

    needs: dict[Role, int] = dict(DEFAULT_NEEDS[category])
    for other in PRECEDENCE:
        if other != category and hits[other]:
            for role, count in DEFAULT_NEEDS[other].items():
                needs[role] = max(needs.get(role, 0), count)
    if life and (category == Category.sanitaria or hits[Category.sanitaria]):
        needs[Role.sanitario] = max(needs.get(Role.sanitario, 0), 2)

    zone_id, zone_term = detect_zone(text, zones)

    parts = []
    if hits.get(category):
        parts.append(f"categoría {category.value} por «{', '.join(hits[category])}»")
    else:
        parts.append("sin palabras clave reconocidas: categoría «otra»")
    if life:
        parts.append(f"riesgo vital por «{', '.join(life)}»")
    elif intensifiers:
        parts.append(f"gravedad aumentada por «{', '.join(intensifiers)}»")
    parts.append(f"gravedad {SEVERITY_LABELS[severity]}")
    if zone_id:
        parts.append(f"zona detectada por «{zone_term}»")
    explanation = "; ".join(parts).capitalize() + "."

    matches = sorted({m for found in hits.values() for m in found} | set(life))
    return TriageResult(category, severity, bool(life), needs, zone_id, matches, explanation)
