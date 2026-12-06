"""
Resolución centralizada de rutas para ejecución desde código fuente y ejecutable (PyInstaller).

Separa claramente:
- ``get_bundle_root()``: recursos de solo lectura empaquetados (ej. ``index.html``),
  que en modo ``sys.frozen`` viven en ``sys._MEIPASS``.
- ``get_user_data_root()``: archivos persistentes y editables (``.env``, ``data/memory.db``,
  ``data/cache.db``, logs), que en modo portátil viven junto a ``SteamAgent.exe``
  con fallback automático a ``%LOCALAPPDATA%/SteamAgent`` si la carpeta es de solo lectura.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def is_frozen() -> bool:
    """Indica si la aplicación se está ejecutando como ejecutable empaquetado (PyInstaller)."""
    return bool(getattr(sys, "frozen", False))


def _is_dir_writable(directory: Path) -> bool:
    """Comprueba de forma segura si el proceso actual puede escribir en ``directory``."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / ".steamagent_write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def get_bundle_root() -> Path:
    """Raíz de recursos estáticos empaquetados (templates HTML, assets)."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def get_user_data_root() -> Path:
    """Raíz persistente para ``.env`` y la carpeta ``data/``."""
    override = os.environ.get("STEAMAGENT_DATA_DIR", "").strip()
    if override:
        target = Path(override).expanduser().resolve()
        target.mkdir(parents=True, exist_ok=True)
        return target

    if is_frozen():
        exe_dir = Path(sys.executable).resolve().parent
        if _is_dir_writable(exe_dir):
            return exe_dir
        local_app_data = os.environ.get("LOCALAPPDATA")
        fallback = (
            Path(local_app_data) / "SteamAgent"
            if local_app_data
            else Path.home() / ".steamagent"
        )
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback

    return Path(__file__).resolve().parents[2]


def get_env_file() -> Path:
    """Ruta al archivo ``.env`` persistente del usuario."""
    return get_user_data_root() / ".env"


def get_data_dir() -> Path:
    """Ruta al directorio ``data/`` (SQLite de memoria, caché y logs)."""
    return get_user_data_root() / "data"


def get_template_path(filename: str = "index.html") -> Path:
    """Ruta al template HTML empaquetado de la interfaz de escritorio."""
    return get_bundle_root() / "src" / "ui" / "templates" / filename
