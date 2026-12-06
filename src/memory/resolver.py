"""
Resolución bajo demanda del juego activo y semilla inicial perezosa desde Steam.

Diseñado para 0% CPU en reposo durante juegos pesados: nunca ejecuta polling
en segundo plano; solo inspecciona la ventana activa o el caché de Steam en el
momento exacto de una consulta de voz o al abrir un hilo de juego.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from src.api.local_steam import get_active_window_info, get_installed_games
from src.memory.game_memory import (
    GENERAL_DISPLAY_NAME,
    GENERAL_GAME_KEY,
    GameMemoryStore,
    build_game_key,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ResolvedGameContext:
    """Resultado de detectar el juego activo en el instante de una consulta."""

    game_key: str
    display_name: str
    app_id: int | None = None
    is_in_game: bool = False


class GameContextResolver:
    """Resuelve el juego activo bajo demanda y precarga datos iniciales de Steam."""

    def __init__(self, steam_api: Any | None = None) -> None:
        self._steam_api = steam_api

    def _get_api(self) -> Any | None:
        if self._steam_api is not None:
            return self._steam_api
        try:
            from src.config.settings import settings

            if not settings.steam_api_key or not settings.steam_user_id:
                return None
            from src.tools.steam import _get_steam_api

            return _get_steam_api()
        except Exception:
            return None

    def resolve_active_game(self) -> ResolvedGameContext:
        """Detecta el juego activo (<2ms local o caché 60s de Steam API)."""
        # 1. Detección instantánea en local (ventana activa vs juegos instalados)
        try:
            win = get_active_window_info()
            if win and win.get("is_valid_title"):
                title_low = str(win["title"]).lower()
                for game in get_installed_games():
                    g_name = str(game.get("name", "")).strip()
                    if g_name and g_name.lower() in title_low:
                        app_id = int(game["appid"])
                        return ResolvedGameContext(
                            game_key=build_game_key(g_name, app_id=app_id),
                            display_name=g_name,
                            app_id=app_id,
                            is_in_game=True,
                        )
        except Exception as e:
            logger.debug("Fallo en detección local de juego activo: %s", e)

        # 2. Fallback: Steam Web API (cacheada 60s en SQLite)
        api = self._get_api()
        if api is not None:
            try:
                summary = api.get_player_summary()
                if isinstance(summary, dict) and "error" not in summary:
                    game_title = summary.get("gameextrainfo")
                    game_id_raw = summary.get("gameid")
                    if game_title:
                        app_id = (
                            int(game_id_raw)
                            if game_id_raw and str(game_id_raw).isdigit()
                            else None
                        )
                        return ResolvedGameContext(
                            game_key=build_game_key(str(game_title), app_id=app_id),
                            display_name=str(game_title),
                            app_id=app_id,
                            is_in_game=True,
                        )
            except Exception as e:
                logger.debug("No se pudo resolver juego desde Steam API: %s", e)

        return ResolvedGameContext(
            game_key=GENERAL_GAME_KEY,
            display_name=GENERAL_DISPLAY_NAME,
            app_id=None,
            is_in_game=False,
        )

    def seed_game_from_steam(
        self,
        store: GameMemoryStore,
        game_key: str,
        *,
        app_id: int | None = None,
        display_name: str | None = None,
    ) -> dict[str, Any] | None:
        """Precarga una sola vez horas jugadas y progreso de logros desde Steam API."""
        if game_key == GENERAL_GAME_KEY:
            return store.get_game_profile(game_key)

        api = self._get_api()
        if api is None:
            return store.get_game_profile(game_key)

        profile = store.get_game_profile(game_key)
        target_app_id = app_id or (profile["app_id"] if profile else None)
        target_name = display_name or (profile["display_name"] if profile else "")

        playtime_minutes: int | None = None
        achievements_summary: str | None = None

        try:
            owned = api.get_owned_games()
            if isinstance(owned, dict) and "error" not in owned:
                games = owned.get("games", [])
                match = None
                if target_app_id:
                    for g in games:
                        if g.get("appid") == target_app_id:
                            match = g
                            break
                if match is None and target_name:
                    match = api.search_game_by_name(target_name, games)
                if match is not None:
                    playtime_minutes = int(match.get("playtime_forever", 0) or 0)
                    if not target_app_id and match.get("appid"):
                        target_app_id = int(match["appid"])
        except Exception as e:
            logger.debug("No se pudo leer tiempo jugado para '%s': %s", game_key, e)

        if target_app_id:
            try:
                ach_res = api.get_player_achievements(target_app_id)
                if isinstance(ach_res, dict) and "error" not in ach_res:
                    achs = ach_res.get("achievements", [])
                    if achs:
                        unlocked = sum(1 for a in achs if a.get("achieved") == 1)
                        total = len(achs)
                        pct = (unlocked / total * 100.0) if total else 0.0
                        achievements_summary = f"{unlocked}/{total} ({pct:.0f}%)"
            except Exception as e:
                logger.debug("No se pudo leer logros para '%s': %s", game_key, e)

        if playtime_minutes is not None or achievements_summary is not None:
            return store.update_game_profile(
                game_key,
                playtime_minutes=playtime_minutes,
                achievements_summary=achievements_summary,
            )
        return profile
