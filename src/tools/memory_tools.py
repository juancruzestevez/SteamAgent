"""
Herramientas de memoria por juego para SteamAgent (Tool Calling nativo).

- ``update_game_journal``: registra en el acto hitos, progreso, build u objetivos
  en el Diario de Partida del juego actual (0 llamadas LLM extra).
- ``recall_game_memory``: recupera recuerdos antiguos del mismo juego usando
  SQLite FTS5 BM25 bajo demanda (0 tokens cuando no se necesita).
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from src.memory.game_memory import GENERAL_GAME_KEY, GameMemoryStore

logger = logging.getLogger(__name__)


class UpdateGameJournalInput(BaseModel):
    progress: str | None = Field(
        default=None,
        description="Zona, capítulo, nivel o jefe actual del jugador (ej: 'Caelid, nivel 68').",
    )
    build_style: str | None = Field(
        default=None,
        description="Build, equipamiento o estilo de juego (ej: 'Destreza/Sangrado, sin invocaciones').",
    )
    summary: str | None = Field(
        default=None,
        description="Resumen muy breve del estado general de la partida.",
    )
    add_goals: list[str] = Field(
        default_factory=list,
        description="Nuevos objetivos o tareas que el jugador quiere hacer en este juego.",
    )
    complete_goals: list[str] = Field(
        default_factory=list,
        description="Objetivos, misiones o jefes que el jugador acaba de completar o derrotar.",
    )
    add_notes: list[str] = Field(
        default_factory=list,
        description="Notas o preferencias importantes para recordar en futuras sesiones.",
    )


class RecallGameMemoryInput(BaseModel):
    query: str = Field(
        ...,
        description="Palabras clave de lo que el usuario quiere recordar de conversaciones pasadas en este juego.",
    )
    limit: int = Field(
        default=4,
        ge=1,
        le=8,
        description="Cantidad máxima de recuerdos relevantes a devolver.",
    )


def get_memory_tools(
    store: GameMemoryStore,
    get_active_game_key: Callable[[], str],
    *,
    on_journal_updated: Callable[[str], None] | None = None,
) -> list[StructuredTool]:
    """Construye las herramientas de Diario y búsqueda episódica ligadas a ``store``."""

    def _update_journal(
        progress: str | None = None,
        build_style: str | None = None,
        summary: str | None = None,
        add_goals: list[str] | None = None,
        complete_goals: list[str] | None = None,
        add_notes: list[str] | None = None,
    ) -> str:
        game_key = get_active_game_key() or GENERAL_GAME_KEY
        updated = store.update_game_profile(
            game_key,
            summary=summary,
            progress=progress,
            build_style=build_style,
            add_goals=add_goals or None,
            complete_goals=complete_goals or None,
            add_notes=add_notes or None,
        )
        if updated is None:
            return f"No se encontró un diario activo para '{game_key}'."

        if on_journal_updated:
            try:
                on_journal_updated(game_key)
            except Exception as exc:
                logger.debug("Error en callback on_journal_updated: %s", exc)

        logger.info("Diario actualizado vía tool para '%s'", game_key)
        return (
            f"Diario actualizado para '{updated['display_name']}'. "
            f"Objetivos pendientes: {len(updated['active_goals'])}, "
            f"hitos completados: {len(updated['completed'])}."
        )

    def _recall_memory(query: str, limit: int = 4) -> str:
        game_key = get_active_game_key() or GENERAL_GAME_KEY
        matches = store.search_episodic_memory(game_key, query, limit=limit)
        if not matches:
            return f"No se encontraron recuerdos previos sobre '{query}' en este juego."

        lines = [f"Recuerdos encontrados en este juego para '{query}':"]
        for m in matches:
            who = "Jugador" if m["role"] == "user" else "SteamAgent"
            snippet = str(m["content"]).replace("\n", " ").strip()
            if len(snippet) > 320:
                snippet = snippet[:320] + "..."
            entry = f"- [{who}] {snippet}"
            paired = str(m.get("paired_reply") or "").replace("\n", " ").strip()
            if paired:
                if len(paired) > 320:
                    paired = paired[:320] + "..."
                entry += f" -> [SteamAgent] {paired}"
            lines.append(entry)
        return "\n".join(lines)

    return [
        StructuredTool.from_function(
            func=_update_journal,
            name="update_game_journal",
            description=(
                "Guarda o actualiza el progreso, build, objetivos pendientes, jefes/misiones "
                "completados o notas importantes del juego actual en el Diario de Partida. "
                "Úsala solo cuando el jugador mencione un avance real, un objetivo nuevo o pida recordar algo."
            ),
            args_schema=UpdateGameJournalInput,
        ),
        StructuredTool.from_function(
            func=_recall_memory,
            name="recall_game_memory",
            description=(
                "Busca en conversaciones pasadas de este juego usando búsqueda rápida local (FTS5). "
                "Úsala cuando el usuario haga referencia a algo hablado en sesiones anteriores "
                "('¿qué arma me recomendaste el otro día?', '¿qué habíamos dicho de este NPC?')."
            ),
            args_schema=RecallGameMemoryInput,
        ),
    ]
