from unittest.mock import MagicMock, patch

import pytest
import requests

from src.api.steam_client import SteamAPI


@pytest.fixture
def steam_api():
    """Crea una instancia de SteamAPI con credenciales inyectadas."""
    return SteamAPI(
        api_key="fake_key",
        user_id="123456789",
        country_code="AR",
        language="spanish",
        timeout=5.0,
    )


def test_steam_api_initialization(steam_api):
    assert steam_api.api_key == "fake_key"
    assert steam_api.user_id == "123456789"
    assert steam_api.country_code == "AR"
    assert steam_api.timeout == 5.0


def test_make_request_success(steam_api):
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"response": {"success": True}}

    with patch.object(steam_api._session, "get", return_value=mock_response) as mock_get:
        result = steam_api._make_request("/TestEndpoint")

    mock_get.assert_called_once_with(
        "https://api.steampowered.com/TestEndpoint",
        params={"key": "fake_key"},
        timeout=5.0,
    )
    assert result == {"response": {"success": True}}


def test_make_request_error(steam_api):
    with patch.object(
        steam_api._session,
        "get",
        side_effect=requests.exceptions.HTTPError("404 Not Found"),
    ):
        result = steam_api._make_request("/TestEndpoint")

    assert "error" in result
    assert "404 Not Found" in result["error"]


def test_search_game_by_name_priority(steam_api):
    mock_owned_games = [
        {"appid": 620, "name": "Portal 2"},
        {"appid": 400, "name": "Portal"},
        {"appid": 10, "name": "Counter-Strike"},
        {"appid": 570, "name": "Dota 2"},
    ]

    # Coincidencia exacta prioriza 'Portal' sobre 'Portal 2'
    result = steam_api.search_game_by_name("Portal", mock_owned_games)
    assert result is not None and result["appid"] == 400

    # Búsqueda insensible a mayúsculas
    result = steam_api.search_game_by_name("counter-strike", mock_owned_games)
    assert result is not None and result["appid"] == 10

    # Juego no encontrado
    assert steam_api.search_game_by_name("Half-Life 3", mock_owned_games) is None


def test_get_global_achievement_percentages(steam_api):
    mock_resp = MagicMock()
    mock_resp.json.return_value = {
        "achievementpercentages": {
            "achievements": [
                {"name": "ACH_1", "percent": 72.5},
                {"name": "ACH_2", "percent": 3.1},
            ]
        }
    }
    with patch("src.cache.cache_manager.cache_manager.get", return_value=None), \
            patch("src.cache.cache_manager.cache_manager.set"), \
            patch.object(steam_api._session, "get", return_value=mock_resp):
        pcts = steam_api.get_global_achievement_percentages(999999)

    assert pcts["ACH_1"] == 72.5
    assert pcts["ACH_2"] == 3.1
