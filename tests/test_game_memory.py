"""Tests para la capa persistente SQLite + FTS5 de memoria por juego."""

from __future__ import annotations

from src.memory.game_memory import (
    GENERAL_GAME_KEY,
    GameMemoryStore,
    build_game_key,
)


def test_build_game_key_formats_app_id_and_slug():
    assert build_game_key("Hollow Knight", app_id=367520) == "app:367520"
    assert build_game_key("Baldur's Gate 3") == "custom:baldur-s-gate-3"
    assert build_game_key("Pokémon: Épée") == "custom:pokemon-epee"
    assert build_game_key("") == GENERAL_GAME_KEY
    assert build_game_key("general") == GENERAL_GAME_KEY


def test_store_ensures_general_and_lists_games_in_order(tmp_path):
    store = GameMemoryStore(db_path=tmp_path / "memory.db")

    games = store.list_games()
    assert len(games) == 1
    assert games[0]["game_key"] == GENERAL_GAME_KEY

    p1, created1 = store.ensure_game("steam:367520", "Hollow Knight", app_id=367520)
    assert created1 is True
    assert p1["display_name"] == "Hollow Knight"

    _, created_again = store.ensure_game("steam:367520", "Hollow Knight", app_id=367520)
    assert created_again is False

    store.ensure_game("steam:1245620", "Elden Ring", app_id=1245620)
    listed = store.list_games()
    assert listed[0]["game_key"] == GENERAL_GAME_KEY
    assert {g["game_key"] for g in listed[1:]} == {"steam:367520", "steam:1245620"}


def test_journal_update_dedupes_and_completes_goals(tmp_path):
    store = GameMemoryStore(db_path=tmp_path / "memory.db")
    store.ensure_game("steam:367520", "Hollow Knight", app_id=367520)

    updated = store.update_game_profile(
        "steam:367520",
        progress="Ciudad de Lágrimas",
        build_style="Amuleto de hechizos + Marca de Orgullo",
        add_goals=["Derrotar a los Señores Mantis", "Conseguir alas de monarca"],
        add_notes=["Dejé 2000 geo en el banco de Millibelle"],
    )
    assert updated is not None
    assert updated["progress"] == "Ciudad de Lágrimas"
    assert len(updated["active_goals"]) == 2

    # Añadir objetivo duplicado (case-insensitive) + completar parcialmente
    updated2 = store.update_game_profile(
        "steam:367520",
        add_goals=["conseguir alas de monarca", "Explorar Nido Profundo"],
        complete_goals=["Señores Mantis"],
    )
    assert updated2 is not None
    assert "Derrotar a los Señores Mantis" not in updated2["active_goals"]
    assert updated2["active_goals"] == [
        "Conseguir alas de monarca",
        "Explorar Nido Profundo",
    ]
    assert "Señores Mantis" in updated2["completed"]

    # Reemplazo manual desde la GUI (0 tokens)
    manual = store.update_game_profile(
        "steam:367520",
        replace_goals=["Ir al Palacio Blanco"],
        replace_completed=["Señores Mantis", "Maestro de Almas"],
        replace_notes=["Guardar esencia"],
    )
    assert manual is not None
    assert manual["active_goals"] == ["Ir al Palacio Blanco"]
    assert manual["completed"] == ["Señores Mantis", "Maestro de Almas"]
    assert manual["notes"] == ["Guardar esencia"]


def test_messages_sliding_window_and_unsummarized_tracking(tmp_path):
    store = GameMemoryStore(db_path=tmp_path / "memory.db")
    store.ensure_game("steam:1245620", "Elden Ring", app_id=1245620)

    for i in range(5):
        store.add_exchange(
            "steam:1245620",
            f"pregunta {i}",
            f"respuesta {i}",
            source="voice" if i % 2 == 0 else "text",
        )

    assert len(store.get_all_messages("steam:1245620")) == 10

    recent_voice = store.get_recent_messages("steam:1245620", limit_exchanges=3)
    assert len(recent_voice) == 6
    assert recent_voice[0]["content"] == "pregunta 2"
    assert recent_voice[-1]["content"] == "respuesta 4"

    profile = store.get_game_profile("steam:1245620")
    assert profile is not None
    assert profile["unsummarized_count"] == 5

    unsummarized = store.get_unsummarized_messages("steam:1245620")
    assert len(unsummarized) == 10
    last_id = unsummarized[-1]["id"]
    store.mark_summarized("steam:1245620", last_id)

    assert store.get_unsummarized_messages("steam:1245620") == []
    profile_after = store.get_game_profile("steam:1245620")
    assert profile_after is not None
    assert profile_after["unsummarized_count"] == 0


def test_fts5_episodic_search_isolates_games_and_handles_accents(tmp_path):
    store = GameMemoryStore(db_path=tmp_path / "memory.db")
    store.ensure_game("steam:367520", "Hollow Knight", app_id=367520)
    store.ensure_game("steam:1245620", "Elden Ring", app_id=1245620)

    store.add_exchange(
        "steam:367520",
        "¿Dónde consigo el amuleto Brújula Caprichosa?",
        "Se lo compras a Iselda en Bocasucia por 220 geo.",
    )
    store.add_exchange(
        "steam:1245620",
        "¿Dónde está la katana Ríos de Sangre?",
        "La suelta el invasor Okina en la Iglesia del Reposo.",
    )

    # Búsqueda sin tilde debe encontrar "Brújula" en Hollow Knight únicamente
    hk_hits = store.search_episodic_memory("steam:367520", "brujula iselda?!")
    assert len(hk_hits) >= 1
    assert any("Iselda" in h["content"] or "Brújula" in h["content"] for h in hk_hits)
    assert all("katana" not in h["content"].lower() for h in hk_hits)

    # Buscar un término de Elden Ring dentro de Hollow Knight no debe devolver nada
    cross_hits = store.search_episodic_memory("steam:367520", "katana Okina")
    assert cross_hits == []

    # Consulta solo de puntuación no debe romper FTS5
    assert store.search_episodic_memory("steam:367520", "??? !!! ...") == []


def test_clear_messages_delete_game_and_prompt_formatting(tmp_path):
    store = GameMemoryStore(db_path=tmp_path / "memory.db")
    store.ensure_game("steam:367520", "Hollow Knight", app_id=367520)
    store.update_game_profile(
        "steam:367520",
        summary="Primera partida explorando Hallownest",
        progress="Sendero Verde",
        build_style="Aguijón largo",
        add_goals=["Vencer a Hornet"],
        playtime_minutes=870,
        achievements_summary="12/63 logros",
    )
    store.add_exchange("steam:367520", "hola", "qué tal")

    formatted = store.format_journal_for_prompt("steam:367520")
    assert "Hollow Knight" in formatted
    assert "14.5h jugadas" in formatted
    assert "12/63 logros" in formatted
    assert "Sendero Verde" in formatted
    assert "Vencer a Hornet" in formatted

    # Limpiar solo historial conserva el diario
    store.clear_messages("steam:367520", keep_journal=True)
    assert store.get_all_messages("steam:367520") == []
    kept = store.get_game_profile("steam:367520")
    assert kept is not None and kept["progress"] == "Sendero Verde"

    # Limpiar incluyendo diario reinicia campos editables
    store.clear_messages("steam:367520", keep_journal=False)
    wiped = store.get_game_profile("steam:367520")
    assert wiped is not None and wiped["progress"] == "" and wiped["active_goals"] == []

    # Eliminar juego lo remueve; eliminar general solo limpia mensajes
    store.add_exchange(GENERAL_GAME_KEY, "hola general", "respuesta general")
    store.delete_game(GENERAL_GAME_KEY)
    assert store.get_game_profile(GENERAL_GAME_KEY) is not None
    assert store.get_all_messages(GENERAL_GAME_KEY) == []

    store.delete_game("steam:367520")
    assert store.get_game_profile("steam:367520") is None
