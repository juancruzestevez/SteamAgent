"""
Cerebro del agente SteamAgent basado en Tool Calling nativo.

Características principales:
- Multi-proveedor mediante ``LLMFactory`` (Groq, Gemini, OpenAI, Anthropic).
- Tool Calling nativo con herramientas tipadas (Pydantic) sin depender de
  ``langchain_classic`` ni parseo frágil de texto ReAct.
- Perfiles de permisos por interfaz (``full``, ``voice``, ``discord``).
- Aislamiento de memoria por ``session_id`` y locks thread-safe.
- Modos de salida adaptativos (texto vs voz concisa) y modo Anti-Spoilers.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from typing import Any, Literal

from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.tools import BaseTool

from src.agent.memory import SessionMemoryStore, create_memory
from src.config.settings import Settings
from src.config.settings import settings as default_settings
from src.llm.factory import LLMFactory
from src.memory.game_memory import GENERAL_GAME_KEY, GameMemoryStore
from src.memory.summarizer import GameJournalCompactor
from src.tools.memory_tools import get_memory_tools
from src.tools.rag import get_rag_tools
from src.tools.search import get_search_tools
from src.tools.steam import get_steam_tools
from src.tools.vision import get_vision_tools
from src.tools.youtube import get_youtube_tools

logger = logging.getLogger(__name__)

AgentProfile = Literal["full", "voice", "discord"]
ResponseMode = Literal["text", "voice"]


def _extract_text_content(content: Any) -> str:
    """Normaliza ``AIMessage.content`` (string o lista de bloques multimodales) a texto."""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
        return "\n".join(p for p in parts if p).strip()
    return str(content or "").strip()


class SteamAgent:
    """Agente conversacional de Steam basado en Tool Calling nativo."""

    def __init__(
        self,
        *,
        profile: AgentProfile = "full",
        cfg: Settings | None = None,
        llm: Any | None = None,
        tools: list[BaseTool] | None = None,
        max_iterations: int = 8,
        game_memory: GameMemoryStore | None = None,
        journal_compactor: GameJournalCompactor | None = None,
        on_journal_updated: Callable[[str], None] | None = None,
    ) -> None:
        self.cfg = cfg or default_settings
        self.profile: AgentProfile = profile
        self.max_iterations = max_iterations
        self.anti_spoiler_mode: bool = bool(self.cfg.anti_spoiler_mode)
        self.default_response_mode: ResponseMode = "voice" if profile == "voice" else "text"
        self.game_memory: GameMemoryStore | None = (
            game_memory if (profile != "discord" and self.cfg.memory_enabled) else None
        )
        self._on_journal_updated = on_journal_updated
        self._active_ctx = threading.local()
        self.journal_compactor: GameJournalCompactor | None = (
            journal_compactor
            if journal_compactor is not None
            else (
                GameJournalCompactor(
                    self.game_memory,
                    summarize_every=self.cfg.memory_summarize_every,
                    on_updated=on_journal_updated,
                )
                if self.game_memory is not None
                else None
            )
        )

        # --- LLM ---
        if llm is not None:
            self.llm = llm
            self.provider = "custom"
            self.model = getattr(llm, "model_name", getattr(llm, "model", "custom"))
        else:
            self.llm, self.provider, self.model = LLMFactory.create_chat_llm(self.cfg)

        logger.info(
            "SteamAgent inicializando (perfil=%s, proveedor=%s, modelo=%s)",
            self.profile,
            self.provider,
            self.model,
        )

        # --- Herramientas con scoping según perfil ---
        if tools is not None:
            self.tools = list(tools)
        else:
            self.tools = self._build_tools_for_profile(profile)

        self._tools_by_name: dict[str, BaseTool] = {t.name: t for t in self.tools}
        self._llm_with_tools = self.llm.bind_tools(self.tools) if self.tools else self.llm
        self._voice_llm_with_tools = self._build_voice_llm(self._llm_with_tools)

        # --- Memoria aislada por sesión y locks ---
        self.memory: SessionMemoryStore = create_memory(
            max_messages=self.cfg.max_memory_messages
        )
        self._session_locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

        logger.info(
            "SteamAgent listo con %d herramientas: %s",
            len(self.tools),
            ", ".join(self._tools_by_name.keys()),
        )

    def _get_current_game_key(self) -> str:
        return str(getattr(self._active_ctx, "game_key", GENERAL_GAME_KEY) or GENERAL_GAME_KEY)

    def _build_voice_llm(self, runnable: Any) -> Any:
        """Envuelve el LLM con un tope de tokens de salida para el modo voz."""
        max_toks = getattr(self.cfg, "voice_max_tokens", 200)
        if not max_toks or not hasattr(runnable, "bind"):
            return runnable
        try:
            if self.provider == "gemini":
                return runnable.bind(max_output_tokens=max_toks)
            return runnable.bind(max_tokens=max_toks)
        except Exception:
            return runnable

    def _build_tools_for_profile(self, profile: AgentProfile) -> list[BaseTool]:
        """Selecciona las herramientas habilitadas según el nivel de confianza del canal."""
        is_discord = profile == "discord"
        allow_actions = (not is_discord) and bool(self.cfg.allow_steam_actions)

        tools: list[BaseTool] = []
        tools.extend(
            get_steam_tools(
                allow_actions=allow_actions,
                include_local=not is_discord,
            )
        )
        tools.extend(get_search_tools())
        tools.extend(get_youtube_tools())
        tools.extend(get_rag_tools())

        # Por privacidad, la visión de pantalla nunca se expone en Discord público
        if not is_discord:
            tools.extend(get_vision_tools())

        # Herramientas de memoria persistente por juego (solo en perfiles locales)
        if not is_discord and self.game_memory is not None:
            tools.extend(
                get_memory_tools(
                    self.game_memory,
                    self._get_current_game_key,
                    on_journal_updated=self._on_journal_updated,
                )
            )

        return tools

    def _get_session_lock(self, session_id: str) -> threading.Lock:
        with self._locks_guard:
            lock = self._session_locks.get(session_id)
            if lock is None:
                lock = threading.Lock()
                self._session_locks[session_id] = lock
            return lock

    def _build_system_prompt(
        self,
        response_mode: ResponseMode,
        anti_spoiler: bool,
        *,
        game_context_block: str = "",
    ) -> str:
        """Genera el prompt del sistema adaptado al canal, spoilers y Diario del juego."""
        rules = [
            "Eres SteamAgent, un asistente experto, cercano y práctico de videojuegos y Steam.",
            "Responde siempre en español salvo que el usuario pida otro idioma.",
            "",
            "REGLAS DE USO DE HERRAMIENTAS:",
            "1. Si ya aparece 'JUEGO ACTIVO DEL HILO' abajo en el contexto, úsalo directamente SIN llamar a 'get_current_game' (ahorra tiempo y tokens). Si estás en 'General · Steam' y el usuario pide ayuda sin nombrar el juego, ahí sí llama primero a 'get_current_game'.",
            "2. Si el usuario pregunta qué jugar o pide recomendaciones:",
            "   - Usa 'get_steam_games' para entender sus gustos y horas jugadas.",
            "   - Usa 'get_steam_backlog' (con only_installed=True si pide algo ya instalado) o 'get_installed_games'.",
            "   - Recomienda 2 o 3 opciones concretas explicando por qué encajan con su estilo.",
            "   - Si sugieres un juego que no posee, consulta 'get_store_info' para darle precio y descuento real.",
            "3. Si 'search_web' devuelve un enlace a una Wiki larga (Fandom, Fextralife, etc.), usa 'read_and_search_wiki' pasando esa URL y la pregunta exacta.",
            "4. Si el usuario consulta logros, usa 'get_steam_achievements' y destaca los logros faltantes más accesibles y cómo conseguirlos.",
        ]

        if "analyze_screen" in self._tools_by_name:
            rules.append(
                "5. Si el usuario está atascado o te pide que 'mires' la pantalla ('¿qué hago aquí?', '¿cómo venzo a este jefe?'), usa 'analyze_screen' primero y complementa con 'search_web' o 'get_youtube_guide' si hace falta."
            )

        if "open_in_steam" in self._tools_by_name:
            rules.append(
                "6. Si el usuario te pide abrir o iniciar un juego, la tienda o sus descargas en Steam, usa 'open_in_steam'."
            )

        if "update_game_journal" in self._tools_by_name:
            rules.append(
                "7. Cuando el usuario cuente un avance claro (zona, jefe derrotado, build elegida), defina un objetivo o pida recordar algo, llama a 'update_game_journal' para guardarlo en su Diario de Partida. Si pregunta por algo hablado en sesiones pasadas que no esté en el historial reciente, usa 'recall_game_memory'."
            )

        if anti_spoiler:
            rules.extend(
                [
                    "",
                    "MODO ANTI-SPOILERS ACTIVO:",
                    "- NUNCA reveles giros de historia, finales, jefes secretos ni la solución completa de un puzzle de golpe.",
                    "- Da primero 1 o 2 pistas progresivas y sutiles, y pregunta si quiere una pista más directa.",
                ]
            )

        if response_mode == "voice":
            rules.extend(
                [
                    "",
                    "MODO VOZ (IN-GAME) ACTIVO — BREVEDAD ESTRICTA:",
                    "- El usuario está jugando ahora mismo y te escucha por auriculares.",
                    "- Responde en 1 a 3 frases muy cortas (idealmente menos de 45 palabras en total).",
                    "- Ve directo al dato, consejo o paso exacto: SIN saludos, SIN introducciones ('¡Claro!', 'Aquí tienes...', 'Buena pregunta'), SIN despedidas ni relleno.",
                    "- Si hay varios pasos o elementos, resume solo los 2 o 3 esenciales.",
                    "- NO uses Markdown (sin asteriscos, guiones de lista, encabezados ni bloques de código) ni menciones URLs.",
                ]
            )

        if game_context_block:
            rules.extend(
                [
                    "",
                    "CONTEXTO PERSISTENTE DEL JUEGO (DIARIO DE PARTIDA):",
                    game_context_block,
                ]
            )

        return "\n".join(rules)

    def _execute_tool_call(
        self,
        tool_call: dict[str, Any],
        *,
        max_output_chars: int | None = None,
    ) -> ToolMessage:
        """Ejecuta una llamada a herramienta de forma segura y devuelve su ``ToolMessage``."""
        tool_name = str(tool_call.get("name", ""))
        tool_args = tool_call.get("args", {})
        tool_call_id = str(tool_call.get("id", tool_name))

        tool = self._tools_by_name.get(tool_name)
        if tool is None:
            logger.warning("LLM intentó invocar herramienta inexistente: '%s'", tool_name)
            return ToolMessage(
                content=f"Error: la herramienta '{tool_name}' no está disponible.",
                tool_call_id=tool_call_id,
                name=tool_name,
            )

        try:
            if isinstance(tool_args, str):
                try:
                    tool_args = json.loads(tool_args)
                except json.JSONDecodeError:
                    tool_args = {"query": tool_args}
            logger.debug("Ejecutando tool '%s' con args=%s", tool_name, tool_args)
            output = tool.invoke(tool_args)
            content = output if isinstance(output, str) else json.dumps(output, ensure_ascii=False)
            if max_output_chars and len(content) > max_output_chars:
                content = content[:max_output_chars] + "\n[Recortado para modo voz]"
        except Exception as e:
            logger.error("Error ejecutando tool '%s': %s", tool_name, e)
            content = f"Error técnico al ejecutar '{tool_name}': {e}"

        return ToolMessage(content=content, tool_call_id=tool_call_id, name=tool_name)

    def chat(
        self,
        user_message: str,
        *,
        session_id: str = "default",
        response_mode: ResponseMode | None = None,
        anti_spoiler: bool | None = None,
        game_key: str | None = None,
        game_name: str | None = None,
        app_id: int | None = None,
        source: str = "text",
    ) -> str:
        """Procesa un mensaje del usuario ejecutando el bucle de Tool Calling nativo."""
        text = user_message.strip()
        if not text:
            return "¿En qué puedo ayudarte con Steam o con tu juego actual?"

        mode: ResponseMode = response_mode or self.default_response_mode
        spoilers_off = self.anti_spoiler_mode if anti_spoiler is None else anti_spoiler
        is_voice = mode == "voice"

        use_game_memory = (
            self.game_memory is not None
            and game_key is not None
            and self.profile != "discord"
        )
        lock_key = f"game:{game_key}" if use_game_memory else session_id
        lock = self._get_session_lock(lock_key)

        with lock:
            logger.debug(
                "Mensaje recibido (session=%s, game_key=%s, mode=%s): %s",
                session_id,
                game_key,
                mode,
                text,
            )

            game_context_block = ""
            if use_game_memory and self.game_memory is not None and game_key is not None:
                self.game_memory.ensure_game(
                    game_key, game_name or game_key, app_id=app_id
                )
                game_context_block = self.game_memory.format_journal_for_prompt(game_key)
                exch_limit = (
                    self.cfg.memory_voice_history_exchanges
                    if is_voice
                    else self.cfg.memory_text_history_exchanges
                )
                raw_recent = self.game_memory.get_recent_messages(
                    game_key, limit_exchanges=exch_limit
                )
                history: list[BaseMessage] = [
                    HumanMessage(content=m["content"])
                    if m["role"] == "user"
                    else AIMessage(content=m["content"])
                    for m in raw_recent
                ]
            else:
                history = self.memory.get_messages(session_id)
                if is_voice and len(history) > 6:
                    history = history[-6:]

            system_msg = SystemMessage(
                content=self._build_system_prompt(
                    mode, spoilers_off, game_context_block=game_context_block
                )
            )
            messages: list[BaseMessage] = [system_msg, *history, HumanMessage(content=text)]

            active_llm = self._voice_llm_with_tools if is_voice else self._llm_with_tools
            tool_char_cap = 2500 if is_voice else None

            prev_game_key = getattr(self._active_ctx, "game_key", None)
            self._active_ctx.game_key = game_key or GENERAL_GAME_KEY
            try:
                final_text = ""
                for iteration in range(1, self.max_iterations + 1):
                    ai_msg = active_llm.invoke(messages)
                    if not isinstance(ai_msg, AIMessage):
                        ai_msg = AIMessage(content=_extract_text_content(ai_msg))
                    messages.append(ai_msg)

                    tool_calls = getattr(ai_msg, "tool_calls", None) or []
                    if not tool_calls:
                        final_text = _extract_text_content(ai_msg.content)
                        break

                    logger.debug(
                        "Iteración %d: %d llamadas a herramientas", iteration, len(tool_calls)
                    )
                    for tc in tool_calls:
                        messages.append(
                            self._execute_tool_call(tc, max_output_chars=tool_char_cap)
                        )
                else:
                    logger.warning("Agente alcanzó max_iterations=%d", self.max_iterations)
                    fallback_msg = self.llm.invoke(
                        [
                            *messages,
                            HumanMessage(
                                content="Resume ahora la mejor respuesta final posible con la información ya obtenida."
                            ),
                        ]
                    )
                    final_text = _extract_text_content(getattr(fallback_msg, "content", fallback_msg))
            finally:
                self._active_ctx.game_key = prev_game_key

            if not final_text:
                final_text = "No pude generar una respuesta clara. ¿Puedes repetir la pregunta?"

            if use_game_memory and self.game_memory is not None and game_key is not None:
                self.game_memory.add_exchange(
                    game_key,
                    text,
                    final_text,
                    source=source,
                    display_name=game_name,
                    app_id=app_id,
                )
                if self.journal_compactor is not None:
                    self.journal_compactor.maybe_schedule(
                        game_key, self.llm, provider=self.provider
                    )
            else:
                self.memory.add_exchange(text, final_text, session_id=session_id)

            return final_text

    def clear_memory(self, session_id: str = "default") -> None:
        """Limpia el historial conversacional de una sesión."""
        self.memory.clear(session_id)
