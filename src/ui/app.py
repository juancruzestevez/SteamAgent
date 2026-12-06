"""Punto de entrada de la aplicación de escritorio SteamAgent Desktop (PyWebView)."""

from __future__ import annotations

import logging
import sys

import webview

from src.config.logging_config import setup_logging
from src.config.paths import get_template_path
from src.config.settings import settings
from src.ui.api import BridgeAPI

logger = logging.getLogger(__name__)

INDEX_HTML = get_template_path("index.html")


def _select_gui_backend() -> str | None:
    """Elige el motor PyWebView óptimo por plataforma (sin forzar Qt en Windows)."""
    if sys.platform == "win32":
        return "edgechromium"
    if sys.platform == "darwin":
        return "cocoa"
    # En Linux permitir autodetección (gtk o qt según lo instalado)
    return None


def start_gui() -> None:
    """Inicia la ventana de escritorio con PyWebView conectada a BridgeAPI."""
    setup_logging(settings.log_level)
    logger.info("Iniciando SteamAgent Desktop...")

    api = BridgeAPI()

    window = webview.create_window(
        title="SteamAgent Desktop — AI Gaming Companion",
        url=str(INDEX_HTML),
        js_api=api,
        width=1040,
        height=720,
        min_size=(900, 620),
        resizable=True,
        frameless=True,
        background_color="#12161c",
    )

    api.set_window(window)
    api.start_tray()
    window.events.closing += api.handle_window_closing

    gui_backend = _select_gui_backend()
    try:
        if gui_backend:
            webview.start(gui=gui_backend, debug=False)
        else:
            webview.start(debug=False)
    except Exception as e:
        logger.warning(
            "No se pudo iniciar con backend '%s' (%s); probando autodetección...",
            gui_backend,
            e,
        )
        webview.start(debug=False)


if __name__ == "__main__":
    start_gui()
