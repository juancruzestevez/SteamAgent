"""
Configuración centralizada del sistema de logging para SteamAgent.

Configura salida a consola y archivo rotativo en ``data/steam_agent.log``,
silenciando loggers ruidosos de librerías de terceros.
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from src.config.paths import get_data_dir

LOG_DIR: Path = get_data_dir()
LOG_FILE: Path = LOG_DIR / "steam_agent.log"


def setup_logging(level: str | None = None, log_to_file: bool = True) -> logging.Logger:
    """Configura y devuelve el logger raíz del proyecto.

    Args:
        level: Nivel de logging deseado (DEBUG, INFO, WARNING, ERROR, CRITICAL).
               Si es ``None``, se intenta leer desde ``settings.log_level``.
        log_to_file: Si es ``True``, escribe logs rotativos en ``data/steam_agent.log``.

    Returns:
        Logger principal ``steam_agent``.
    """
    if level is None:
        try:
            from src.config.settings import settings

            level = settings.log_level
        except Exception:
            level = "INFO"

    log_level = getattr(logging, level.upper(), logging.INFO)

    log_format = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
    date_format = "%Y-%m-%d %H:%M:%S"
    formatter = logging.Formatter(log_format, datefmt=date_format)

    handlers: list[logging.Handler] = []

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    handlers.append(console_handler)

    if log_to_file:
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            file_handler = RotatingFileHandler(
                LOG_FILE,
                maxBytes=2 * 1024 * 1024,  # 2 MB
                backupCount=3,
                encoding="utf-8",
            )
            file_handler.setFormatter(formatter)
            handlers.append(file_handler)
        except OSError:
            # Si no se puede escribir en disco, continuar solo con consola
            pass

    logging.basicConfig(
        level=log_level,
        handlers=handlers,
        force=True,
    )

    noisy_loggers = [
        "httpx",
        "urllib3",
        "requests",
        "langchain",
        "langchain_core",
        "langchain_google_genai",
        "openai",
        "httpcore",
        "google",
        "google.generativeai",
        "grpc",
        "pynput",
        "whisper",
        "faster_whisper",
        "PIL",
        "discord.gateway",
        "discord.http",
    ]
    for logger_name in noisy_loggers:
        logging.getLogger(logger_name).setLevel(logging.WARNING)

    logger = logging.getLogger("steam_agent")
    logger.debug("Sistema de logging inicializado (nivel=%s)", level.upper())
    return logger
