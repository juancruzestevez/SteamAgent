"""
Integración local con el cliente de Steam y el sistema operativo.

Permite:
- Detectar los juegos instalados localmente leyendo ``libraryfolders.vdf`` y
  ``appmanifest_*.acf`` sin depender de internet.
- Detectar la ventana activa y el monitor donde corre el juego (Windows).
- Lanzar URIs ``steam://`` de forma segura con lista blanca estricta.
"""

from __future__ import annotations

import logging
import os
import re
import sys
import webbrowser
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_VDF_KV_RE = re.compile(r'"([^"]+)"\s+"([^"]*)"')

# Lista blanca estricta de URIs steam:// permitidas
_ALLOWED_STEAM_URI_PATTERNS = (
    re.compile(r"^steam://rungameid/\d+$"),
    re.compile(r"^steam://store/\d+$"),
    re.compile(r"^steam://nav/games/details/\d+$"),
    re.compile(r"^steam://open/(games|downloads|friends|settings|bigpicture|store)$"),
    re.compile(r"^steam://url/(SteamIDMyProfile|StoreFrontPage|CommunityHome)$"),
)

# Ventanas del sistema/navegadores que no se consideran juegos activos
_IGNORED_WINDOW_TITLES = {
    "",
    "program manager",
    "task switching",
    "steamagent desktop — ai gaming companion",
    "steamagent desktop - ai gaming companion",
}


def find_steam_root() -> Path | None:
    """Intenta localizar el directorio de instalación de Steam en el sistema."""
    candidates: list[Path] = []

    if sys.platform == "win32":
        try:
            import winreg  # type: ignore[import-not-found]

            for hive, subkey in (
                (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam"),
            ):
                try:
                    with winreg.OpenKey(hive, subkey) as key:
                        for value_name in ("SteamPath", "InstallPath"):
                            try:
                                val, _ = winreg.QueryValueEx(key, value_name)
                                if val:
                                    candidates.append(Path(val))
                            except OSError:
                                continue
                except OSError:
                    continue
        except ImportError:
            pass

        candidates.extend(
            [
                Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Steam",
                Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Steam",
            ]
        )
    elif sys.platform == "darwin":
        candidates.append(Path.home() / "Library/Application Support/Steam")
    else:
        candidates.extend(
            [
                Path.home() / ".local/share/Steam",
                Path.home() / ".steam/steam",
                Path.home() / ".var/app/com.valvesoftware.Steam/.local/share/Steam",
            ]
        )

    for path in candidates:
        if path.exists() and (path / "steamapps").exists():
            return path
    return None


def parse_library_folders(vdf_content: str) -> list[Path]:
    """Extrae las rutas de bibliotecas de Steam desde el contenido de ``libraryfolders.vdf``."""
    paths: list[Path] = []
    seen: set[str] = set()
    for key, val in _VDF_KV_RE.findall(vdf_content):
        if key.lower() == "path" and val:
            normalized = val.replace("\\\\", "\\")
            if normalized not in seen:
                seen.add(normalized)
                paths.append(Path(normalized))
    return paths


def parse_app_manifest(acf_content: str) -> dict[str, Any] | None:
    """Extrae metadatos básicos de un archivo ``appmanifest_*.acf``."""
    kv = dict(_VDF_KV_RE.findall(acf_content))
    appid_raw = kv.get("appid")
    name = kv.get("name")
    if not appid_raw or not appid_raw.isdigit() or not name:
        return None

    size_bytes = int(kv["SizeOnDisk"]) if kv.get("SizeOnDisk", "").isdigit() else 0
    return {
        "appid": int(appid_raw),
        "name": name,
        "installdir": kv.get("installdir", ""),
        "size_gb": round(size_bytes / (1024**3), 2),
        "state_flags": kv.get("StateFlags", ""),
    }


def get_installed_games(steam_root: Path | None = None) -> list[dict[str, Any]]:
    """Devuelve la lista de juegos instalados localmente en todas las bibliotecas de Steam."""
    root = steam_root or find_steam_root()
    if root is None:
        return []

    library_paths: list[Path] = [root]
    vdf_file = root / "steamapps" / "libraryfolders.vdf"
    if vdf_file.exists():
        try:
            content = vdf_file.read_text(encoding="utf-8", errors="ignore")
            for lib in parse_library_folders(content):
                if lib not in library_paths:
                    library_paths.append(lib)
        except OSError as e:
            logger.debug("No se pudo leer libraryfolders.vdf: %s", e)

    games: dict[int, dict[str, Any]] = {}
    for lib in library_paths:
        steamapps = lib / "steamapps"
        if not steamapps.exists():
            continue
        for manifest_path in steamapps.glob("appmanifest_*.acf"):
            try:
                manifest = parse_app_manifest(
                    manifest_path.read_text(encoding="utf-8", errors="ignore")
                )
                if manifest:
                    # Filtrar herramientas internas comunes (Steamworks Common Redistributables)
                    if manifest["appid"] == 228980:
                        continue
                    manifest["library_path"] = str(lib)
                    games[manifest["appid"]] = manifest
            except OSError:
                continue

    return sorted(games.values(), key=lambda g: g["name"].lower())


def get_active_window_info() -> dict[str, Any] | None:
    """Devuelve información de la ventana en primer plano (título y centro x/y) en Windows."""
    if sys.platform != "win32":
        return None

    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None

        length = user32.GetWindowTextLengthW(hwnd)
        title = ""
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()

        rect = wintypes.RECT()
        center = None
        if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            center = ((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)

        return {
            "title": title,
            "is_valid_title": title.lower() not in _IGNORED_WINDOW_TITLES,
            "center": center,
        }
    except Exception as e:
        logger.debug("No se pudo inspeccionar la ventana activa: %s", e)
        return None


def detect_active_monitor_index(monitors: list[dict[str, int]]) -> int:
    """Determina el índice del monitor (para ``mss``) que contiene la ventana activa.

    Devuelve ``1`` (monitor principal) como fallback seguro.
    """
    if len(monitors) <= 2:
        return 1 if len(monitors) > 1 else 0

    win = get_active_window_info()
    if not win or not win.get("center"):
        return 1

    cx, cy = win["center"]
    for idx in range(1, len(monitors)):
        m = monitors[idx]
        left = m.get("left", 0)
        top = m.get("top", 0)
        right = left + m.get("width", 0)
        bottom = top + m.get("height", 0)
        if left <= cx < right and top <= cy < bottom:
            return idx
    return 1


def is_valid_steam_uri(uri: str) -> bool:
    """Valida que una URI ``steam://`` pertenezca a la lista blanca segura."""
    candidate = uri.strip()
    return any(pattern.match(candidate) for pattern in _ALLOWED_STEAM_URI_PATTERNS)


def launch_steam_uri(uri: str) -> tuple[bool, str]:
    """Abre una URI ``steam://`` validada en el cliente local de Steam."""
    cleaned = uri.strip()
    if not is_valid_steam_uri(cleaned):
        return False, f"URI de Steam no permitida por seguridad: '{cleaned}'"

    try:
        if sys.platform == "win32":
            os.startfile(cleaned)  # type: ignore[attr-defined]
        else:
            webbrowser.open(cleaned)
        logger.info("URI de Steam ejecutada: %s", cleaned)
        return True, f"Acción ejecutada en Steam: {cleaned}"
    except Exception as e:
        logger.error("Error al abrir URI de Steam '%s': %s", cleaned, e)
        return False, f"No se pudo abrir Steam ({cleaned}): {e}"
