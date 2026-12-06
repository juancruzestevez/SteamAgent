"""
Herramientas de integración con Steam (Web API + detección local + acciones).

Define funciones y ``StructuredTool`` con esquemas Pydantic para Tool Calling
nativo, soportando inyección de ``SteamAPI`` y control de permisos para acciones
locales (``steam://``).
"""

from __future__ import annotations

import logging
import random
from datetime import datetime, timezone
from typing import Literal

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from src.api.local_steam import (
    get_active_window_info,
    get_installed_games,
    launch_steam_uri,
)
from src.api.steam_client import SteamAPI

logger = logging.getLogger(__name__)

_steam_api: SteamAPI | None = None


def _get_steam_api() -> SteamAPI:
    """Inicialización perezosa de la instancia de SteamAPI por defecto."""
    global _steam_api
    if _steam_api is None:
        _steam_api = SteamAPI()
    return _steam_api


def reset_steam_api_cache() -> None:
    """Reinicia el cliente cacheado (útil tras recargar credenciales en la GUI)."""
    global _steam_api
    _steam_api = None


# ------------------------------------------------------------------
# Esquemas Pydantic de entrada
# ------------------------------------------------------------------
class EmptyInput(BaseModel):
    """Herramienta sin parámetros obligatorios."""


class GameNameInput(BaseModel):
    game_name: str = Field(
        ...,
        description="Nombre del juego en Steam (ej: 'Elden Ring', 'Hades').",
    )


class StoreSearchInput(BaseModel):
    query: str = Field(
        ...,
        description="Nombre del juego a buscar en la Tienda de Steam.",
    )


class BacklogInput(BaseModel):
    only_installed: bool = Field(
        default=False,
        description="Si es True, filtra solo juegos del backlog que ya estén instalados localmente.",
    )


class GameNewsInput(BaseModel):
    game_name: str = Field(
        ...,
        description="Nombre del juego del cual consultar noticias o notas de parche.",
    )
    count: int = Field(
        default=3,
        ge=1,
        le=10,
        description="Cantidad de noticias o parches recientes a devolver (1 a 10).",
    )


class OpenSteamInput(BaseModel):
    action: Literal["launch_game", "open_store", "open_details", "open_downloads", "open_profile"] = Field(
        ...,
        description="Acción a ejecutar en el cliente local de Steam.",
    )
    game_name: str = Field(
        default="",
        description="Nombre del juego (requerido para launch_game, open_store u open_details).",
    )


# ------------------------------------------------------------------
# Implementación de herramientas
# ------------------------------------------------------------------
def get_profile_tool(query: str = "", *, api: SteamAPI | None = None) -> str:
    """Obtiene información del perfil de Steam."""
    logger.debug("Herramienta invocada: get_steam_profile")
    client = api or _get_steam_api()
    result = client.get_player_summary()
    if "error" in result:
        logger.error("Error al obtener perfil: %s", result["error"])
        return f"Error: {result['error']}"
    logger.debug("Perfil obtenido: %s", result.get("personaname", "N/A"))
    state_labels = {
        0: "⚫ Desconectado",
        1: "🟢 Conectado",
        2: "🔴 Ocupado",
        3: "🟡 Ausente",
        4: "💤 Durmiendo",
        5: "🔄 Buscando intercambiar",
        6: "🎮 Buscando jugar",
    }
    state = state_labels.get(result.get("personastate", 0), "⚫ Desconectado")
    return (
        "Información del Perfil:\n"
        f"- Nombre: {result.get('personaname', 'N/A')}\n"
        f"- Estado: {state}\n"
        f"- Perfil: {result.get('profileurl', 'N/A')}\n"
        f"- País: {result.get('loccountrycode', 'N/A')}"
    )


def get_games_tool(query: str = "", *, api: SteamAPI | None = None) -> str:
    """Obtiene la lista de juegos más jugados del usuario."""
    logger.debug("Herramienta invocada: get_steam_games")
    client = api or _get_steam_api()
    result = client.get_owned_games()
    if "error" in result:
        logger.error("Error al obtener juegos: %s", result["error"])
        return f"Error: {result['error']}"
    games = sorted(
        result.get("games", []),
        key=lambda x: x.get("playtime_forever", 0),
        reverse=True,
    )
    top_games = games[:10]
    logger.debug(
        "Juegos obtenidos: %d total, mostrando top 10", result.get("game_count", 0)
    )
    response = f"Total de juegos: {result.get('game_count', 0)}\n\nTop 10 juegos más jugados:\n"
    for i, game in enumerate(top_games, 1):
        hours = game.get("playtime_forever", 0) / 60
        response += f"{i}. {game.get('name', 'N/A')} - {hours:.1f} horas\n"
    return response


def get_achievements_tool(game_name: str, *, api: SteamAPI | None = None) -> str:
    """Obtiene progreso de logros, últimos desbloqueados y próximos recomendados que faltan."""
    logger.debug("Herramienta invocada: get_steam_achievements (juego='%s')", game_name)
    client = api or _get_steam_api()
    owned_games = client.get_owned_games()
    if "error" in owned_games:
        logger.error("Error al obtener juegos para logros: %s", owned_games["error"])
        return f"Error: {owned_games['error']}"

    game_found = client.search_game_by_name(game_name, owned_games.get("games", []))
    if not game_found:
        logger.warning("Juego no encontrado para logros: '%s'", game_name)
        return f"No se encontró el juego '{game_name}' en tu biblioteca."

    app_id = game_found["appid"]
    result = client.get_player_achievements(app_id)
    if "error" in result:
        logger.error("Error al obtener logros de '%s': %s", game_name, result["error"])
        return f"Error: {result['error']}"

    achievements = result.get("achievements", [])
    if not achievements:
        return f"El juego '{game_found['name']}' no tiene logros registrados."

    # Enriquecer con nombres legibles/descripciones del esquema y rareza global
    schema = client.get_schema_for_game(app_id)
    schema_map: dict[str, dict] = {}
    if isinstance(schema, dict) and "error" not in schema:
        for item in schema.get("availableGameStats", {}).get("achievements", []):
            if "name" in item:
                schema_map[item["name"]] = item

    global_pcts = client.get_global_achievement_percentages(app_id)

    def _display_name(ach: dict) -> str:
        apiname = ach.get("apiname") or ach.get("name", "N/A")
        meta = schema_map.get(apiname, {})
        return ach.get("name") if ach.get("name") and ach.get("name") != apiname else meta.get("displayName", apiname)

    def _description(ach: dict) -> str:
        apiname = ach.get("apiname") or ach.get("name", "")
        meta = schema_map.get(apiname, {})
        return ach.get("description") or meta.get("description", "")

    unlocked_list = [a for a in achievements if a.get("achieved") == 1]
    locked_list = [a for a in achievements if a.get("achieved") != 1]
    unlocked = len(unlocked_list)
    total = len(achievements)
    pct_done = (unlocked / total * 100) if total else 0.0

    lines = [f"🏆 Logros de {game_found['name']}: {unlocked}/{total} ({pct_done:.1f}%)"]

    recent = sorted(unlocked_list, key=lambda x: x.get("unlocktime", 0), reverse=True)[:5]
    if recent:
        lines.append("\nÚltimos desbloqueados:")
        for ach in recent:
            lines.append(f"✅ {_display_name(ach)}")

    if locked_list:
        # Ordenar los faltantes de más común (más accesible) a más raro
        locked_sorted = sorted(
            locked_list,
            key=lambda a: global_pcts.get(a.get("apiname") or a.get("name", ""), -1.0),
            reverse=True,
        )[:5]
        lines.append("\nPróximos logros recomendados que te faltan (de más común a más raro):")
        for ach in locked_sorted:
            apiname = ach.get("apiname") or ach.get("name", "")
            g_pct = global_pcts.get(apiname)
            pct_str = f" [{g_pct:.1f}% de jugadores]" if g_pct is not None else ""
            desc = _description(ach)
            desc_str = f" — {desc}" if desc else ""
            lines.append(f"⬜ {_display_name(ach)}{pct_str}{desc_str}")
    else:
        lines.append("\n🎉 ¡Felicidades! Ya tienes el 100% de los logros de este juego.")

    return "\n".join(lines)


def get_current_game_tool(query: str = "", *, api: SteamAPI | None = None) -> str:
    """Detecta el juego actual combinando Steam Web API y detección local de ventana."""
    logger.debug("Herramienta invocada: get_current_game")
    client = api or _get_steam_api()
    result = client.get_player_summary()

    if "error" not in result:
        game_title = result.get("gameextrainfo")
        game_id = result.get("gameid")
        if game_title:
            logger.debug("Juego actual detectado vía Steam API: %s", game_title)
            return (
                f"🎮 El usuario está jugando actualmente a: '{game_title}' "
                f"(AppID: {game_id}). Usa esta información para darle contexto."
            )

    # Fallback: detección local de la ventana activa (funciona en modo Invisible / juegos No-Steam)
    local_win = get_active_window_info()
    if local_win and local_win.get("is_valid_title"):
        title = local_win["title"]
        installed = get_installed_games()
        for game in installed:
            if game["name"].lower() in title.lower():
                return (
                    f"🎮 Juego detectado localmente en primer plano: '{game['name']}' "
                    f"(AppID: {game['appid']})."
                )
        return (
            f"Steam API no reporta juego activo, pero la ventana en primer plano es: '{title}'."
        )

    if "error" in result:
        logger.error("Error al obtener perfil para el juego actual: %s", result["error"])
        return f"Error: {result['error']}"

    logger.debug("El usuario no está jugando a nada")
    return "El usuario no está jugando a ningún juego en este momento o su perfil está oculto."


def get_backlog_tool(
    query: str = "",
    only_installed: bool = False,
    *,
    api: SteamAPI | None = None,
) -> str:
    """Obtiene una muestra de juegos pendientes (< 1h jugada) del usuario."""
    logger.debug("Herramienta invocada: get_backlog (only_installed=%s)", only_installed)
    client = api or _get_steam_api()
    data = client.get_owned_games()

    if "error" in data:
        return f"Error: {data['error']}"

    games = data.get("games", [])
    if not games:
        return "El usuario no tiene juegos en su biblioteca."

    backlog = [g for g in games if g.get("playtime_forever", 0) < 60]

    if only_installed:
        installed_ids = {g["appid"] for g in get_installed_games()}
        if installed_ids:
            backlog = [g for g in backlog if g.get("appid") in installed_ids]

    if not backlog:
        if only_installed:
            return "No se encontraron juegos pendientes (<1h) instalados actualmente en disco."
        return "¡Increíble! El usuario ha jugado más de una hora a todos los juegos de su biblioteca."

    backlog.sort(key=lambda x: x.get("playtime_forever", 0))
    sample = random.sample(backlog, min(15, len(backlog)))

    scope_label = "instalados " if only_installed else ""
    response = (
        f"Juegos pendientes {scope_label}en la biblioteca (menos de 1h jugada). "
        f"Total encontrados: {len(backlog)}\nAquí hay una muestra:\n"
    )
    for game in sample:
        playtime = game.get("playtime_forever", 0)
        time_str = f"{playtime} min" if playtime > 0 else "Nunca jugado"
        response += f"- {game.get('name', 'Desconocido')} ({time_str})\n"

    return response


def get_installed_games_tool() -> str:
    """Lista los juegos de Steam instalados actualmente en los discos locales."""
    logger.debug("Herramienta invocada: get_installed_games")
    installed = get_installed_games()
    if not installed:
        return "No se detectó una instalación local de Steam o no hay juegos instalados."

    lines = [f"💾 Juegos instalados localmente ({len(installed)} en total):"]
    for game in installed[:40]:
        size = f" ({game['size_gb']} GB)" if game.get("size_gb") else ""
        lines.append(f"- {game['name']} [AppID: {game['appid']}]{size}")
    if len(installed) > 40:
        lines.append(f"... y {len(installed) - 40} juegos más.")
    return "\n".join(lines)


def get_store_info_tool(query: str, *, api: SteamAPI | None = None) -> str:
    """Busca información de un juego en la tienda de Steam."""
    logger.debug("Herramienta invocada: get_store_info, query: %s", query)
    client = api or _get_steam_api()

    search_result = client.search_store_game(query)
    if "error" in search_result:
        return f"Error al buscar en la tienda: {search_result['error']}"

    items = search_result.get("items", [])
    if not items:
        return f"No se encontró el juego '{query}' en la tienda de Steam."

    best_match = items[0]
    appid = best_match.get("id")
    if not appid:
        return f"Se encontraron resultados pero no se pudo determinar el AppID para '{query}'."

    details_result = client.get_store_app_details(appid)
    if "error" in details_result:
        return f"Error al obtener detalles del juego: {details_result['error']}"

    app_data = details_result.get(str(appid), {})
    if not app_data.get("success"):
        return "No se pudo obtener la información detallada del juego en la tienda."

    data = app_data.get("data", {})
    name = data.get("name", "Desconocido")
    desc = data.get("short_description", "")

    if data.get("is_free"):
        price_str = "Gratis (Free to Play)"
    else:
        price_overview = data.get("price_overview")
        if price_overview:
            price = price_overview.get("final_formatted", "No disponible")
            discount = price_overview.get("discount_percent", 0)
            price_str = f"{price} (-{discount}%)" if discount > 0 else price
        else:
            price_str = "Gratis o no disponible"

    platforms = data.get("platforms", {})
    plats = [
        label
        for key, label in (("windows", "Windows"), ("mac", "Mac"), ("linux", "Linux"))
        if platforms.get(key)
    ]
    categories = [cat.get("description", "") for cat in data.get("categories", [])][:5]
    metacritic = data.get("metacritic", {}).get("score")
    meta_line = f"\n⭐ Metacritic: {metacritic}/100" if metacritic else ""

    return (
        f"🎮 {name} (AppID: {appid})\n"
        f"💰 Precio: {price_str}\n"
        f"💻 Plataformas: {', '.join(plats)}\n"
        f"🏷️ Categorías: {', '.join(categories)}"
        f"{meta_line}\n\n"
        f"📝 Descripción: {desc}"
    )


def get_game_news_tool(
    game_name: str, count: int = 3, *, api: SteamAPI | None = None
) -> str:
    """Obtiene las últimas noticias y notas de parche de un juego en Steam."""
    logger.debug("Herramienta invocada: get_game_news (juego='%s')", game_name)
    client = api or _get_steam_api()

    appid: int | None = None
    resolved_name = game_name

    owned = client.get_owned_games()
    if "error" not in owned:
        match = client.search_game_by_name(game_name, owned.get("games", []))
        if match:
            appid = match.get("appid")
            resolved_name = match.get("name", game_name)

    if appid is None:
        store_res = client.search_store_game(game_name)
        items = store_res.get("items", []) if "error" not in store_res else []
        if items:
            appid = items[0].get("id")
            resolved_name = items[0].get("name", game_name)

    if appid is None:
        return f"No se pudo encontrar el juego '{game_name}' para consultar sus noticias."

    news_data = client.get_news_for_app(appid, count=count)
    if "error" in news_data:
        return f"Error al obtener noticias: {news_data['error']}"

    news_items = news_data.get("newsitems", [])
    if not news_items:
        return f"No hay noticias recientes para '{resolved_name}'."

    lines = [f"📰 Últimas noticias y parches de {resolved_name}:"]
    for item in news_items:
        ts = item.get("date", 0)
        date_str = (
            datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
            if ts
            else "Fecha desconocida"
        )
        title = item.get("title", "Sin título")
        contents = item.get("contents", "").replace("\n", " ").strip()
        if len(contents) > 300:
            contents = contents[:300] + "..."
        lines.append(f"\n- [{date_str}] {title}\n  {contents}")

    return "\n".join(lines)


def open_in_steam_tool(
    action: str,
    game_name: str = "",
    *,
    api: SteamAPI | None = None,
) -> str:
    """Ejecuta una acción de navegación o lanzamiento en el cliente local de Steam."""
    logger.debug("Herramienta invocada: open_in_steam (action=%s, game=%s)", action, game_name)

    if action == "open_downloads":
        _, msg = launch_steam_uri("steam://open/downloads")
        return msg
    if action == "open_profile":
        _, msg = launch_steam_uri("steam://url/SteamIDMyProfile")
        return msg

    if not game_name.strip():
        return f"Debes indicar el nombre del juego para la acción '{action}'."

    appid: int | None = None
    resolved_name = game_name

    # Primero buscar en juegos instalados localmente (instantáneo)
    installed = get_installed_games()
    for g in installed:
        if g["name"].lower() == game_name.strip().lower():
            appid = g["appid"]
            resolved_name = g["name"]
            break
    if appid is None:
        for g in installed:
            if game_name.strip().lower() in g["name"].lower():
                appid = g["appid"]
                resolved_name = g["name"]
                break

    # Si no está instalado localmente, buscar en la biblioteca o tienda
    if appid is None:
        client = api or _get_steam_api()
        owned = client.get_owned_games()
        if "error" not in owned:
            match = client.search_game_by_name(game_name, owned.get("games", []))
            if match:
                appid = match.get("appid")
                resolved_name = match.get("name", game_name)
        if appid is None and action == "open_store":
            store_res = client.search_store_game(game_name)
            items = store_res.get("items", []) if "error" not in store_res else []
            if items:
                appid = items[0].get("id")
                resolved_name = items[0].get("name", game_name)

    if appid is None:
        return f"No se encontró el juego '{game_name}' para abrirlo en Steam."

    uri_map = {
        "launch_game": f"steam://rungameid/{appid}",
        "open_store": f"steam://store/{appid}",
        "open_details": f"steam://nav/games/details/{appid}",
    }
    uri = uri_map.get(action)
    if not uri:
        return f"Acción desconocida: '{action}'."

    ok, msg = launch_steam_uri(uri)
    if ok:
        return f"✅ {msg} ({resolved_name})"
    return f"❌ {msg}"


# ------------------------------------------------------------------
# Registro de herramientas para el agente
# ------------------------------------------------------------------
def get_steam_tools(
    steam_api: SteamAPI | None = None,
    *,
    allow_actions: bool = True,
    include_local: bool = True,
) -> list[StructuredTool]:
    """Devuelve las herramientas de Steam configuradas para Tool Calling nativo."""
    tools: list[StructuredTool] = [
        StructuredTool.from_function(
            func=lambda: get_profile_tool("", api=steam_api),
            name="get_steam_profile",
            description="Obtiene información del perfil del usuario de Steam (nombre, estado, país).",
            args_schema=EmptyInput,
        ),
        StructuredTool.from_function(
            func=lambda: get_games_tool("", api=steam_api),
            name="get_steam_games",
            description="Obtiene la lista de los 10 juegos más jugados y horas del usuario en Steam.",
            args_schema=EmptyInput,
        ),
        StructuredTool.from_function(
            func=lambda only_installed=False: get_backlog_tool(
                "", only_installed=only_installed, api=steam_api
            ),
            name="get_steam_backlog",
            description=(
                "Obtiene una muestra de juegos que el usuario posee pero con menos de 1 hora jugada. "
                "Útil para recomendar qué jugar de su biblioteca. Puede filtrarse a solo juegos instalados."
            ),
            args_schema=BacklogInput,
        ),
        StructuredTool.from_function(
            func=lambda game_name: get_achievements_tool(game_name, api=steam_api),
            name="get_steam_achievements",
            description=(
                "Obtiene el progreso de logros de un juego, últimos desbloqueados y los próximos "
                "logros recomendados que faltan ordenados por facilidad/porcentaje global."
            ),
            args_schema=GameNameInput,
        ),
        StructuredTool.from_function(
            func=lambda: get_current_game_tool("", api=steam_api),
            name="get_current_game",
            description="Detecta a qué juego está jugando el usuario en este momento.",
            args_schema=EmptyInput,
        ),
        StructuredTool.from_function(
            func=lambda query: get_store_info_tool(query, api=steam_api),
            name="get_store_info",
            description="Busca un juego en la Tienda de Steam para ver precio, descuentos, Metacritic y plataformas.",
            args_schema=StoreSearchInput,
        ),
        StructuredTool.from_function(
            func=lambda game_name, count=3: get_game_news_tool(
                game_name, count=count, api=steam_api
            ),
            name="get_game_news",
            description="Consulta las últimas noticias y notas de parche (patch notes) oficiales de un juego en Steam.",
            args_schema=GameNewsInput,
        ),
    ]

    if include_local:
        tools.append(
            StructuredTool.from_function(
                func=get_installed_games_tool,
                name="get_installed_games",
                description="Lista los juegos de Steam instalados actualmente en el disco duro del usuario.",
                args_schema=EmptyInput,
            )
        )

    if allow_actions:
        tools.append(
            StructuredTool.from_function(
                func=lambda action, game_name="": open_in_steam_tool(
                    action=action, game_name=game_name, api=steam_api
                ),
                name="open_in_steam",
                description=(
                    "Ejecuta una acción real en el cliente local de Steam: lanzar un juego ('launch_game'), "
                    "abrir su página de tienda ('open_store'), ver sus detalles en biblioteca ('open_details'), "
                    "abrir descargas ('open_downloads') o el perfil ('open_profile')."
                ),
                args_schema=OpenSteamInput,
            )
        )

    return tools
