"""
Compresor asíncrono del Diario de Partida para optimizar tokens y contexto.

Consolida lotes de mensajes nuevos (cada ``N`` intercambios, por defecto 8)
en una sola llamada LLM corta en segundo plano (0% GPU/VRAM local, 0 latencia
añadida a la voz) y fusiona el resultado JSON en ``GameMemoryStore``.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Callable
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from src.memory.game_memory import GENERAL_GAME_KEY, GameMemoryStore

logger = logging.getLogger(__name__)

_JSON_BLOCK_RE = re.compile(r"\{[\s\S]*\}")


class JournalUpdatePatch(BaseModel):
    """Esquema estructurado que devuelve el compresor de diario."""

    summary: str | None = Field(default=None)
    progress: str | None = Field(default=None)
    build_style: str | None = Field(default=None)
    add_goals: list[str] = Field(default_factory=list)
    complete_goals: list[str] = Field(default_factory=list)
    add_notes: list[str] = Field(default_factory=list)


def _extract_json_patch(raw_text: str) -> JournalUpdatePatch | None:
    """Extrae y valida el JSON de actualización desde la respuesta del LLM."""
    text = (raw_text or "").strip()
    if not text:
        return None
    match = _JSON_BLOCK_RE.search(text)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
        if not isinstance(data, dict):
            return None
        return JournalUpdatePatch.model_validate(data)
    except Exception as e:
        logger.debug("No se pudo parsear JSON del compresor de diario: %s", e)
        return None


class GameJournalCompactor:
    """Gestiona la consolidación periódica y en background del Diario de Partida."""

    def __init__(
        self,
        store: GameMemoryStore,
        *,
        summarize_every: int = 8,
        on_updated: Callable[[str], None] | None = None,
    ) -> None:
        self.store = store
        self.summarize_every = max(2, int(summarize_every))
        self._on_updated = on_updated
        self._in_flight: set[str] = set()
        self._guard = threading.Lock()

    def maybe_schedule(
        self,
        game_key: str,
        llm: Any,
        provider: str = "custom",
    ) -> bool:
        """Lanza la compresión en un hilo daemon si ``unsummarized_count`` alcanzó el umbral."""
        if not game_key or game_key == GENERAL_GAME_KEY or llm is None:
            return False

        profile = self.store.get_game_profile(game_key)
        if not profile or profile["unsummarized_count"] < self.summarize_every:
            return False

        with self._guard:
            if game_key in self._in_flight:
                return False
            self._in_flight.add(game_key)

        def _worker() -> None:
            try:
                self.compact_now(game_key, llm, provider=provider)
            finally:
                with self._guard:
                    self._in_flight.discard(game_key)

        threading.Thread(
            target=_worker, name=f"journal-compact-{game_key}", daemon=True
        ).start()
        return True

    def compact_now(
        self,
        game_key: str,
        llm: Any,
        *,
        provider: str = "custom",
    ) -> bool:
        """Ejecuta la consolidación síncrona de los mensajes pendientes en el Diario."""
        profile = self.store.get_game_profile(game_key)
        if not profile:
            return False

        pending = self.store.get_unsummarized_messages(game_key)
        if not pending:
            return False

        last_msg_id = int(pending[-1]["id"])
        transcript_lines = []
        for msg in pending[-24:]:
            who = "Jugador" if msg["role"] == "user" else "Agente"
            snippet = str(msg["content"]).replace("\n", " ").strip()
            if len(snippet) > 320:
                snippet = snippet[:320] + "..."
            transcript_lines.append(f"{who}: {snippet}")

        current_state = {
            "summary": profile["summary"],
            "progress": profile["progress"],
            "build_style": profile["build_style"],
            "active_goals": profile["active_goals"],
            "completed": profile["completed"][-8:],
            "notes": profile["notes"][-6:],
        }

        sys_prompt = (
            "Eres un compresor de diario de videojuegos. Devuelve SOLO un objeto JSON válido "
            "(sin texto extra ni explicaciones) para actualizar la ficha compacta del jugador.\n"
            "Campos permitidos:\n"
            '- "summary": string breve (máx 180 chars) resumiendo la partida hasta ahora, o null si no cambia.\n'
            '- "progress": string corto (zona, capítulo, nivel o jefe actual), o null si no hay dato nuevo.\n'
            '- "build_style": string corto (build, armas, estilo de juego), o null si no cambia.\n'
            '- "add_goals": lista de objetivos NUEVOS concretos mencionados por el jugador.\n'
            '- "complete_goals": lista de objetivos o jefes que el jugador ya completó/venció.\n'
            '- "add_notes": lista breve de preferencias o datos útiles a recordar.\n'
            "No inventes datos. Si no hay novedades en un campo, usa null o []."
        )
        user_prompt = (
            f"Juego: {profile['display_name']}\n"
            f"Ficha actual: {json.dumps(current_state, ensure_ascii=False)}\n\n"
            "Conversación reciente a consolidar:\n"
            + "\n".join(transcript_lines)
        )

        target_llm = llm
        if hasattr(llm, "bind"):
            try:
                if provider == "gemini":
                    target_llm = llm.bind(max_output_tokens=320)
                else:
                    target_llm = llm.bind(max_tokens=320)
            except Exception:
                target_llm = llm

        try:
            response = target_llm.invoke(
                [SystemMessage(content=sys_prompt), HumanMessage(content=user_prompt)]
            )
            raw = getattr(response, "content", response)
            if isinstance(raw, list):
                raw = "\n".join(
                    str(b.get("text", "")) if isinstance(b, dict) else str(b) for b in raw
                )
            patch = _extract_json_patch(str(raw))
            if patch is None:
                logger.warning("Compresor de diario devolvió formato no JSON para '%s'", game_key)
                return False

            self.store.update_game_profile(
                game_key,
                summary=patch.summary,
                progress=patch.progress,
                build_style=patch.build_style,
                add_goals=patch.add_goals or None,
                complete_goals=patch.complete_goals or None,
                add_notes=patch.add_notes or None,
            )
            self.store.mark_summarized(game_key, last_msg_id)
            if self._on_updated is not None:
                try:
                    self._on_updated(game_key)
                except Exception as cb_err:
                    logger.debug("Error notificando on_updated del compresor: %s", cb_err)
            logger.info("Diario consolidado para '%s' (hasta msg #%d)", game_key, last_msg_id)
            return True
        except Exception as e:
            logger.warning("Error consolidando diario para '%s': %s", game_key, e)
            return False
