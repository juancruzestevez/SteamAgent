"""
Cliente HTTP para la Web API de Steam y endpoints públicos de la tienda.

Incluye reintentos automáticos con backoff, timeouts explícitos, caché SQLite
con claves independientes de la instancia y soporte de configuración inyectable.
"""

from __future__ import annotations

import logging
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from src.cache import cached
from src.config import settings

logger = logging.getLogger(__name__)


def _build_retry_session() -> requests.Session:
    """Construye una sesión ``requests`` con reintentos para errores transitorios."""
    session = requests.Session()
    retry = Retry(
        total=3,
        backoff_factor=0.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("GET",),
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update({"User-Agent": "SteamAgent/2.0"})
    return session


class SteamAPI:
    """Cliente para consumir la API Web de Steam y la API pública de la tienda."""

    def __init__(
        self,
        api_key: str | None = None,
        user_id: str | None = None,
        country_code: str | None = None,
        language: str | None = None,
        timeout: float | None = None,
    ) -> None:
        self.api_key = (api_key if api_key is not None else settings.steam_api_key).strip()
        self.user_id = (user_id if user_id is not None else settings.steam_user_id).strip()
        self.country_code = (country_code or settings.steam_country_code or "AR").upper()
        self.language = (language or settings.steam_language or "spanish").lower()
        self.timeout = float(timeout if timeout is not None else settings.steam_api_timeout)
        self.base_url = "https://api.steampowered.com"
        self._session = _build_retry_session()

        if not self.api_key:
            raise ValueError("STEAM_API_KEY no encontrada. Configura tu archivo .env")
        if not self.user_id:
            raise ValueError("STEAM_USER_ID no encontrado. Configura tu archivo .env")

    def _get(self, url: str, params: dict[str, Any] | None = None) -> requests.Response:
        """Wrapper HTTP centralizado con timeout explícito."""
        return self._session.get(url, params=params, timeout=self.timeout)

    def _make_request(self, endpoint: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Realiza una petición GET autenticada a la API de Steam."""
        req_params = dict(params) if params is not None else {}
        req_params["key"] = self.api_key
        logger.debug("Realizando petición GET a %s", endpoint)
        try:
            response = self._get(f"{self.base_url}{endpoint}", params=req_params)
            response.raise_for_status()
            logger.debug("Respuesta exitosa de %s (status %d)", endpoint, response.status_code)
            return response.json()
        except requests.exceptions.RequestException as e:
            logger.error("Error en petición a %s: %s", endpoint, e)
            return {"error": f"Error al conectar con Steam API: {str(e)}"}

    @cached(ttl=60, key_prefix="steam_", include_attrs=("user_id",))
    def get_player_summary(self, steam_id: str | None = None) -> dict[str, Any]:
        """Obtiene el resumen del perfil de un jugador."""
        target_id = steam_id or self.user_id
        endpoint = "/ISteamUser/GetPlayerSummaries/v2/"
        params = {"steamids": target_id}
        logger.debug("Obteniendo resumen del jugador %s", target_id)
        result = self._make_request(endpoint, params)
        if "error" in result:
            return result
        players = result.get("response", {}).get("players", [])
        if not players:
            logger.error("No se encontró información del jugador %s", target_id)
            return {"error": "No se encontró información del jugador"}
        return players[0]

    @cached(ttl=300, key_prefix="steam_", include_attrs=("user_id",))
    def get_owned_games(
        self, steam_id: str | None = None, include_free: bool = False
    ) -> dict[str, Any]:
        """Obtiene la lista de juegos del usuario."""
        target_id = steam_id or self.user_id
        endpoint = "/IPlayerService/GetOwnedGames/v1/"
        params = {
            "steamid": target_id,
            "include_appinfo": 1,
            "include_played_free_games": 1 if include_free else 0,
        }
        logger.debug("Obteniendo juegos del usuario %s", target_id)
        result = self._make_request(endpoint, params)
        return result.get("response", {}) if "error" not in result else result

    def get_player_achievements(
        self, app_id: int, steam_id: str | None = None
    ) -> dict[str, Any]:
        """Obtiene los logros de un juego para el jugador."""
        target_id = steam_id or self.user_id
        endpoint = "/ISteamUserStats/GetPlayerAchievements/v1/"
        params = {"steamid": target_id, "appid": app_id, "l": self.language}
        logger.debug("Obteniendo logros del juego %d para %s", app_id, target_id)
        result = self._make_request(endpoint, params)
        return result.get("playerstats", {}) if "error" not in result else result

    @cached(ttl=3600, key_prefix="steam_", include_attrs=("language",))
    def get_schema_for_game(self, app_id: int) -> dict[str, Any]:
        """Obtiene el esquema del juego (nombres legibles y descripciones de logros)."""
        endpoint = "/ISteamUserStats/GetSchemaForGame/v2/"
        params = {"appid": app_id, "l": self.language}
        logger.debug("Obteniendo esquema del juego %d", app_id)
        result = self._make_request(endpoint, params)
        return result.get("game", {}) if "error" not in result else result

    @cached(ttl=3600, key_prefix="steam_")
    def get_global_achievement_percentages(self, app_id: int) -> dict[str, float]:
        """Obtiene el porcentaje global de desbloqueo de cada logro (apiname -> %)."""
        url = f"{self.base_url}/ISteamUserStats/GetGlobalAchievementPercentagesForApp/v2/"
        try:
            response = self._get(url, params={"gameid": app_id})
            response.raise_for_status()
            data = response.json()
            items = data.get("achievementpercentages", {}).get("achievements", [])
            return {
                item["name"]: float(item.get("percent", 0.0))
                for item in items
                if "name" in item
            }
        except (requests.RequestException, ValueError, KeyError) as e:
            logger.debug("No se pudieron obtener porcentajes globales para %d: %s", app_id, e)
            return {}

    @cached(ttl=600, key_prefix="steam_")
    def get_news_for_app(self, app_id: int, count: int = 5) -> dict[str, Any]:
        """Obtiene las últimas noticias y notas de parche de un juego."""
        url = f"{self.base_url}/ISteamNews/GetNewsForApp/v2/"
        try:
            response = self._get(
                url, params={"appid": app_id, "count": count, "maxlength": 600}
            )
            response.raise_for_status()
            return response.json().get("appnews", {})
        except requests.RequestException as e:
            logger.error("Error obteniendo noticias para appid %s: %s", app_id, e)
            return {"error": str(e)}

    def get_user_stats_for_game(
        self, app_id: int, steam_id: str | None = None
    ) -> dict[str, Any]:
        """Obtiene las estadísticas del usuario para un juego."""
        target_id = steam_id or self.user_id
        endpoint = "/ISteamUserStats/GetUserStatsForGame/v2/"
        params = {"steamid": target_id, "appid": app_id}
        logger.debug("Obteniendo stats del juego %d para %s", app_id, target_id)
        result = self._make_request(endpoint, params)
        return result.get("playerstats", {}) if "error" not in result else result

    @cached(ttl=300, key_prefix="steam_", include_attrs=("user_id",))
    def get_recently_played_games(self, steam_id: str | None = None) -> dict[str, Any]:
        """Obtiene los juegos jugados recientemente."""
        target_id = steam_id or self.user_id
        endpoint = "/IPlayerService/GetRecentlyPlayedGames/v1/"
        params = {"steamid": target_id, "count": 10}
        logger.debug("Obteniendo juegos recientes del usuario %s", target_id)
        result = self._make_request(endpoint, params)
        return result.get("response", {}) if "error" not in result else result

    def search_game_by_name(
        self, game_name: str, owned_games: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        """Busca un juego por nombre priorizando coincidencia exacta → prefijo → subcadena."""
        target = game_name.strip().lower()
        if not target:
            return None

        # 1. Coincidencia exacta
        for game in owned_games:
            if game.get("name", "").strip().lower() == target:
                return game

        # 2. Empieza por el término
        for game in owned_games:
            if game.get("name", "").strip().lower().startswith(target):
                return game

        # 3. Subcadena
        for game in owned_games:
            if target in game.get("name", "").lower():
                return game

        return None

    @cached(ttl=3600, key_prefix="store_", include_attrs=("language", "country_code"))
    def search_store_game(self, term: str) -> dict[str, Any]:
        """Busca un juego por nombre en la tienda pública de Steam."""
        url = "https://store.steampowered.com/api/storesearch/"
        try:
            response = self._get(
                url,
                params={"term": term, "l": self.language, "cc": self.country_code},
            )
            response.raise_for_status()
            return response.json()
        except requests.RequestException as e:
            logger.error("Error en storesearch para '%s': %s", term, e)
            return {"error": str(e)}

    @cached(ttl=3600, key_prefix="store_", include_attrs=("language", "country_code"))
    def get_store_app_details(self, appid: int) -> dict[str, Any]:
        """Obtiene los detalles públicos de la tienda para un juego específico."""
        url = "https://store.steampowered.com/api/appdetails"
        try:
            response = self._get(
                url,
                params={"appids": appid, "l": self.language, "cc": self.country_code},
            )
            response.raise_for_status()
            return response.json()
        except requests.RequestException as e:
            logger.error("Error en appdetails para appid %s: %s", appid, e)
            return {"error": str(e)}
