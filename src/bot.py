"""Punto de entrada para el Bot de Discord de SteamAgent."""

from __future__ import annotations

import logging
import sys

from src.agent.brain import SteamAgent
from src.config.logging_config import setup_logging
from src.config.settings import settings
from src.interfaces.discord_bot import SteamDiscordBot

logger = logging.getLogger(__name__)


def main() -> None:
    setup_logging(settings.log_level)

    token = settings.discord_token
    if not token:
        print("❌ Error: No se encontró DISCORD_TOKEN en las variables de entorno.")
        print("Por favor, configura tu token en el archivo .env primero.")
        sys.exit(1)

    try:
        settings.validate_all()
        print("Inicializando el cerebro del agente (perfil seguro Discord)...")
        agent = SteamAgent(profile="discord")
    except Exception as e:
        logger.error("No se pudo inicializar el agente para Discord: %s", e)
        print(f"❌ Error de configuración: {e}")
        sys.exit(1)

    allowed_ids = settings.get_discord_allowed_user_ids()
    if not allowed_ids:
        logger.warning(
            "DISCORD_ALLOWED_USER_IDS no está configurado: cualquier usuario del servidor podrá consultar el bot."
        )

    print("Iniciando conexión con Discord...")
    bot = SteamDiscordBot(agent=agent, allowed_user_ids=allowed_ids)
    bot.run(token)


if __name__ == "__main__":
    main()
