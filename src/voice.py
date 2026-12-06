"""Punto de entrada para el modo Voz Local (STT/TTS) de SteamAgent."""

from __future__ import annotations

import logging
import sys

from src.config.logging_config import setup_logging
from src.config.settings import settings
from src.interfaces.voice_bot import SteamVoiceBot
from src.ui.overlay import OverlayManager

logger = logging.getLogger(__name__)


def main() -> None:
    setup_logging(settings.log_level)

    print("========================================")
    print("      STEAM AGENT - MODO VOZ (STT/TTS)  ")
    print("========================================")

    try:
        settings.validate_all()
    except Exception as e:
        print(f"❌ Error de configuración: {e}")
        sys.exit(1)

    overlay = OverlayManager(
        enabled=settings.overlay_enabled,
        position=settings.overlay_position,
        hotkey=settings.voice_hotkey,
    )

    def _on_status(state: str, detail: str) -> None:
        print(f"[{state}] {detail}")
        overlay.set_state(state)

    def _on_transcript(role: str, text: str) -> None:
        icon = "🗣️ Tú" if role == "user" else "🤖 Agente"
        print(f"{icon}: {text}")

    bot = SteamVoiceBot(
        on_status_change=_on_status,
        on_transcript=_on_transcript,
        on_audio_level=overlay.set_audio_level,
    )
    try:
        bot.start()
    except KeyboardInterrupt:
        print("\n👋 Deteniendo asistente de voz...")
        bot.stop()
    finally:
        overlay.stop()


if __name__ == "__main__":
    main()
