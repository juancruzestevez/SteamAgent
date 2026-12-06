"""Tests para GameJournalCompactor y GameContextResolver."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

from langchain_core.messages import AIMessage

from src.memory.game_memory import GENERAL_GAME_KEY, GameMemoryStore
from src.memory.resolver import GameContextResolver
from src.memory.summarizer import GameJournalCompactor


class FakeCompactorLLM:
    """Mock mínimo de LLM que soporta bind() e invoke()."""

    def __init__(self, reply_text: str, raise_error: bool = False):
        self._reply_text = reply_text
        self._raise_error = raise_error
        self.calls = []

    def bind(self, **kwargs):
        return self

    def invoke(self, messages):
        self.calls.append(list(messages))
        if self._raise_error:
            raise RuntimeError("API timeout")
        return AIMessage(content=self._reply_text)


def test_compactor_updates_journal_from_fenced_json(tmp_path):
    store = GameMemoryStore(db_path=tmp_path / "memory.db")
    store.ensure_game("steam:367520", "Hollow Knight", app_id=367520)
    store.add_exchange(
        "steam:367520",
        "Acabo de vencer a Hornet en Sendero Verde, ahora quiero ir a Páramos Fúngicos",
        "¡Bien hecho! Ahora con la capa de polilla puedes bajar hacia Páramos Fúngicos.",
    )

    payload = {
        "summary": "Avanzando tras conseguir la capa de polilla.",
        "progress": "Páramos Fúngicos",
        "build_style": "",
        "add_goals": ["Explorar Páramos Fúngicos"],
        "complete_goals": ["Vencer a Hornet"],
        "add_notes": ["Ya tiene la capa de polilla"],
    }
    llm = FakeCompactorLLM(f"```json\n{json.dumps(payload, ensure_ascii=False)}\n```")
    notified = []
    compactor = GameJournalCompactor(
        store,
        summarize_every=8,
        on_updated=lambda key: notified.append(key),
    )

    ok = compactor.compact_now("steam:367520", llm, provider="openai")
    assert ok is True
    assert notified == ["steam:367520"]

    profile = store.get_game_profile("steam:367520")
    assert profile is not None
    assert profile["progress"] == "Páramos Fúngicos"
    assert "Explorar Páramos Fúngicos" in profile["active_goals"]
    assert "Vencer a Hornet" in profile["completed"]
    assert "Ya tiene la capa de polilla" in profile["notes"]
    assert profile["unsummarized_count"] == 0


def test_compactor_preserves_unsummarized_on_error(tmp_path):
    store = GameMemoryStore(db_path=tmp_path / "memory.db")
    store.ensure_game("steam:367520", "Hollow Knight", app_id=367520)
    store.add_exchange("steam:367520", "hola", "mundo")

    llm = FakeCompactorLLM("", raise_error=True)
    compactor = GameJournalCompactor(store, summarize_every=8)

    ok = compactor.compact_now("steam:367520", llm, provider="openai")
    assert ok is False
    # No marcó los mensajes como resumidos al fallar
    assert len(store.get_unsummarized_messages("steam:367520")) == 2


def test_compactor_maybe_schedule_respects_threshold(tmp_path):
    store = GameMemoryStore(db_path=tmp_path / "memory.db")
    store.ensure_game("steam:367520", "Hollow Knight", app_id=367520)
    store.add_exchange("steam:367520", "p1", "r1")

    llm = FakeCompactorLLM('{"progress": "Acto 2"}')
    compactor = GameJournalCompactor(store, summarize_every=2)

    # Con 1 intercambio no debe dispararse
    assert compactor.maybe_schedule("steam:367520", llm) is False

    # Con 2 intercambios sí se dispara en background
    store.add_exchange("steam:367520", "p2", "r2")
    assert compactor.maybe_schedule("steam:367520", llm) is True

    # Esperar brevemente a que el hilo daemon termine
    import time

    deadline = time.time() + 2.0
    while time.time() < deadline:
        prof = store.get_game_profile("steam:367520")
        if prof and prof["progress"] == "Acto 2":
            break
        time.sleep(0.02)

    prof = store.get_game_profile("steam:367520")
    assert prof is not None and prof["progress"] == "Acto 2"


def test_resolver_matches_local_foreground_window_without_steam_api():
    fake_api = MagicMock()
    resolver = GameContextResolver(steam_api=fake_api)

    with (
        patch(
            "src.memory.resolver.get_active_window_info",
            return_value={"title": "Hollow Knight", "is_valid_title": True},
        ),
        patch(
            "src.memory.resolver.get_installed_games",
            return_value=[{"appid": 367520, "name": "Hollow Knight"}],
        ),
    ):
        resolved = resolver.resolve_active_game()

    assert resolved.game_key == "app:367520"
    assert resolved.display_name == "Hollow Knight"
    assert resolved.app_id == 367520
    assert resolved.is_in_game is True
    fake_api.get_player_summary.assert_not_called()


def test_resolver_falls_back_to_steam_api_and_general():
    fake_api = MagicMock()
    fake_api.get_player_summary.return_value = {
        "personaname": "Tester",
        "gameextrainfo": "Elden Ring",
        "gameid": "1245620",
    }
    resolver = GameContextResolver(steam_api=fake_api)

    with (
        patch(
            "src.memory.resolver.get_active_window_info",
            return_value={"title": "Google Chrome", "is_valid_title": True},
        ),
        patch("src.memory.resolver.get_installed_games", return_value=[]),
    ):
        resolved = resolver.resolve_active_game()

    assert resolved.game_key == "app:1245620"
    assert resolved.display_name == "Elden Ring"
    assert resolved.is_in_game is True
    fake_api.get_player_summary.assert_called_once()

    # Sin juego activo -> GENERAL_GAME_KEY
    fake_idle = MagicMock()
    fake_idle.get_player_summary.return_value = {"personaname": "Tester"}
    resolver2 = GameContextResolver(steam_api=fake_idle)
    with (
        patch("src.memory.resolver.get_active_window_info", return_value=None),
        patch("src.memory.resolver.get_installed_games", return_value=[]),
    ):
        idle = resolver2.resolve_active_game()
    assert idle.game_key == GENERAL_GAME_KEY
    assert idle.is_in_game is False


def test_resolver_seed_game_from_steam_updates_playtime_and_achievements(tmp_path):
    store = GameMemoryStore(db_path=tmp_path / "memory.db")
    store.ensure_game("app:367520", "Hollow Knight", app_id=367520)

    fake_api = MagicMock()
    fake_api.get_owned_games.return_value = {
        "games": [{"appid": 367520, "name": "Hollow Knight", "playtime_forever": 930}]
    }
    fake_api.get_player_achievements.return_value = {
        "achievements": [
            {"apiname": "a1", "achieved": 1},
            {"apiname": "a2", "achieved": 1},
            {"apiname": "a3", "achieved": 0},
        ]
    }

    resolver = GameContextResolver(steam_api=fake_api)
    seeded = resolver.seed_game_from_steam(store, "app:367520", app_id=367520)

    assert seeded is not None
    assert seeded["playtime_minutes"] == 930
    assert seeded["achievements_summary"] == "2/3 (67%)"
