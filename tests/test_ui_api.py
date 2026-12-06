from unittest.mock import MagicMock, patch

from src.ui.api import BridgeAPI


def test_bridge_api_save_config_persists_model_and_reloads(tmp_path):
    env_file = tmp_path / ".env"
    api = BridgeAPI(env_path=env_file, memory_db_path=tmp_path / "memory.db")

    with patch("src.ui.api.settings") as mock_settings, patch.object(
        api, "_fetch_steam_profile", return_value=None
    ):
        mock_settings.steam_api_key = "k_steam"
        mock_settings.steam_user_id = "76561198000000000"

        res = api.save_config(
            {
                "llm_provider": "gemini",
                "llm_model": "gemini-2.5-flash",
                "google_api_key": "AIzaFake",
                "steam_api_key": "k_steam",
                "steam_user_id": "76561198000000000",
                "steam_country_code": "MX",
                "voice_hotkey": "f8",
                "voice_tts_rate": "+35%",
                "close_to_tray": True,
                "anti_spoiler_mode": True,
            }
        )

    assert res["success"] is True
    mock_settings.reload.assert_called_once_with(env_file)

    content = env_file.read_text(encoding="utf-8")
    assert "LLM_PROVIDER" in content and "gemini" in content
    assert "LLM_MODEL_GEMINI" in content and "gemini-2.5-flash" in content
    assert "STEAM_COUNTRY_CODE" in content and "MX" in content
    assert "VOICE_HOTKEY" in content and "f8" in content
    assert "VOICE_TTS_RATE" in content and "+35%" in content
    assert "CLOSE_TO_TRAY" in content and "true" in content
    assert "ANTI_SPOILER_MODE" in content and "true" in content


def test_bridge_api_toggle_agent_calls_stop(tmp_path):
    api = BridgeAPI(memory_db_path=tmp_path / "memory.db")
    fake_bot = MagicMock()
    api._is_running = True
    api._voice_bot_instance = fake_bot

    res = api.toggle_agent()

    assert res["running"] is False
    fake_bot.stop.assert_called_once()
    assert api._voice_bot_instance is None


@patch("src.ui.api.LLMFactory.test_llm_connection", return_value=(True, "IA OK (GEMINI - gemini-2.0-flash)"))
@patch("src.api.steam_client.SteamAPI")
def test_bridge_api_test_connection_validates_both(mock_steam_cls, mock_llm_test, tmp_path):
    mock_steam = MagicMock()
    mock_steam.get_player_summary.return_value = {"personaname": "Juan"}
    mock_steam_cls.return_value = mock_steam

    api = BridgeAPI(memory_db_path=tmp_path / "memory.db")
    res = api.test_connection()

    assert res["steam_ok"] is True
    assert res["ai_ok"] is True
    assert "Juan" in res["message"]
    assert "IA OK" in res["message"]
    mock_llm_test.assert_called_once()


def test_bridge_api_game_threads_and_journal_lifecycle(tmp_path):
    api = BridgeAPI(env_path=tmp_path / ".env", memory_db_path=tmp_path / "memory.db")

    with (
        patch("src.ui.api.get_installed_games", return_value=[{"appid": 367520, "name": "Hollow Knight"}]),
        patch.object(api._game_resolver, "seed_game_from_steam", return_value=None),
    ):
        created = api.create_game_thread("Hollow Knight")
        assert created["success"] is True
        assert created["game_key"] == "app:367520"

        listed = api.list_game_threads()
        assert listed["active_game_key"] == "app:367520"
        assert len(listed["threads"]) == 2
        assert listed["installed_games"] == [{"appid": 367520, "name": "Hollow Knight"}]

    saved = api.update_game_journal(
        "app:367520",
        {
            "progress": "Acto 2",
            "build_style": "Hechizos",
            "summary": "Avanzando rápido",
            "active_goals": ["Vencer a Hornet"],
            "completed": ["Falso Caballero"],
            "notes": ["Guardar geo"],
        },
    )
    assert saved["success"] is True
    assert saved["journal"]["progress"] == "Acto 2"
    assert saved["journal"]["active_goals"] == ["Vencer a Hornet"]

    # Chat persiste en el hilo activo usando agente mockeado
    fake_agent = MagicMock()
    fake_agent.chat.return_value = "Usa dash para esquivar."
    api._chat_agent = fake_agent

    sent = api.send_chat_message("¿Cómo esquivo a Hornet?", game_key="app:367520")
    assert sent["success"] is True
    assert sent["game_key"] == "app:367520"
    fake_agent.chat.assert_called_once()
    assert fake_agent.chat.call_args.kwargs["game_key"] == "app:367520"

    # Limpiar chat conserva el diario por defecto
    cleared = api.clear_chat("app:367520", clear_journal=False)
    assert cleared["success"] is True
    assert cleared["journal"]["progress"] == "Acto 2"

    # Eliminar hilo regresa a general
    deleted = api.delete_game_thread("app:367520")
    assert deleted["success"] is True
    assert deleted["game_key"] == "general"
    assert api.select_game_thread("app:367520")["game_key"] == "general"

