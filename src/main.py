"""Punto de entrada CLI de SteamAgent."""

from __future__ import annotations

import logging
import sys

from src.agent.brain import SteamAgent
from src.config.logging_config import setup_logging
from src.config.settings import settings
from src.memory.game_memory import GameMemoryStore
from src.memory.resolver import GameContextResolver

logger = logging.getLogger(__name__)


def main() -> None:
    """Inicia la sesión interactiva por consola."""
    setup_logging(settings.log_level)

    print("🤖 SteamAgent — Consola Interactiva")
    print("   Comandos: /spoilers (alternar anti-spoilers) | /diario | /limpiar | salir\n")

    try:
        settings.validate_all()
        game_memory = GameMemoryStore() if settings.memory_enabled else None
        resolver = GameContextResolver()
        agent = SteamAgent(profile="full", game_memory=game_memory)
    except Exception as e:
        logger.error("Error al iniciar SteamAgent: %s", e)
        print(f"❌ No se pudo iniciar SteamAgent: {e}")
        sys.exit(1)

    print(f"🚀 Motor activo: {agent.provider.capitalize()} ({agent.model})\n")

    try:
        while True:
            user_input = input("\nTú: ").strip()
            if not user_input:
                continue
            if user_input.lower() in ("salir", "exit", "quit"):
                logger.info("Usuario finalizó la sesión")
                print("\n👋 ¡Hasta luego! Sesión finalizada.")
                break
            resolved = resolver.resolve_active_game()
            if user_input.lower() == "/diario":
                if game_memory is not None:
                    game_memory.ensure_game(
                        resolved.game_key, resolved.display_name, app_id=resolved.app_id
                    )
                    print("\n" + game_memory.format_journal_for_prompt(resolved.game_key))
                else:
                    print("Memoria por juego desactivada.")
                continue
            if user_input.lower() == "/limpiar":
                if game_memory is not None:
                    game_memory.clear_messages(resolved.game_key, keep_journal=True)
                agent.clear_memory()
                print(f"🧹 Historial limpiado para '{resolved.display_name}'.")
                continue
            if user_input.lower() == "/spoilers":
                agent.anti_spoiler_mode = not agent.anti_spoiler_mode
                estado = "ACTIVADO 🛡️" if agent.anti_spoiler_mode else "DESACTIVADO"
                print(f"Modo Anti-Spoilers: {estado}")
                continue

            if game_memory is not None:
                _, created = game_memory.ensure_game(
                    resolved.game_key, resolved.display_name, app_id=resolved.app_id
                )
                if created and resolved.is_in_game:
                    resolver.seed_game_from_steam(
                        game_memory,
                        resolved.game_key,
                        app_id=resolved.app_id,
                        display_name=resolved.display_name,
                    )

            response = agent.chat(
                user_input,
                game_key=resolved.game_key,
                game_name=resolved.display_name,
                app_id=resolved.app_id,
                source="text",
            )
            print(f"\nAgente: {response}")
    except (KeyboardInterrupt, EOFError):
        logger.info("Sesión interrumpida por el usuario")
        print("\n\n👋 ¡Hasta luego! Sesión finalizada.")


if __name__ == "__main__":
    main()
