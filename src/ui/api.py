"""
API puente entre PyWebView (Frontend HTML/JS) y el backend de SteamAgent.

Gestiona:
- Lectura y guardado en caliente de ``.env`` (incluyendo modelos por proveedor,
  región de Steam, modo anti-spoilers, opciones de voz e indicador flotante HUD).
- Validación real de conectividad contra Steam Web API y el proveedor LLM activo.
- Ciclo de vida real (``start`` / ``stop``) del asistente de voz en segundo plano
  con notificaciones en tiempo real hacia la UI y el HUD flotante en partida.
- Chat de texto integrado directamente en la aplicación de escritorio.
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any

from dotenv import dotenv_values, set_key

from src.api.local_steam import get_installed_games
from src.config.settings import DEFAULT_ENV_FILE, normalize_tts_rate, settings
from src.llm.factory import LLMFactory
from src.memory.game_memory import (
    GENERAL_GAME_KEY,
    MEMORY_DB_PATH,
    GameMemoryStore,
    build_game_key,
)
from src.memory.resolver import GameContextResolver, ResolvedGameContext
from src.tools.steam import reset_steam_api_cache
from src.ui.overlay import OverlayManager, normalize_overlay_position
from src.ui.tray import TrayManager

logger = logging.getLogger(__name__)

ENV_PATH: Path = DEFAULT_ENV_FILE

_PROVIDER_MODEL_ENV_KEYS = {
    "openai": "LLM_MODEL_OPENAI",
    "groq": "LLM_MODEL_GROQ",
    "gemini": "LLM_MODEL_GEMINI",
    "anthropic": "LLM_MODEL_ANTHROPIC",
}


class BridgeAPI:
    """API puente expuesta a JavaScript en PyWebView."""

    def __init__(
        self,
        env_path: Path | None = None,
        memory_db_path: Path | None = None,
    ) -> None:
        self._env_path = Path(env_path) if env_path else ENV_PATH
        self._window: Any = None
        self._voice_thread: threading.Thread | None = None
        self._voice_bot_instance: Any = None
        self._chat_agent: Any = None
        self._agent_lock = threading.Lock()
        self._is_running = False
        self._is_quitting = False
        self._notified_tray_once = False
        self._voice_state = "STOPPED"
        self._voice_detail = "Asistente detenido"
        self._game_memory = GameMemoryStore(db_path=memory_db_path or MEMORY_DB_PATH)
        self._game_resolver = GameContextResolver()
        self._active_game_key: str = GENERAL_GAME_KEY
        self._running_game_key: str | None = None
        self._overlay = OverlayManager(
            enabled=settings.overlay_enabled,
            position=settings.overlay_position,
            hotkey=settings.voice_hotkey,
        )
        self._tray = TrayManager(
            on_open=self.show_window,
            on_toggle_voice=self._toggle_agent_from_tray,
            on_quit=self.quit_app,
            is_voice_active=lambda: self._is_running,
            hotkey=settings.voice_hotkey,
        )

    # ------------------------------------------------------------------
    # Control de ventana y bandeja del sistema (System Tray)
    # ------------------------------------------------------------------
    def set_window(self, window: Any) -> None:
        self._window = window

    def start_tray(self) -> None:
        """Inicia el icono en la bandeja del sistema (Windows)."""
        self._tray.start()
        self._tray.update_status(
            voice_active=self._is_running,
            hotkey=settings.voice_hotkey,
        )

    def should_hide_on_close(self) -> bool:
        """Indica si cerrar la ventana debe ocultarla en la bandeja en vez de salir."""
        return bool(
            settings.close_to_tray
            and self._tray.is_supported
            and not self._is_quitting
        )

    def hide_to_tray(self) -> None:
        """Oculta la ventana manteniendo voz y HUD activos en segundo plano."""
        if self._window:
            try:
                self._window.hide()
            except Exception as e:
                logger.debug("Error al ocultar ventana en bandeja: %s", e)
        if not self._notified_tray_once:
            self._notified_tray_once = True
            hk = settings.voice_hotkey.upper()
            msg = (
                f"La voz sigue activa en segundo plano (mantén {hk})."
                if self._is_running
                else "Haz clic en este icono para volver a abrir SteamAgent."
            )
            self._tray.show_notification("SteamAgent sigue en segundo plano", msg)

    def show_window(self) -> None:
        """Vuelve a mostrar y enfocar la ventana principal desde la bandeja."""
        if self._window:
            try:
                self._window.show()
                self._window.restore()
            except Exception as e:
                logger.debug("Error al restaurar ventana desde bandeja: %s", e)

    def minimize_window(self) -> None:
        if self._window:
            self._window.minimize()

    def close_window(self) -> None:
        """Llamado por el botón X de la barra superior: oculta en bandeja o sale."""
        if self.should_hide_on_close():
            self.hide_to_tray()
            return
        self.quit_app()

    def handle_window_closing(self) -> bool:
        """Handler para el evento ``closing`` de PyWebView (Alt+F4 / cierre del SO).

        Devuelve ``False`` para cancelar el cierre y ocultar en bandeja, o ``True``
        para permitir cerrar la aplicación definitivamente.
        """
        if self.should_hide_on_close():
            self.hide_to_tray()
            return False
        self.shutdown()
        return True

    def quit_app(self) -> None:
        """Cierra la aplicación por completo (llamado desde 'Salir' en la bandeja)."""
        self._is_quitting = True
        self.shutdown()
        if self._window:
            try:
                self._window.destroy()
            except Exception as e:
                logger.debug("Error destruyendo ventana en quit_app: %s", e)

    def _toggle_agent_from_tray(self) -> None:
        res = self.toggle_agent()
        self._push_js_event(
            "onVoiceStatusUpdate",
            {
                "state": res.get("state", "STOPPED"),
                "detail": res.get("message", ""),
                "running": bool(res.get("running", False)),
            },
        )

    def shutdown(self) -> None:
        """Detiene limpiamente el servicio de voz, el HUD flotante y la bandeja."""
        if self._voice_bot_instance is not None:
            try:
                self._voice_bot_instance.stop()
            except Exception as e:
                logger.debug("Error deteniendo voice bot en shutdown: %s", e)
            self._voice_bot_instance = None
        self._is_running = False
        try:
            self._overlay.stop()
        except Exception as e:
            logger.debug("Error deteniendo HUD overlay en shutdown: %s", e)
        try:
            self._tray.stop()
        except Exception as e:
            logger.debug("Error deteniendo icono de bandeja en shutdown: %s", e)

    # ------------------------------------------------------------------
    # Push de eventos hacia JavaScript y HUD Overlay
    # ------------------------------------------------------------------
    def _push_js_event(self, fn_name: str, payload: dict[str, Any]) -> None:
        if not self._window:
            return
        try:
            serialized = json.dumps(payload, ensure_ascii=False)
            self._window.evaluate_js(
                f"window.{fn_name} && window.{fn_name}({serialized})"
            )
        except Exception as e:
            logger.debug("No se pudo enviar evento JS '%s': %s", fn_name, e)

    def _on_voice_status(self, state: str, detail: str) -> None:
        self._voice_state = state
        self._voice_detail = detail
        self._overlay.set_state(state)
        self._push_js_event(
            "onVoiceStatusUpdate",
            {"state": state, "detail": detail, "running": self._is_running},
        )

    def _on_voice_audio_level(self, level: float) -> None:
        self._overlay.set_audio_level(level)
        self._push_js_event("onVoiceAudioLevel", {"level": level})

    def _on_voice_transcript(
        self, role: str, text: str, game_key: str | None = None
    ) -> None:
        target_key = game_key or self._active_game_key
        self._push_js_event(
            "onChatMessageReceived",
            {"role": role, "text": text, "source": "voice", "game_key": target_key},
        )

    def _on_voice_game_detected(self, resolved: ResolvedGameContext) -> None:
        self._running_game_key = resolved.game_key if resolved.is_in_game else None
        self._active_game_key = resolved.game_key
        self._push_js_event(
            "onGameThreadSwitched",
            {
                "game_key": resolved.game_key,
                "running_game_key": self._running_game_key,
                "journal": self._game_memory.get_game_profile(resolved.game_key),
                "messages": self._game_memory.get_all_messages(resolved.game_key),
                "threads": self._game_memory.list_games(),
            },
        )

    def _on_journal_updated(self, game_key: str) -> None:
        self._push_js_event(
            "onGameJournalUpdated",
            {
                "game_key": game_key,
                "journal": self._game_memory.get_game_profile(game_key),
                "threads": self._game_memory.list_games(),
            },
        )

    # ------------------------------------------------------------------
    # Configuración
    # ------------------------------------------------------------------
    def get_config(self) -> dict[str, Any]:
        """Obtiene la configuración actual del archivo .env y estado de Steam."""
        env_vars = dotenv_values(self._env_path) if self._env_path.exists() else {}
        provider = (env_vars.get("LLM_PROVIDER") or settings.llm_provider or "openai").lower()
        if provider == "auto":
            for cand in ("groq", "gemini", "openai", "anthropic"):
                if env_vars.get(f"{cand.upper()}_API_KEY") or (
                    cand == "gemini" and env_vars.get("GOOGLE_API_KEY")
                ):
                    provider = cand
                    break
            else:
                provider = "openai"

        steam_api_key = env_vars.get("STEAM_API_KEY", "") or ""
        steam_user_id = env_vars.get("STEAM_USER_ID", "") or ""

        steam_profile = self._fetch_steam_profile(steam_api_key, steam_user_id)
        installed_count = len(get_installed_games())

        overlay_enabled = str(
            env_vars.get("OVERLAY_ENABLED", settings.overlay_enabled)
        ).lower() in ("true", "1", "yes")
        overlay_position = normalize_overlay_position(
            env_vars.get("OVERLAY_POSITION") or settings.overlay_position
        )
        hotkey = (env_vars.get("VOICE_HOTKEY") or settings.voice_hotkey or "f9").lower()
        tts_rate = normalize_tts_rate(
            env_vars.get("VOICE_TTS_RATE") or settings.voice_tts_rate
        )
        close_to_tray = str(
            env_vars.get("CLOSE_TO_TRAY", settings.close_to_tray)
        ).lower() in ("true", "1", "yes")
        self._overlay.configure(
            enabled=overlay_enabled,
            position=overlay_position,
            hotkey=hotkey,
        )

        return {
            "llm_provider": provider,
            "openai_api_key": env_vars.get("OPENAI_API_KEY", "") or "",
            "groq_api_key": env_vars.get("GROQ_API_KEY", "") or "",
            "google_api_key": (
                env_vars.get("GOOGLE_API_KEY") or env_vars.get("GEMINI_API_KEY") or ""
            ),
            "anthropic_api_key": env_vars.get("ANTHROPIC_API_KEY", "") or "",
            "models": {
                "openai": env_vars.get("LLM_MODEL_OPENAI") or settings.llm_model_openai,
                "groq": env_vars.get("LLM_MODEL_GROQ") or settings.llm_model_groq,
                "gemini": env_vars.get("LLM_MODEL_GEMINI") or settings.llm_model_gemini,
                "anthropic": env_vars.get("LLM_MODEL_ANTHROPIC") or settings.llm_model_anthropic,
            },
            "steam_api_key": steam_api_key,
            "steam_user_id": steam_user_id,
            "steam_country_code": (
                env_vars.get("STEAM_COUNTRY_CODE") or settings.steam_country_code or "AR"
            ).upper(),
            "discord_token": env_vars.get("DISCORD_TOKEN", "") or "",
            "voice_stt_provider": (
                env_vars.get("VOICE_STT_PROVIDER") or settings.voice_stt_provider or "auto"
            ).lower(),
            "voice_tts_rate": tts_rate,
            "voice_hotkey": hotkey,
            "anti_spoiler_mode": str(
                env_vars.get("ANTI_SPOILER_MODE", settings.anti_spoiler_mode)
            ).lower()
            in ("true", "1", "yes"),
            "overlay_enabled": overlay_enabled,
            "overlay_position": overlay_position,
            "close_to_tray": close_to_tray,
            "steam_profile": steam_profile,
            "installed_games_count": installed_count,
            "is_running": self._is_running,
            "voice_state": self._voice_state,
            "voice_detail": self._voice_detail,
        }

    def _fetch_steam_profile(self, api_key: str, user_id: str) -> dict[str, Any] | None:
        if not api_key or not user_id:
            return None
        try:
            from src.api.steam_client import SteamAPI

            api = SteamAPI(api_key=api_key, user_id=user_id)
            summary = api.get_player_summary(user_id)
            if summary and "personaname" in summary:
                current_game = summary.get("gameextrainfo") or "En línea"
                return {
                    "personaname": summary.get("personaname", "Usuario Steam"),
                    "avatar": summary.get("avatarfull", summary.get("avatar", "")),
                    "current_game": current_game,
                    "profileurl": summary.get("profileurl", ""),
                }
        except Exception as e:
            logger.debug("No se pudo obtener resumen de Steam: %s", e)
        return None

    def save_config(self, data: dict[str, Any]) -> dict[str, Any]:
        """Guarda los valores ingresados en ``.env`` y recarga la configuración en caliente."""
        try:
            if not self._env_path.exists():
                self._env_path.parent.mkdir(parents=True, exist_ok=True)
                self._env_path.touch()

            env_str = str(self._env_path)
            provider = str(data.get("llm_provider", "openai")).strip().lower()
            set_key(env_str, "LLM_PROVIDER", provider)

            simple_fields = {
                "openai_api_key": "OPENAI_API_KEY",
                "groq_api_key": "GROQ_API_KEY",
                "google_api_key": "GOOGLE_API_KEY",
                "anthropic_api_key": "ANTHROPIC_API_KEY",
                "steam_api_key": "STEAM_API_KEY",
                "steam_user_id": "STEAM_USER_ID",
                "steam_country_code": "STEAM_COUNTRY_CODE",
                "discord_token": "DISCORD_TOKEN",
                "voice_stt_provider": "VOICE_STT_PROVIDER",
                "voice_hotkey": "VOICE_HOTKEY",
            }
            for payload_key, env_key in simple_fields.items():
                if payload_key in data:
                    set_key(env_str, env_key, str(data.get(payload_key, "")).strip())

            selected_model = str(data.get("llm_model", "")).strip()
            if selected_model and provider in _PROVIDER_MODEL_ENV_KEYS:
                set_key(env_str, _PROVIDER_MODEL_ENV_KEYS[provider], selected_model)

            models_dict = data.get("models")
            if isinstance(models_dict, dict):
                for prov_key, env_key in _PROVIDER_MODEL_ENV_KEYS.items():
                    if prov_key in models_dict and str(models_dict[prov_key]).strip():
                        set_key(env_str, env_key, str(models_dict[prov_key]).strip())

            if "anti_spoiler_mode" in data:
                val = "true" if bool(data["anti_spoiler_mode"]) else "false"
                set_key(env_str, "ANTI_SPOILER_MODE", val)

            if "overlay_enabled" in data:
                ov_val = "true" if bool(data["overlay_enabled"]) else "false"
                set_key(env_str, "OVERLAY_ENABLED", ov_val)

            if "overlay_position" in data:
                ov_pos = normalize_overlay_position(str(data["overlay_position"]))
                set_key(env_str, "OVERLAY_POSITION", ov_pos)

            if "voice_tts_rate" in data:
                rate = normalize_tts_rate(str(data["voice_tts_rate"]))
                set_key(env_str, "VOICE_TTS_RATE", rate)

            if "close_to_tray" in data:
                ctt_val = "true" if bool(data["close_to_tray"]) else "false"
                set_key(env_str, "CLOSE_TO_TRAY", ctt_val)

            settings.reload(self._env_path)
            self._overlay.configure(
                enabled=settings.overlay_enabled,
                position=settings.overlay_position,
                hotkey=settings.voice_hotkey,
            )
            self._tray.update_status(
                voice_active=self._is_running,
                hotkey=settings.voice_hotkey,
            )
            if self._voice_bot_instance is not None:
                self._voice_bot_instance.tts_rate = settings.voice_tts_rate
            reset_steam_api_cache()
            with self._agent_lock:
                self._chat_agent = None

            steam_profile = self._fetch_steam_profile(
                settings.steam_api_key,
                settings.steam_user_id,
            )

            return {
                "success": True,
                "message": "Configuración guardada y recargada correctamente.",
                "steam_profile": steam_profile,
            }
        except Exception as e:
            logger.error("Error al guardar config: %s", e, exc_info=True)
            return {"success": False, "message": str(e)}

    def set_anti_spoiler(self, enabled: bool) -> dict[str, Any]:
        """Activa o desactiva el modo Anti-Spoilers en tiempo real."""
        flag = bool(enabled)
        settings.anti_spoiler_mode = flag
        if self._chat_agent is not None:
            self._chat_agent.anti_spoiler_mode = flag
        if self._voice_bot_instance is not None and getattr(
            self._voice_bot_instance, "agent", None
        ):
            self._voice_bot_instance.agent.anti_spoiler_mode = flag
        try:
            if self._env_path.exists():
                set_key(
                    str(self._env_path),
                    "ANTI_SPOILER_MODE",
                    "true" if flag else "false",
                )
        except Exception:
            pass
        return {
            "anti_spoiler_mode": flag,
            "message": "Activado: recibirás pistas progresivas" if flag else "Desactivado",
        }

    def set_overlay_enabled(self, enabled: bool) -> dict[str, Any]:
        """Activa o desactiva el indicador flotante (HUD) en tiempo real."""
        flag = bool(enabled)
        settings.overlay_enabled = flag
        self._overlay.configure(enabled=flag)
        try:
            if self._env_path.exists():
                set_key(
                    str(self._env_path),
                    "OVERLAY_ENABLED",
                    "true" if flag else "false",
                )
        except Exception:
            pass
        return {
            "overlay_enabled": flag,
            "message": "Indicador en partida activado" if flag else "Indicador en partida oculto",
        }

    def preview_overlay(self, position: str | None = None) -> dict[str, Any]:
        """Muestra una vista previa animada del HUD flotante en la esquina elegida."""
        if position:
            norm = normalize_overlay_position(position)
            self._overlay.configure(position=norm)
        ok = self._overlay.preview_demo()
        if ok:
            return {
                "success": True,
                "message": "Mostrando vista previa del indicador en tu pantalla.",
            }
        return {
            "success": False,
            "message": "El indicador flotante solo está disponible en Windows.",
        }

    # ------------------------------------------------------------------
    # Prueba real de conexiones
    # ------------------------------------------------------------------
    def test_connection(self) -> dict[str, Any]:
        """Verifica conectividad real contra Steam Web API y el proveedor LLM activo."""
        results: dict[str, Any] = {"ai_ok": False, "steam_ok": False, "message": ""}
        messages: list[str] = []

        try:
            from src.api.steam_client import SteamAPI

            api = SteamAPI()
            summary = api.get_player_summary()
            if summary and "personaname" in summary:
                results["steam_ok"] = True
                messages.append(f"Steam OK ({summary['personaname']})")
            else:
                err = (
                    summary.get("error", "Falló consulta de perfil")
                    if isinstance(summary, dict)
                    else "Sin respuesta"
                )
                messages.append(f"Steam: {err}")
        except Exception as e:
            messages.append(f"Steam Error: {e}")

        ai_ok, ai_msg = LLMFactory.test_llm_connection(settings)
        results["ai_ok"] = ai_ok
        messages.append(ai_msg)

        results["message"] = " | ".join(messages)
        return results

    # ------------------------------------------------------------------
    # Memoria y conversaciones por juego (Diario de Partida)
    # ------------------------------------------------------------------
    def list_game_threads(self) -> dict[str, Any]:
        """Devuelve la lista de hilos por juego y juegos instalados para crear nuevos."""
        installed = [
            {"appid": int(g["appid"]), "name": str(g["name"])}
            for g in get_installed_games()[:60]
        ]
        return {
            "threads": self._game_memory.list_games(),
            "active_game_key": self._active_game_key,
            "running_game_key": self._running_game_key,
            "installed_games": installed,
        }

    def select_game_thread(self, game_key: str) -> dict[str, Any]:
        """Selecciona un hilo de juego y carga su historial + Diario de Partida."""
        key = (game_key or GENERAL_GAME_KEY).strip()
        journal = self._game_memory.get_game_profile(key)
        if journal is None:
            key = GENERAL_GAME_KEY
            journal = self._game_memory.get_game_profile(GENERAL_GAME_KEY)
        self._active_game_key = key
        return {
            "game_key": key,
            "journal": journal,
            "messages": self._game_memory.get_all_messages(key),
            "threads": self._game_memory.list_games(),
        }

    def create_game_thread(
        self, game_name: str, app_id: int | None = None
    ) -> dict[str, Any]:
        """Crea o abre un hilo dedicado para un juego (con semilla inicial de Steam)."""
        clean = (game_name or "").strip()
        if not clean:
            return {"success": False, "message": "Escribe el nombre de un juego."}

        resolved_app_id = int(app_id) if app_id else None
        if resolved_app_id is None:
            for g in get_installed_games():
                if str(g.get("name", "")).strip().lower() == clean.lower():
                    resolved_app_id = int(g["appid"])
                    clean = str(g["name"])
                    break

        key = build_game_key(clean, app_id=resolved_app_id)
        journal, created = self._game_memory.ensure_game(
            key, clean, app_id=resolved_app_id
        )
        if created and key != GENERAL_GAME_KEY:
            seeded = self._game_resolver.seed_game_from_steam(
                self._game_memory,
                key,
                app_id=resolved_app_id,
                display_name=clean,
            )
            if seeded is not None:
                journal = seeded

        self._active_game_key = key
        return {
            "success": True,
            "game_key": key,
            "journal": journal,
            "messages": self._game_memory.get_all_messages(key),
            "threads": self._game_memory.list_games(),
        }

    def delete_game_thread(self, game_key: str) -> dict[str, Any]:
        """Elimina un hilo de juego y vuelve a General · Steam."""
        key = (game_key or "").strip()
        if not key:
            return {"success": False, "message": "Hilo no válido."}
        self._game_memory.delete_game(key)
        self._active_game_key = GENERAL_GAME_KEY
        return {
            "success": True,
            "game_key": GENERAL_GAME_KEY,
            "journal": self._game_memory.get_game_profile(GENERAL_GAME_KEY),
            "messages": self._game_memory.get_all_messages(GENERAL_GAME_KEY),
            "threads": self._game_memory.list_games(),
        }

    def update_game_journal(
        self, game_key: str, data: dict[str, Any]
    ) -> dict[str, Any]:
        """Guarda cambios manuales del usuario en el Diario de Partida (0 tokens)."""
        key = (game_key or self._active_game_key or GENERAL_GAME_KEY).strip()
        updated = self._game_memory.update_game_profile(
            key,
            summary=data.get("summary") if "summary" in data else None,
            progress=data.get("progress") if "progress" in data else None,
            build_style=data.get("build_style") if "build_style" in data else None,
            replace_goals=data.get("active_goals") if "active_goals" in data else None,
            replace_completed=data.get("completed") if "completed" in data else None,
            replace_notes=data.get("notes") if "notes" in data else None,
        )
        if updated is None:
            return {"success": False, "message": "No se encontró el juego."}
        return {
            "success": True,
            "message": "Diario guardado.",
            "journal": updated,
            "threads": self._game_memory.list_games(),
        }

    def sync_game_steam_context(self, game_key: str) -> dict[str, Any]:
        """Sincroniza horas jugadas y progreso de logros desde Steam en el Diario."""
        key = (game_key or self._active_game_key or GENERAL_GAME_KEY).strip()
        if key == GENERAL_GAME_KEY:
            return {"success": False, "message": "Selecciona un juego específico para sincronizar."}
        updated = self._game_resolver.seed_game_from_steam(self._game_memory, key)
        if updated is None:
            return {"success": False, "message": "No se pudo sincronizar con Steam."}
        return {
            "success": True,
            "message": "Datos de Steam actualizados en el diario.",
            "journal": updated,
            "threads": self._game_memory.list_games(),
        }

    def compact_game_journal(self, game_key: str) -> dict[str, Any]:
        """Fuerza manualmente la consolidación de mensajes recientes en el Diario."""
        key = (game_key or self._active_game_key or GENERAL_GAME_KEY).strip()
        if key == GENERAL_GAME_KEY:
            return {"success": False, "message": "El diario se consolida en hilos de juegos."}
        try:
            agent = self._get_or_create_agent()
            if agent.journal_compactor is None:
                return {"success": False, "message": "Memoria por juego desactivada."}
            ok = agent.journal_compactor.compact_now(key, agent.llm, provider=agent.provider)
            journal = self._game_memory.get_game_profile(key)
            return {
                "success": ok,
                "message": (
                    "Diario actualizado con tu conversación reciente."
                    if ok
                    else "No había mensajes nuevos pendientes para resumir."
                ),
                "journal": journal,
                "threads": self._game_memory.list_games(),
            }
        except Exception as e:
            logger.error("Error compactando diario: %s", e)
            return {"success": False, "message": f"Error al resumir: {e}"}

    # ------------------------------------------------------------------
    # Chat integrado en la GUI
    # ------------------------------------------------------------------
    def _get_or_create_agent(self) -> Any:
        with self._agent_lock:
            if self._chat_agent is None:
                from src.agent.brain import SteamAgent

                self._chat_agent = SteamAgent(
                    profile="full",
                    cfg=settings,
                    game_memory=self._game_memory if settings.memory_enabled else None,
                    on_journal_updated=self._on_journal_updated,
                )
            return self._chat_agent

    def send_chat_message(
        self, message: str, game_key: str | None = None
    ) -> dict[str, Any]:
        cleaned = (message or "").strip()
        if not cleaned:
            return {"success": False, "response": "Escribe un mensaje primero."}
        target_key = (game_key or self._active_game_key or GENERAL_GAME_KEY).strip()
        self._active_game_key = target_key
        profile = self._game_memory.get_game_profile(target_key)
        try:
            agent = self._get_or_create_agent()
            reply = agent.chat(
                cleaned,
                session_id="desktop_gui",
                response_mode="text",
                game_key=target_key,
                game_name=profile["display_name"] if profile else target_key,
                app_id=profile["app_id"] if profile else None,
                source="text",
            )
            return {
                "success": True,
                "response": reply,
                "game_key": target_key,
                "journal": self._game_memory.get_game_profile(target_key),
                "threads": self._game_memory.list_games(),
            }
        except Exception as e:
            logger.error("Error en chat GUI: %s", e, exc_info=True)
            return {"success": False, "response": f"Error: {e}"}

    def clear_chat(
        self, game_key: str | None = None, clear_journal: bool = False
    ) -> dict[str, Any]:
        target_key = (game_key or self._active_game_key or GENERAL_GAME_KEY).strip()
        self._game_memory.clear_messages(target_key, keep_journal=not clear_journal)
        if self._chat_agent is not None:
            self._chat_agent.clear_memory("desktop_gui")
        return {
            "success": True,
            "message": (
                "Conversación y diario reiniciados."
                if clear_journal
                else "Historial limpiado (tu diario del juego se conservó)."
            ),
            "journal": self._game_memory.get_game_profile(target_key),
            "threads": self._game_memory.list_games(),
        }

    # ------------------------------------------------------------------
    # Control del servicio de voz (start / stop real)
    # ------------------------------------------------------------------
    def toggle_agent(self) -> dict[str, Any]:
        """Inicia o detiene realmente el asistente de voz en segundo plano."""
        if self._is_running:
            bot = self._voice_bot_instance
            self._is_running = False
            if bot is not None:
                try:
                    bot.stop()
                except Exception as e:
                    logger.error("Error al detener SteamVoiceBot: %s", e)
            if self._voice_thread and self._voice_thread.is_alive():
                self._voice_thread.join(timeout=3.0)
            self._voice_bot_instance = None
            self._voice_thread = None
            self._voice_state = "STOPPED"
            self._voice_detail = "Asistente de voz detenido."
            self._overlay.set_state("STOPPED")
            self._tray.update_status(voice_active=False, hotkey=settings.voice_hotkey)
            return {
                "running": False,
                "state": "STOPPED",
                "message": "Asistente de voz detenido correctamente.",
            }

        try:
            settings.validate_all()
            from src.interfaces.voice_bot import SteamVoiceBot

            shared_agent = self._get_or_create_agent()
            bot = SteamVoiceBot(
                agent=shared_agent,
                cfg=settings,
                game_memory=self._game_memory if settings.memory_enabled else None,
                game_resolver=self._game_resolver,
                on_status_change=self._on_voice_status,
                on_transcript=self._on_voice_transcript,
                on_audio_level=self._on_voice_audio_level,
                on_game_detected=self._on_voice_game_detected,
            )
            self._voice_bot_instance = bot

            def run_bot() -> None:
                try:
                    bot.start()
                except Exception as ex:
                    logger.error("Excepción en hilo de voz: %s", ex, exc_info=True)
                    self._on_voice_status("ERROR", str(ex))
                finally:
                    self._is_running = False

            self._is_running = True
            self._overlay.configure(
                enabled=settings.overlay_enabled,
                position=settings.overlay_position,
                hotkey=settings.voice_hotkey,
            )
            self._overlay.set_state("IDLE")
            self._tray.update_status(voice_active=True, hotkey=settings.voice_hotkey)
            self._voice_thread = threading.Thread(
                target=run_bot, name="steam-voice-main", daemon=True
            )
            self._voice_thread.start()

            hotkey = settings.voice_hotkey.upper()
            return {
                "running": True,
                "state": "IDLE",
                "message": f"Asistente activo ({bot.stt_backend}). Mantén [{hotkey}] para hablar.",
            }
        except Exception as e:
            self._is_running = False
            self._voice_bot_instance = None
            self._overlay.set_state("STOPPED")
            logger.error("Error al iniciar asistente de voz: %s", e, exc_info=True)
            return {
                "running": False,
                "state": "ERROR",
                "message": f"Error al iniciar: {str(e)}",
            }
