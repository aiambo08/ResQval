"""Búsqueda de recintos en OpenStreetMap (Nominatim) y descarga de su contorno (Overpass).

Solo se usa cuando dirección lo pide desde la sala. A esos servicios se les envía el nombre
buscado y el área, nada del evento. Son gratuitos y compartidos: una consulta por acción.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx2
from pydantic import BaseModel

from resqval.domain import DomainError

log = logging.getLogger("resqval.osm")

NOMINATIM = "https://nominatim.openstreetmap.org/search"
OVERPASS = "https://overpass-api.de/api/interpreter"
OSM_API = "https://api.openstreetmap.org/api/0.6/map.json"
USER_AGENT = "venue-import/1.0"
TIMEOUT = httpx2.Timeout(20.0)


class OsmPlace(BaseModel):
    osm_type: str
    osm_id: int
    name: str
    where: str
    # sur, norte, oeste, este
    bounds: tuple[float, float, float, float]


def _unavailable(exc: object) -> DomainError:
    log.warning("OpenStreetMap no disponible: %s", exc)
    return DomainError(
        "osm_unavailable",
        "OpenStreetMap no responde ahora mismo. Inténtalo en un minuto o sube un fichero.",
        503,
    )


def _client(transport: httpx2.AsyncBaseTransport | None) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(
        timeout=TIMEOUT, transport=transport, headers={"User-Agent": USER_AGENT}
    )


async def search(query: str, transport: httpx2.AsyncBaseTransport | None = None) -> list[OsmPlace]:
    params = {"q": query, "format": "jsonv2", "limit": "10", "accept-language": "es"}
    async with _client(transport) as http:
        try:
            response = await http.get(NOMINATIM, params=params)
            response.raise_for_status()
            rows = response.json()
        except (httpx2.HTTPError, ValueError) as exc:
            raise _unavailable(exc) from None
    places = []
    for row in rows if isinstance(rows, list) else []:
        try:
            if row["osm_type"] not in ("way", "relation"):
                continue
            south, north, west, east = (float(v) for v in row["boundingbox"])
            # Un estadio cabe de sobra en 2 km; lo demás son barrios o ciudades.
            if north - south > 0.02 or east - west > 0.03:
                continue
            display = str(row.get("display_name") or "")
            places.append(
                OsmPlace(
                    osm_type=row["osm_type"],
                    osm_id=int(row["osm_id"]),
                    name=str(row.get("name") or display.split(",")[0]),
                    where=display,
                    bounds=(south, north, west, east),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return places


async def fetch_elements(
    bounds: tuple[float, float, float, float],
    transport: httpx2.AsyncBaseTransport | None = None,
) -> list[dict[str, Any]]:
    """Todo lo cartografiado en el área. Overpass primero; si está saturado, la API de OSM."""
    south, north, west, east = bounds
    if not (0 <= north - south <= 0.02 and 0 <= east - west <= 0.03):
        raise DomainError("invalid_venue", "El área pedida es demasiado grande.")
    query = f"[out:json][timeout:15];nwr({south},{west},{north},{east});out geom;"
    async with _client(transport) as http:
        error: object = None
        for attempt in (
            lambda: http.post(OVERPASS, data={"data": query}),
            lambda: http.get(OSM_API, params={"bbox": f"{west},{south},{east},{north}"}),
        ):
            try:
                response = await attempt()
                response.raise_for_status()
                elements = response.json()["elements"]
                if isinstance(elements, list) and elements:
                    return elements
                error = "respuesta vacía"
            except (httpx2.HTTPError, ValueError, KeyError, TypeError) as exc:
                error = exc
    raise _unavailable(error)
