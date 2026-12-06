"""
Configuración centralizada de SteamAgent.

Utiliza pydantic-settings para cargar variables de entorno desde el archivo
.env y validar la configuración bajo demanda o al iniciar el agente. Expone un
singleton ``settings`` recargable en caliente mediante ``settings.reload()``.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings

from src.config.paths import get_env_file, get_user_data_root

logger = logging.getLogger(__name__)

PROJECT_ROOT = get_user_data_root()
DEFAULT_ENV_FILE = get_env_file()

SUPPORTED_LLM_PROVIDERS = ("groq", "gemini", "openai", "anthropic")
VISION_CAPABLE_PROVIDERS = ("gemini", "openai", "anthropic", "groq")


def normalize_tts_rate(raw: str | None) -> str:
    """Normaliza la velocidad de voz de edge-tts al formato ``+N%`` / ``-N%``."""
    text = (raw or "+15%").strip().replace("%", "")
    try:
        val = int(float(text))
    except ValueError:
        return "+15%"
    val = max(-50, min(100, val))
    return f"+{val}%" if val >= 0 else f"{val}%"


class Settings(BaseSettings):
    """Configuración global de la aplicación.

    Los valores se cargan automáticamente desde variables de entorno y/o
    desde un archivo ``.env`` en la raíz del proyecto.
    """

    # --- Claves de Steam (validadas al conectar con Steam) ---
    steam_api_key: str = ""
    steam_user_id: str = ""
    steam_country_code: str = "AR"
    steam_language: str = "spanish"
    steam_api_timeout: float = 10.0

    # --- Discord (Opcional) ---
    discord_token: str | None = None
    discord_allowed_user_ids: str = ""

    # --- Claves de LLM (opcionales individualmente) ---
    groq_api_key: str | None = None
    google_api_key: str | None = None
    gemini_api_key: str | None = None
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None

    # --- Configuración del LLM ---
    llm_provider: str = "auto"
    """'auto' intenta groq → gemini → openai → anthropic."""
    llm_model_groq: str = "llama-3.3-70b-versatile"
    llm_model_gemini: str = "gemini-2.0-flash"
    llm_model_openai: str = "gpt-4o-mini"
    llm_model_anthropic: str = "claude-3-5-sonnet-latest"
    llm_temperature: float = 0.0

    # --- Configuración de Visión ---
    vision_provider: str = "auto"
    vision_model_groq: str = "meta-llama/llama-4-scout-17b-16e-instruct"
    vision_model_gemini: str = "gemini-2.0-flash"
    vision_model_openai: str = "gpt-4o-mini"
    vision_model_anthropic: str = "claude-3-5-sonnet-latest"

    # --- Comportamiento del Agente ---
    anti_spoiler_mode: bool = False
    allow_steam_actions: bool = True

    # --- Configuración de Voz ---
    voice_stt_provider: str = "auto"
    """'auto' intenta groq → faster_whisper → whisper."""
    voice_whisper_model: str = "base"
    voice_tts_voice: str = "es-MX-JorgeNeural"
    voice_tts_rate: str = "+15%"
    """Velocidad de habla para edge-tts (ej. '+0%', '+10%', '+15%', '+25%')."""
    voice_max_tokens: int = 200
    """Límite máximo de tokens de salida en modo voz para respuestas directas y ahorro."""
    voice_hotkey: str = "f9"
    voice_beep_enabled: bool = True

    # --- Indicador flotante (HUD Overlay) y segundo plano ---
    overlay_enabled: bool = True
    overlay_position: str = "top-right"
    close_to_tray: bool = True
    """Si es True, cerrar la ventana oculta la app en la bandeja del sistema."""

    # --- Caché y memoria ---
    cache_ttl_seconds: int = 300
    max_memory_messages: int = 10
    memory_enabled: bool = True
    memory_summarize_every: int = 8
    memory_voice_history_exchanges: int = 3
    memory_text_history_exchanges: int = 6

    # --- Logging ---
    log_level: str = "INFO"

    model_config = {
        "env_file": str(DEFAULT_ENV_FILE),
        "env_file_encoding": "utf-8",
        "extra": "ignore",
    }

    # ------------------------------------------------------------------
    # Normalización
    # ------------------------------------------------------------------
    @model_validator(mode="after")
    def _normalize_fields(self) -> Settings:
        """Normaliza alias y limpia cadenas vacías en las claves opcionales."""
        for attr in (
            "steam_api_key",
            "steam_user_id",
            "discord_token",
            "groq_api_key",
            "google_api_key",
            "gemini_api_key",
            "openai_api_key",
            "anthropic_api_key",
        ):
            val = getattr(self, attr)
            if isinstance(val, str):
                cleaned = val.strip()
                if attr in ("steam_api_key", "steam_user_id"):
                    setattr(self, attr, cleaned)
                else:
                    setattr(self, attr, cleaned or None)

        if not self.google_api_key and self.gemini_api_key:
            self.google_api_key = self.gemini_api_key

        self.llm_provider = (self.llm_provider or "auto").strip().lower()
        self.vision_provider = (self.vision_provider or "auto").strip().lower()
        self.voice_stt_provider = (self.voice_stt_provider or "auto").strip().lower()
        self.voice_tts_rate = normalize_tts_rate(self.voice_tts_rate)
        self.voice_max_tokens = max(60, min(600, int(self.voice_max_tokens or 200)))
        self.voice_hotkey = (self.voice_hotkey or "f9").strip().lower()
        self.steam_country_code = (self.steam_country_code or "AR").strip().upper()
        self.steam_language = (self.steam_language or "spanish").strip().lower()
        pos = (self.overlay_position or "top-right").strip().lower()
        self.overlay_position = pos if pos in ("top-right", "top-left", "bottom-right", "bottom-left") else "top-right"
        return self

    # ------------------------------------------------------------------
    # Recarga en caliente
    # ------------------------------------------------------------------
    def reload(self, env_file: str | Path | None = None) -> Settings:
        """Recarga la configuración desde el archivo ``.env`` en el mismo objeto."""
        target = str(env_file or DEFAULT_ENV_FILE)
        fresh = Settings(_env_file=target)
        for field_name in self.__class__.model_fields:
            setattr(self, field_name, getattr(fresh, field_name))
        logger.info("Configuración recargada desde %s", target)
        return self

    load_env = reload

    # ------------------------------------------------------------------
    # Validaciones explícitas (Fail-Fast donde corresponde)
    # ------------------------------------------------------------------
    def validate_steam(self) -> None:
        """Valida que existan las credenciales necesarias de Steam."""
        if not self.steam_api_key:
            raise ValueError(
                "STEAM_API_KEY no está definida. Configúrala en tu archivo .env o desde la GUI."
            )
        if not self.steam_user_id:
            raise ValueError(
                "STEAM_USER_ID no está definido. Configúralo en tu archivo .env o desde la GUI."
            )

    def validate_llm(self) -> None:
        """Valida que exista una API key válida para el proveedor LLM elegido."""
        provider = self.llm_provider.lower()
        key_map = {
            "groq": ("GROQ_API_KEY", self.groq_api_key),
            "gemini": ("GOOGLE_API_KEY / GEMINI_API_KEY", self.google_api_key),
            "openai": ("OPENAI_API_KEY", self.openai_api_key),
            "anthropic": ("ANTHROPIC_API_KEY", self.anthropic_api_key),
        }

        if provider == "auto":
            if not any(v for _, v in key_map.values()):
                raise ValueError(
                    "llm_provider='auto' requiere al menos una clave de LLM "
                    "(GROQ_API_KEY, GOOGLE_API_KEY, OPENAI_API_KEY o ANTHROPIC_API_KEY)."
                )
            return

        if provider not in key_map:
            raise ValueError(
                f"llm_provider='{self.llm_provider}' no es válido. "
                "Usa 'auto', 'groq', 'gemini', 'openai' o 'anthropic'."
            )

        env_name, val = key_map[provider]
        if not val:
            raise ValueError(
                f"Se seleccionó llm_provider='{provider}' pero {env_name} no está definida."
            )

    def validate_all(self) -> None:
        """Valida tanto credenciales de Steam como de LLM."""
        self.validate_steam()
        self.validate_llm()

    # ------------------------------------------------------------------
    # Helpers públicos
    # ------------------------------------------------------------------
    def get_api_key_for_provider(self, provider: str) -> str | None:
        p = provider.lower()
        mapping = {
            "groq": self.groq_api_key,
            "gemini": self.google_api_key,
            "openai": self.openai_api_key,
            "anthropic": self.anthropic_api_key,
        }
        return mapping.get(p)

    def get_model_for_provider(self, provider: str) -> str:
        p = provider.lower()
        mapping = {
            "groq": self.llm_model_groq,
            "gemini": self.llm_model_gemini,
            "openai": self.llm_model_openai,
            "anthropic": self.llm_model_anthropic,
        }
        return mapping.get(p, self.llm_model_groq)

    def get_vision_model_for_provider(self, provider: str) -> str:
        p = provider.lower()
        mapping = {
            "groq": self.vision_model_groq,
            "gemini": self.vision_model_gemini,
            "openai": self.vision_model_openai,
            "anthropic": self.vision_model_anthropic,
        }
        return mapping.get(p, self.vision_model_gemini)

    def get_active_provider(self) -> Literal["groq", "gemini", "openai", "anthropic"]:
        """Devuelve el proveedor de LLM activo según ``llm_provider`` y claves disponibles."""
        self.validate_llm()
        provider = self.llm_provider.lower()
        if provider in SUPPORTED_LLM_PROVIDERS:
            return provider  # type: ignore[return-value]

        for candidate in SUPPORTED_LLM_PROVIDERS:
            if self.get_api_key_for_provider(candidate):
                return candidate  # type: ignore[return-value]

        raise RuntimeError(
            "No se encontró ninguna clave de LLM válida para el modo 'auto'."
        )

    def get_active_model(self) -> str:
        return self.get_model_for_provider(self.get_active_provider())

    def get_active_api_key(self) -> str:
        provider = self.get_active_provider()
        key = self.get_api_key_for_provider(provider)
        if not key:
            raise RuntimeError(
                f"No se encontró API key para el proveedor activo '{provider}'."
            )
        return key

    def get_vision_provider(self) -> str:
        """Resuelve el mejor proveedor con capacidad de visión disponible."""
        vp = self.vision_provider.lower()
        if vp != "auto":
            if vp not in VISION_CAPABLE_PROVIDERS:
                raise ValueError(f"vision_provider='{vp}' no es válido.")
            if not self.get_api_key_for_provider(vp):
                raise ValueError(
                    f"vision_provider='{vp}' requiere su API key configurada en .env."
                )
            return vp

        try:
            active = self.get_active_provider()
        except ValueError:
            active = ""

        if active in ("gemini", "openai", "anthropic") and self.get_api_key_for_provider(active):
            return active

        for candidate in ("gemini", "openai", "anthropic", "groq"):
            if self.get_api_key_for_provider(candidate):
                return candidate

        raise RuntimeError(
            "No hay ningún proveedor de IA configurado con soporte de visión."
        )

    def get_discord_allowed_user_ids(self) -> set[int]:
        if not self.discord_allowed_user_ids:
            return set()
        result: set[int] = set()
        for raw in self.discord_allowed_user_ids.split(","):
            token = raw.strip()
            if token.isdigit():
                result.add(int(token))
        return result


# ======================================================================
# Singleton — importar como: from src.config.settings import settings
# ======================================================================
settings = Settings()
