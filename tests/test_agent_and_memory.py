from langchain_core.messages import AIMessage
from langchain_core.tools import StructuredTool
from pydantic import BaseModel

from src.agent.brain import SteamAgent
from src.agent.memory import SessionMemoryStore
from src.config.settings import Settings
from src.memory.game_memory import GameMemoryStore


class EchoInput(BaseModel):
    text: str


class FakeToolCallingLLM:
    """Mock mínimo de un LLM con soporte de bind_tools()."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.received_messages = []

    def bind_tools(self, tools):
        return self

    def invoke(self, messages):
        self.received_messages.append(list(messages))
        return self._responses.pop(0)


def test_session_memory_store_isolates_sessions_and_window():
    store = SessionMemoryStore(max_exchanges=2)
    store.add_exchange("hola 1", "resp 1", session_id="s1")
    store.add_exchange("hola 2", "resp 2", session_id="s1")
    store.add_exchange("hola 3", "resp 3", session_id="s1")
    store.add_exchange("otro", "resp otro", session_id="s2")

    s1_msgs = store.get_messages("s1")
    s2_msgs = store.get_messages("s2")

    # Ventana de 2 intercambios = 4 mensajes (el primero se descarta)
    assert len(s1_msgs) == 4
    assert s1_msgs[0].content == "hola 2"
    assert len(s2_msgs) == 2
    assert s2_msgs[0].content == "otro"


def test_steam_agent_native_tool_calling_loop(tmp_path):
    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")
    cfg = Settings(_env_file=str(empty_env))

    fake_tool = StructuredTool.from_function(
        func=lambda text: f"ECHO:{text}",
        name="echo_tool",
        description="Repite texto",
        args_schema=EchoInput,
    )

    llm = FakeToolCallingLLM(
        [
            AIMessage(
                content="",
                tool_calls=[{"name": "echo_tool", "args": {"text": "Hades"}, "id": "call_1"}],
            ),
            AIMessage(content="Te recomiendo probar Hades hoy."),
        ]
    )

    agent = SteamAgent(profile="voice", cfg=cfg, llm=llm, tools=[fake_tool])
    agent.anti_spoiler_mode = True

    reply = agent.chat("¿Qué juego me recomiendas?", session_id="u1")

    assert reply == "Te recomiendo probar Hades hoy."
    # Verificar que inyectó modo voz y anti-spoilers en el SystemMessage
    system_prompt = llm.received_messages[0][0].content
    assert "MODO ANTI-SPOILERS ACTIVO" in system_prompt
    assert "MODO VOZ" in system_prompt
    # Verificar que en la segunda llamada recibió el ToolMessage
    assert any(getattr(m, "content", "") == "ECHO:Hades" for m in llm.received_messages[1])


def test_discord_profile_excludes_sensitive_local_tools(tmp_path):
    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")
    cfg = Settings(_env_file=str(empty_env))

    llm = FakeToolCallingLLM([AIMessage(content="ok")])
    agent = SteamAgent(profile="discord", cfg=cfg, llm=llm)
    tool_names = {t.name for t in agent.tools}

    assert "analyze_screen" not in tool_names
    assert "open_in_steam" not in tool_names
    assert "get_installed_games" not in tool_names
    assert "get_steam_games" in tool_names
    assert "search_web" in tool_names


def test_voice_mode_trims_history_and_long_tool_output(tmp_path):
    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")
    cfg = Settings(_env_file=str(empty_env))

    huge_tool = StructuredTool.from_function(
        func=lambda text: "X" * 8000,
        name="huge_tool",
        description="Devuelve texto largo",
        args_schema=EchoInput,
    )

    llm = FakeToolCallingLLM(
        [
            AIMessage(
                content="",
                tool_calls=[{"name": "huge_tool", "args": {"text": "q"}, "id": "call_big"}],
            ),
            AIMessage(content="Usa daño de hielo y esquiva a la izquierda."),
        ]
    )

    agent = SteamAgent(profile="voice", cfg=cfg, llm=llm, tools=[huge_tool])
    # Pre-cargar 6 intercambios previos (12 mensajes)
    for i in range(6):
        agent.memory.add_exchange(f"preg {i}", f"resp {i}", session_id="v1")

    reply = agent.chat("¿Cómo lo mato?", session_id="v1", response_mode="voice")
    assert "hielo" in reply

    # Primera llamada: 1 System + máximo 6 mensajes de historial (3 intercambios) + 1 Human = 8
    first_call_msgs = llm.received_messages[0]
    assert len(first_call_msgs) == 8
    assert "BREVEDAD ESTRICTA" in first_call_msgs[0].content

    # Segunda llamada: el ToolMessage debe haber sido recortado para ahorrar tokens
    tool_msg = llm.received_messages[1][-1]
    assert len(tool_msg.content) < 2600
    assert "Recortado para modo voz" in tool_msg.content


def test_steam_agent_injects_game_journal_and_executes_memory_tools(tmp_path):
    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")
    cfg = Settings(_env_file=str(empty_env))

    store = GameMemoryStore(db_path=tmp_path / "memory.db")
    store.ensure_game("steam:367520", "Hollow Knight", app_id=367520)
    store.update_game_profile(
        "steam:367520",
        progress="Ciudad de Lágrimas",
        add_goals=["Vencer al Maestro de Almas"],
    )
    store.add_exchange(
        "steam:367520",
        "¿Dónde estaba el herrero de aguijón?",
        "Al oeste de Ciudad de Lágrimas.",
    )

    journal_events = []
    llm = FakeToolCallingLLM(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "update_game_journal",
                        "args": {
                            "complete_goals": ["Maestro de Almas"],
                            "add_goals": ["Conseguir Salto Desolador"],
                            "progress": "Santuario de Almas completado",
                        },
                        "id": "call_upd",
                    }
                ],
            ),
            AIMessage(content="¡Genial! Ya anoté tu victoria sobre el Maestro de Almas."),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "recall_game_memory",
                        "args": {"query": "herrero aguijon"},
                        "id": "call_rec",
                    }
                ],
            ),
            AIMessage(content="El herrero está al oeste de Ciudad de Lágrimas."),
        ]
    )

    agent = SteamAgent(
        profile="full",
        cfg=cfg,
        llm=llm,
        game_memory=store,
        on_journal_updated=lambda k: journal_events.append(k),
    )

    # 1. El SystemMessage inyecta el diario del juego y ejecuta update_game_journal
    reply1 = agent.chat(
        "Ya vencí al Maestro de Almas!",
        game_key="steam:367520",
        game_name="Hollow Knight",
        app_id=367520,
    )
    assert "Maestro de Almas" in reply1
    assert "CONTEXTO PERSISTENTE DEL JUEGO" in llm.received_messages[0][0].content
    assert "Ciudad de Lágrimas" in llm.received_messages[0][0].content
    assert journal_events == ["steam:367520"]

    # 2. recall_game_memory recupera recuerdos anteriores vía FTS5
    reply2 = agent.chat(
        "¿Dónde me habías dicho que estaba el herrero?",
        game_key="steam:367520",
        game_name="Hollow Knight",
        app_id=367520,
    )
    assert "oeste" in reply2
    recall_tool_msg = llm.received_messages[3][-1].content
    assert "oeste de Ciudad de Lágrimas" in recall_tool_msg

    # 3. Persistencia tras reiniciar el agente (nueva instancia de SteamAgent sobre el mismo SQLite)
    llm_restart = FakeToolCallingLLM([AIMessage(content="Te queda conseguir Salto Desolador.")])
    restarted_agent = SteamAgent(
        profile="full",
        cfg=cfg,
        llm=llm_restart,
        tools=[],
        game_memory=store,
    )
    reply3 = restarted_agent.chat(
        "¿Qué me quedaba por hacer?",
        game_key="steam:367520",
        game_name="Hollow Knight",
        app_id=367520,
    )
    assert "Salto Desolador" in reply3
    sys_after_restart = llm_restart.received_messages[0][0].content
    assert "Santuario de Almas completado" in sys_after_restart
    assert "Conseguir Salto Desolador" in sys_after_restart


def test_discord_profile_excludes_game_memory_tools(tmp_path):
    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")
    cfg = Settings(_env_file=str(empty_env))
    store = GameMemoryStore(db_path=tmp_path / "memory.db")

    llm = FakeToolCallingLLM([AIMessage(content="hola discord")])
    agent = SteamAgent(profile="discord", cfg=cfg, llm=llm, game_memory=store)
    tool_names = {t.name for t in agent.tools}

    assert "update_game_journal" not in tool_names
    assert "recall_game_memory" not in tool_names
    assert agent.game_memory is None

