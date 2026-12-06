"""
Bot de Discord seguro y multi-sesión para SteamAgent.

Incluye:
- Aislamiento de memoria conversacional por ``(channel.id, author.id)``.
- Control de acceso opcional mediante ``allowed_user_ids``.
- Partición inteligente de respuestas mayores a 2000 caracteres.
- Comando rápido para limpiar la memoria de conversación.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from typing import Any

import discord
from discord.ext import commands

from src.utils.text import split_discord_message

logger = logging.getLogger(__name__)


class SteamDiscordBot(commands.Bot):
    """Bot de Discord para interactuar con SteamAgent."""

    def __init__(
        self,
        agent: Any,
        *args: Any,
        allowed_user_ids: set[int] | None = None,
        **kwargs: Any,
    ) -> None:
        intents = discord.Intents.default()
        intents.message_content = True

        super().__init__(*args, command_prefix="!", intents=intents, **kwargs)
        self.agent = agent
        self.allowed_user_ids: set[int] = set(allowed_user_ids or set())

    async def setup_hook(self) -> None:
        logger.info("Bot de Discord inicializado y sincronizando...")

    async def on_ready(self) -> None:
        logger.info("Conectado a Discord como %s (ID: %s)", self.user, self.user.id)
        print(f"👾 Bot online en Discord: {self.user}")

    def _is_user_authorized(self, user_id: int | None) -> bool:
        if not self.allowed_user_ids:
            return True
        return user_id in self.allowed_user_ids

    def _call_agent(self, content: str, session_id: str) -> str:
        """Invoca ``agent.chat`` pasando ``session_id`` si la firma lo acepta."""
        try:
            sig = inspect.signature(self.agent.chat)
            if "session_id" in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            ):
                return self.agent.chat(content, session_id=session_id)
        except (TypeError, ValueError):
            pass
        return self.agent.chat(content)

    async def on_message(self, message: discord.Message) -> None:
        if message.author == self.user:
            return

        if self.user in message.mentions:
            author_id = getattr(message.author, "id", None)
            if not self._is_user_authorized(author_id):
                logger.warning(
                    "Usuario no autorizado intentó usar el bot en Discord: %s", author_id
                )
                await message.reply(
                    "🔒 Este bot es privado y no tienes permisos para usarlo."
                )
                return

            clean_content = (
                message.content.replace(f"<@{self.user.id}>", "")
                .replace(f"<@!{self.user.id}>", "")
                .strip()
            )

            channel_id = getattr(getattr(message, "channel", None), "id", "dm")
            session_id = f"discord:{channel_id}:{author_id}"

            if not clean_content:
                await message.reply("¡Hola! ¿En qué puedo ayudarte con tus juegos hoy? 🎮")
                return

            if clean_content.lower() in ("limpiar", "reset", "clear", "!clear"):
                if hasattr(self.agent, "clear_memory"):
                    self.agent.clear_memory(session_id)
                await message.reply("🧹 Memoria de esta conversación reiniciada.")
                return

            try:
                async with message.channel.typing():
                    response = await asyncio.to_thread(
                        self._call_agent, clean_content, session_id
                    )

                chunks = split_discord_message(response, limit=2000)
                for idx, chunk in enumerate(chunks):
                    if idx == 0:
                        await message.reply(chunk)
                    else:
                        await message.channel.send(chunk)

            except Exception as e:
                logger.error("Error al procesar el mensaje en Discord: %s", e, exc_info=True)
                await message.reply(
                    "Uy, ocurrió un error técnico en mis circuitos y no pude responder tu pregunta. 🔧"
                )
