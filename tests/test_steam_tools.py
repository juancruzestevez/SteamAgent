from unittest.mock import MagicMock, patch

from src.tools.steam import (
    get_achievements_tool,
    get_backlog_tool,
    get_current_game_tool,
    get_game_news_tool,
    get_games_tool,
    get_installed_games_tool,
    get_profile_tool,
    get_store_info_tool,
    open_in_steam_tool,
)


@patch("src.tools.steam._get_steam_api")
def test_get_profile_tool_success(mock_get_api):
    mock_api = MagicMock()
    mock_api.get_player_summary.return_value = {
        "personaname": "Gamer123",
        "personastate": 1,
        "profileurl": "https://steamcommunity.com/id/gamer123",
        "loccountrycode": "AR",
    }
    mock_get_api.return_value = mock_api

    result = get_profile_tool("mi perfil")

    assert "Gamer123" in result
    assert "🟢 Conectado" in result
    assert "AR" in result


@patch("src.tools.steam._get_steam_api")
def test_get_profile_tool_error(mock_get_api):
    mock_api = MagicMock()
    mock_api.get_player_summary.return_value = {"error": "Usuario privado"}
    mock_get_api.return_value = mock_api

    result = get_profile_tool("mi perfil")
    assert "Error: Usuario privado" in result


@patch("src.tools.steam._get_steam_api")
def test_get_games_tool_success(mock_get_api):
    mock_api = MagicMock()
    mock_api.get_owned_games.return_value = {
        "game_count": 2,
        "games": [
            {"name": "Juego Nuevo", "playtime_forever": 120},
            {"name": "Juego Viejo", "playtime_forever": 600},
        ],
    }
    mock_get_api.return_value = mock_api

    result = get_games_tool("mis juegos")

    assert "Total de juegos: 2" in result
    assert "1. Juego Viejo - 10.0 horas" in result
    assert "2. Juego Nuevo - 2.0 horas" in result


@patch("src.tools.steam._get_steam_api")
def test_get_achievements_tool_shows_missing_sorted(mock_get_api):
    mock_api = MagicMock()
    mock_api.get_owned_games.return_value = {
        "games": [{"appid": 1245620, "name": "Elden Ring"}]
    }
    mock_api.search_game_by_name.return_value = {"appid": 1245620, "name": "Elden Ring"}
    mock_api.get_player_achievements.return_value = {
        "achievements": [
            {"apiname": "ACH_DONE", "achieved": 1, "unlocktime": 1700000000},
            {"apiname": "ACH_RARE", "achieved": 0, "unlocktime": 0},
            {"apiname": "ACH_EASY", "achieved": 0, "unlocktime": 0},
        ]
    }
    mock_api.get_schema_for_game.return_value = {
        "availableGameStats": {
            "achievements": [
                {"name": "ACH_DONE", "displayName": "Primer Paso", "description": "Inicia el juego"},
                {"name": "ACH_RARE", "displayName": "Dios Secreto", "description": "Derrota al jefe oculto"},
                {"name": "ACH_EASY", "displayName": "Herrero", "description": "Mejora un arma"},
            ]
        }
    }
    mock_api.get_global_achievement_percentages.return_value = {
        "ACH_EASY": 68.4,
        "ACH_RARE": 4.2,
    }
    mock_get_api.return_value = mock_api

    result = get_achievements_tool("Elden Ring")

    assert "1/3" in result
    assert "Primer Paso" in result
    assert "Herrero" in result
    assert "68.4%" in result
    # El logro más fácil (68.4%) debe salir antes que el raro (4.2%)
    assert result.index("Herrero") < result.index("Dios Secreto")


@patch("src.tools.steam._get_steam_api")
def test_get_current_game_tool_playing(mock_get_api):
    mock_api = MagicMock()
    mock_api.get_player_summary.return_value = {
        "gameextrainfo": "Counter-Strike 2",
        "gameid": "730",
    }
    mock_get_api.return_value = mock_api

    result = get_current_game_tool("")
    assert "Counter-Strike 2" in result
    assert "730" in result


@patch("src.tools.steam.get_active_window_info", return_value=None)
@patch("src.tools.steam._get_steam_api")
def test_get_current_game_tool_not_playing(mock_get_api, _mock_win):
    mock_api = MagicMock()
    mock_api.get_player_summary.return_value = {"personaname": "Gamer123"}
    mock_get_api.return_value = mock_api

    result = get_current_game_tool("")
    assert "no está jugando a ningún juego" in result


@patch("src.tools.steam._get_steam_api")
def test_get_store_info_tool_success(mock_get_api):
    mock_api = MagicMock()
    mock_api.search_store_game.return_value = {"items": [{"id": 1091500}]}
    mock_api.get_store_app_details.return_value = {
        "1091500": {
            "success": True,
            "data": {
                "name": "Cyberpunk 2077",
                "short_description": "Un RPG de acción...",
                "price_overview": {
                    "final_formatted": "ARS$ 2000",
                    "discount_percent": 50,
                },
                "platforms": {"windows": True, "mac": False, "linux": False},
                "categories": [{"description": "Un jugador"}],
                "metacritic": {"score": 86},
            },
        }
    }
    mock_get_api.return_value = mock_api

    result = get_store_info_tool("Cyberpunk")
    assert "Cyberpunk 2077" in result
    assert "ARS$ 2000 (-50%)" in result
    assert "86/100" in result
    assert "Windows" in result


@patch("src.tools.steam._get_steam_api")
def test_get_backlog_tool_success(mock_get_api):
    mock_api = MagicMock()
    mock_api.get_owned_games.return_value = {
        "game_count": 3,
        "games": [
            {"appid": 1, "name": "Juego Nuevo 1", "playtime_forever": 0},
            {"appid": 2, "name": "Juego Nuevo 2", "playtime_forever": 30},
            {"appid": 3, "name": "Juego Viejo", "playtime_forever": 600},
        ],
    }
    mock_get_api.return_value = mock_api

    result = get_backlog_tool("")
    assert "Juego Nuevo 1" in result
    assert "Juego Nuevo 2" in result
    assert "Juego Viejo" not in result


@patch("src.tools.steam.get_installed_games")
def test_get_installed_games_tool(mock_installed):
    mock_installed.return_value = [
        {"appid": 1145360, "name": "Hades", "size_gb": 11.2},
    ]
    result = get_installed_games_tool()
    assert "Hades" in result
    assert "11.2 GB" in result


@patch("src.tools.steam._get_steam_api")
def test_get_game_news_tool(mock_get_api):
    mock_api = MagicMock()
    mock_api.get_owned_games.return_value = {"games": [{"appid": 730, "name": "Counter-Strike 2"}]}
    mock_api.search_game_by_name.return_value = {"appid": 730, "name": "Counter-Strike 2"}
    mock_api.get_news_for_app.return_value = {
        "newsitems": [
            {
                "title": "Parche 1.40",
                "date": 1700000000,
                "contents": "Ajustes de balance y nuevos mapas.",
            }
        ]
    }
    mock_get_api.return_value = mock_api

    result = get_game_news_tool("Counter-Strike 2")
    assert "Parche 1.40" in result
    assert "nuevos mapas" in result


@patch("src.tools.steam.launch_steam_uri", return_value=(True, "Acción ejecutada en Steam: steam://rungameid/1145360"))
@patch("src.tools.steam.get_installed_games", return_value=[{"appid": 1145360, "name": "Hades"}])
def test_open_in_steam_launch_installed(mock_installed, mock_launch):
    result = open_in_steam_tool("launch_game", "Hades")
    mock_launch.assert_called_once_with("steam://rungameid/1145360")
    assert "Hades" in result
