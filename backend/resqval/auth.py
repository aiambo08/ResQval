"""Operadores de la sala y sesiones (cookie HttpOnly, token guardado solo como hash)."""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
from dataclasses import dataclass

from resqval.config import Settings
from resqval.domain import DomainError, OperatorRole

log = logging.getLogger("resqval.auth")

COOKIE_NAME = "resqval_session"
MIN_TOKEN_LENGTH = 12


SALA = "sala"
STAFF = "personal"
CITIZEN = "ciudadano"


@dataclass(frozen=True)
class Operator:
    """Autor de un comando. En la sala, un operador; por Telegram, personal o ciudadano.

    El servicio limita lo que puede hacer cada tipo: el personal solo responde a sus propias
    tareas y un ciudadano solo amplía o ubica sus propios avisos.
    """

    id: str
    name: str
    role: OperatorRole
    token: str = ""
    kind: str = SALA
    actor_id: int | None = None
    chat_id: int | None = None

    @property
    def is_director(self) -> bool:
        return self.kind == SALA and self.role == OperatorRole.director


def staff_operator(actor_id: int, name: str, chat_id: int) -> Operator:
    return Operator(
        f"tg-actor-{actor_id}",
        f"{name} (Telegram)",
        OperatorRole.operador,
        "",
        STAFF,
        actor_id,
        chat_id,
    )


def citizen_operator(chat_id: int, name: str) -> Operator:
    label = f"{name} (ciudadano, Telegram)" if name else "Ciudadano (Telegram)"
    return Operator(f"tg-chat-{chat_id}", label, OperatorRole.operador, "", CITIZEN, None, chat_id)


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "operador"


def parse_operators(settings: Settings) -> list[Operator]:
    """Lee los operadores de la configuración. Falla con un mensaje claro si es inválida."""
    operators: list[Operator] = []
    for raw in re.split(r"[;\n]", settings.operators):
        entry = raw.strip()
        if not entry:
            continue
        parts = entry.split(":")
        if len(parts) != 3:
            raise ValueError("RESQVAL_OPERATORS: cada entrada debe ser «Nombre:rol:token».")
        name, role, token = (p.strip() for p in parts)
        if role not in OperatorRole.__members__:
            raise ValueError(f"RESQVAL_OPERATORS: rol desconocido «{role}» (operador | director).")
        operators.append(Operator(_slug(name), name, OperatorRole(role), token))
    if settings.operator_token:
        operators.append(
            Operator("operador", "Operador", OperatorRole.director, settings.operator_token)
        )
    if not operators:
        if settings.env == "production":
            raise ValueError("Falta RESQVAL_OPERATORS o RESQVAL_OPERATOR_TOKEN en producción.")
        token = secrets.token_urlsafe(18)
        log.warning("Sin operadores configurados. Token temporal de desarrollo: %s", token)
        operators.append(Operator("operador", "Operador", OperatorRole.director, token))
    for op in operators:
        if len(op.token) < MIN_TOKEN_LENGTH:
            raise ValueError(f"El token de «{op.name}» debe tener al menos 12 caracteres.")
    if len({op.token for op in operators}) != len(operators):
        raise ValueError("Cada operador necesita un token distinto.")
    if len({op.id for op in operators}) != len(operators):
        raise ValueError("Hay dos operadores con el mismo nombre.")
    return operators


def find_operator(operators: list[Operator], token: str) -> Operator | None:
    """Comparación en tiempo constante contra todos los tokens."""
    found = None
    for op in operators:
        if hmac.compare_digest(op.token.encode(), token.encode()):
            found = op
    return found


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def invalid_credentials() -> DomainError:
    return DomainError("invalid_credentials", "Credencial no válida.", 401)
