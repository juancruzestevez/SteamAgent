import pytest

from src.config.settings import Settings, normalize_tts_rate


def test_settings_allows_empty_init_for_gui_onboarding(tmp_path):
    """Settings no debe crashear al instanciarse si todavía no hay .env configurado."""
    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")

    cfg = Settings(_env_file=str(empty_env))
    assert cfg.steam_api_key == ""
    with pytest.raises(ValueError, match="STEAM_API_KEY"):
        cfg.validate_steam()


def test_settings_reload_and_gemini_alias(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "STEAM_API_KEY=abc\nSTEAM_USER_ID=76561198000000000\nGEMINI_API_KEY=gem_123\n",
        encoding="utf-8",
    )

    cfg = Settings(_env_file=str(env_file))
    assert cfg.google_api_key == "gem_123"
    assert cfg.get_active_provider() == "gemini"

    env_file.write_text(
        "STEAM_API_KEY=xyz\nSTEAM_USER_ID=76561198000000001\nGROQ_API_KEY=gsk_999\nLLM_PROVIDER=groq\n",
        encoding="utf-8",
    )
    cfg.reload(env_file)
    assert cfg.steam_api_key == "xyz"
    assert cfg.get_active_provider() == "groq"


def test_settings_vision_provider_fallback_when_groq_active(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "LLM_PROVIDER=groq\nGROQ_API_KEY=gsk_1\nGOOGLE_API_KEY=gem_1\n",
        encoding="utf-8",
    )
    cfg = Settings(_env_file=str(env_file))
    assert cfg.get_active_provider() == "groq"
    assert cfg.get_vision_provider() == "gemini"


def test_settings_discord_allowed_user_ids(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("DISCORD_ALLOWED_USER_IDS=111, 222, invalid, 333\n", encoding="utf-8")
    cfg = Settings(_env_file=str(env_file))
    assert cfg.get_discord_allowed_user_ids() == {111, 222, 333}


def test_normalize_tts_rate_and_voice_defaults(tmp_path):
    assert normalize_tts_rate("+25%") == "+25%"
    assert normalize_tts_rate("35") == "+35%"
    assert normalize_tts_rate("-15%") == "-15%"
    assert normalize_tts_rate("+250%") == "+100%"
    assert normalize_tts_rate("invalid") == "+15%"

    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    cfg = Settings(_env_file=str(env_file))
    assert cfg.voice_tts_rate == "+15%"
    assert cfg.voice_max_tokens == 200
    assert cfg.close_to_tray is True
