from __future__ import annotations

import pytest

from resqval.domain import Category, Role
from resqval.festival import load_festival
from resqval.triage import ZoneRef, normalize, triage

ZONES = [ZoneRef(z.id, z.name, tuple(z.aliases)) for z in load_festival().zones]


def test_normalize_removes_accents_and_punctuation() -> None:
    assert normalize("¡Está INCONSCIENTE, junto al baño!") == " esta inconsciente junto al bano "


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ("Un chico se ha desmayado por el calor", Category.sanitaria),
        ("Hay una pelea con botellas", Category.seguridad),
        ("Sale humo de un generador", Category.incendio),
        ("Avalancha de gente en la valla, empujones", Category.aglomeracion),
        ("He perdido a mi hija de 6 años", Category.persona_perdida),
        ("Apagón en la zona de barras", Category.tecnica),
        ("Hola, ¿a qué hora toca el grupo?", Category.otra),
    ],
)
def test_category(text: str, category: Category) -> None:
    assert triage(text, ZONES).category == category


def test_life_threat_is_critical_and_needs_two_medics() -> None:
    result = triage("Persona inconsciente, no respira, frente del escenario", ZONES)
    assert result.life_threat is True
    assert result.severity == 4
    assert result.needs[Role.sanitario] == 2
    assert result.zone_id == "escenario_1"
    assert "riesgo vital" in result.explanation


def test_mixed_report_adds_needs_from_secondary_category() -> None:
    result = triage("Pelea en la pista, un chico herido sangrando", ZONES)
    assert result.needs.get(Role.seguridad, 0) >= 1
    assert result.needs.get(Role.sanitario, 0) >= 1


def test_intensifier_raises_severity_but_not_to_life_threat() -> None:
    base = triage("Un chico se ha caído", ZONES)
    worse = triage("Un niño se ha caído, es urgente", ZONES)
    assert worse.severity == base.severity + 1
    assert worse.life_threat is False


def test_burn_is_medical_not_fire() -> None:
    assert triage("Tiene una quemadura en la mano", ZONES).category == Category.sanitaria


def test_zone_detection_prefers_longest_match_and_aliases() -> None:
    assert triage("mareo en los aseos", ZONES).zone_id == "banos"
    assert triage("robo en la puerta principal", ZONES).zone_id == "puerta_principal"
    assert triage("algo raro por ahí", ZONES).zone_id is None


def test_keywords_match_word_starts_only() -> None:
    # «arma» no debe dispararse dentro de «farmacia».
    assert triage("¿Dónde está la farmacia?", ZONES).life_threat is False
