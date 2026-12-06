"""
Módulo de memoria conversacional multi-sesión para SteamAgent.

Proporciona un almacén thread-safe con ventana deslizante por ``session_id``
usando mensajes nativos de ``langchain_core``, sin depender de
``langchain_classic``.
"""

from __future__ import annotations

import logging
import threading
from collections import deque

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

logger = logging.getLogger(__name__)


class SessionMemoryStore:
    """Almacena historiales conversacionales aislados por ``session_id``."""

    def __init__(self, max_exchanges: int = 10) -> None:
        self.max_exchanges = max(1, int(max_exchanges))
        self._sessions: dict[str, deque[BaseMessage]] = {}
        self._lock = threading.Lock()
        logger.info("SessionMemoryStore inicializado (ventana=%d intercambios)", self.max_exchanges)

    def get_messages(self, session_id: str = "default") -> list[BaseMessage]:
        """Devuelve una copia del historial de mensajes para la sesión indicada."""
        with self._lock:
            history = self._sessions.get(session_id)
            return list(history) if history else []

    def add_exchange(
        self,
        user_text: str,
        assistant_text: str,
        session_id: str = "default",
    ) -> None:
        """Agrega un intercambio usuario/asistente respetando la ventana deslizante."""
        with self._lock:
            if session_id not in self._sessions:
                self._sessions[session_id] = deque(maxlen=self.max_exchanges * 2)
            self._sessions[session_id].append(HumanMessage(content=user_text))
            self._sessions[session_id].append(AIMessage(content=assistant_text))

    def clear(self, session_id: str = "default") -> None:
        """Limpia la memoria de una sesión específica."""
        with self._lock:
            self._sessions.pop(session_id, None)
        logger.debug("Memoria limpiada para sesión '%s'", session_id)

    def clear_all(self) -> None:
        """Limpia todas las sesiones almacenadas."""
        with self._lock:
            self._sessions.clear()
        logger.debug("Memoria limpiada para todas las sesiones")


def create_memory(max_messages: int = 10) -> SessionMemoryStore:
    """Crea y devuelve una instancia de ``SessionMemoryStore``."""
    return SessionMemoryStore(max_exchanges=max_messages)
