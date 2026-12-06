from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import pytest

from src.interfaces.discord_bot import SteamDiscordBot


def _make_typing_ctx():
    typing_mock = MagicMock()
    typing_mock.__aenter__ = AsyncMock(return_value=None)
    typing_mock.__aexit__ = AsyncMock(return_value=None)
    return typing_mock


@pytest.mark.asyncio
@patch("discord.Client.user", new_callable=PropertyMock)
async def test_discord_bot_ignores_itself(mock_user):
    agent_mock = MagicMock()
    bot = SteamDiscordBot(agent=agent_mock)

    bot_user = MagicMock()
    mock_user.return_value = bot_user

    message = MagicMock()
    message.author = bot_user

    await bot.on_message(message)
    agent_mock.chat.assert_not_called()


@pytest.mark.asyncio
@patch("discord.Client.user", new_callable=PropertyMock)
async def test_discord_bot_replies_with_session_id(mock_user):
    class FakeAgent:
        def __init__(self):
            self.calls = []

        def chat(self, text: str, session_id: str = "default") -> str:
            self.calls.append((text, session_id))
            return "Hola desde SteamAgent"

    agent = FakeAgent()
    bot = SteamDiscordBot(agent=agent, allowed_user_ids={999})

    bot_user = MagicMock()
    bot_user.id = 12345
    mock_user.return_value = bot_user

    message = MagicMock()
    message.author = MagicMock(id=999)
    message.channel = MagicMock(id=555)
    message.mentions = [bot_user]
    message.content = "<@12345> recomiendame un juego"
    message.reply = AsyncMock()
    message.channel.typing.return_value = _make_typing_ctx()

    await bot.on_message(message)

    assert agent.calls == [("recomiendame un juego", "discord:555:999")]
    message.reply.assert_called_once_with("Hola desde SteamAgent")


@pytest.mark.asyncio
@patch("discord.Client.user", new_callable=PropertyMock)
async def test_discord_bot_blocks_unauthorized_user(mock_user):
    agent_mock = MagicMock()
    bot = SteamDiscordBot(agent=agent_mock, allowed_user_ids={111})

    bot_user = MagicMock(id=12345)
    mock_user.return_value = bot_user

    message = MagicMock()
    message.author = MagicMock(id=222)
    message.mentions = [bot_user]
    message.content = "<@12345> mira mi pantalla"
    message.reply = AsyncMock()

    await bot.on_message(message)

    agent_mock.chat.assert_not_called()
    assert "permisos" in message.reply.call_args.args[0]


@pytest.mark.asyncio
@patch("discord.Client.user", new_callable=PropertyMock)
async def test_discord_bot_splits_long_response(mock_user):
    agent_mock = MagicMock()
    agent_mock.chat.return_value = "A" * 2500
    bot = SteamDiscordBot(agent=agent_mock)

    bot_user = MagicMock(id=12345)
    mock_user.return_value = bot_user

    message = MagicMock()
    message.author = MagicMock(id=42)
    message.channel = MagicMock(id=77)
    message.mentions = [bot_user]
    message.content = "<@12345> dame una guia larga"
    message.reply = AsyncMock()
    message.channel.send = AsyncMock()
    message.channel.typing.return_value = _make_typing_ctx()

    await bot.on_message(message)

    message.reply.assert_called_once()
    message.channel.send.assert_called_once()
    assert len(message.reply.call_args.args[0]) <= 2000
    assert len(message.channel.send.call_args.args[0]) <= 2000
