"""Herramienta de búsqueda web en tiempo real usando DuckDuckGo."""

from __future__ import annotations

import logging

from ddgs import DDGS
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


class WebSearchInput(BaseModel):
    query: str = Field(
        ...,
        description=(
            "Consulta de búsqueda web. Si es sobre un juego, incluye siempre el nombre del juego "
            "(ej: 'Elden Ring debilidades de Malenia' o 'Hollow Knight HowLongToBeat')."
        ),
    )
    max_results: int = Field(
        default=5,
        ge=1,
        le=8,
        description="Cantidad máxima de resultados a devolver (por defecto 5).",
    )


def search_web_tool(query: str, max_results: int = 5) -> str:
    """Realiza una búsqueda web utilizando DuckDuckGo."""
    logger.debug("Búsqueda web iniciada: '%s' (max=%d)", query, max_results)
    try:
        with DDGS() as search:
            results = list(search.text(query, max_results=max_results))
        if not results:
            logger.warning("Sin resultados para la búsqueda: '%s'", query)
            return "No se encontraron resultados relevantes en internet para esa búsqueda."

        logger.debug("Búsqueda completada: %d resultados para '%s'", len(results), query)
        formatted = []
        for r in results:
            formatted.append(
                f"Título: {r.get('title')}\n"
                f"Fuente: {r.get('href')}\n"
                f"Resumen: {r.get('body')}"
            )
        return "\n\n".join(formatted)
    except Exception as e:
        logger.error("Error en búsqueda web '%s': %s", query, e)
        return f"Error técnico al realizar la búsqueda web: {str(e)}"


def get_search_tools() -> list[StructuredTool]:
    """Devuelve la lista de herramientas de búsqueda web disponibles."""
    return [
        StructuredTool.from_function(
            func=search_web_tool,
            name="search_web",
            description=(
                "Busca información en internet sobre juegos, guías, builds, lore, duración "
                "(HowLongToBeat), ofertas (SteamDB/IsThereAnyDeal) o noticias. Incluye siempre "
                "el nombre del juego en la consulta."
            ),
            args_schema=WebSearchInput,
        )
    ]
