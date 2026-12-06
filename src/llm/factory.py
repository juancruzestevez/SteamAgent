"""
Fábrica unificada de proveedores LLM (Chat y Visión) para SteamAgent.

Centraliza la instanciación de clientes LangChain (Groq, Gemini, OpenAI,
Anthropic), evita duplicación entre el agente y la herramienta de visión, y
provee validación real de conectividad contra la API del proveedor.
"""

from __future__ import annotations

import logging
from typing import Any

from src.config.settings import Settings
from src.config.settings import settings as default_settings

logger = logging.getLogger(__name__)


class LLMFactory:
    """Factoría para instanciar y verificar modelos de chat y visión."""

    @staticmethod
    def _instantiate(
        provider: str,
        model: str,
        api_key: str,
        temperature: float = 0.0,
        max_tokens: int | None = None,
    ) -> Any:
        provider = provider.lower()

        if provider == "groq":
            from langchain_groq import ChatGroq

            kwargs: dict[str, Any] = {
                "model": model,
                "temperature": temperature,
                "groq_api_key": api_key,
            }
            if max_tokens is not None:
                kwargs["max_tokens"] = max_tokens
            return ChatGroq(**kwargs)

        if provider == "gemini":
            from langchain_google_genai import ChatGoogleGenerativeAI

            kwargs = {
                "model": model,
                "temperature": temperature,
                "google_api_key": api_key,
            }
            if max_tokens is not None:
                kwargs["max_output_tokens"] = max_tokens
            return ChatGoogleGenerativeAI(**kwargs)

        if provider == "openai":
            from langchain_openai import ChatOpenAI

            kwargs = {
                "model": model,
                "temperature": temperature,
                "openai_api_key": api_key,
            }
            if max_tokens is not None:
                kwargs["max_tokens"] = max_tokens
            return ChatOpenAI(**kwargs)

        if provider == "anthropic":
            from langchain_anthropic import ChatAnthropic

            kwargs = {
                "model": model,
                "temperature": temperature,
                "anthropic_api_key": api_key,
            }
            if max_tokens is not None:
                kwargs["max_tokens"] = max_tokens
            return ChatAnthropic(**kwargs)

        raise ValueError(f"Proveedor LLM no soportado: '{provider}'")

    @classmethod
    def create_chat_llm(
        cls, cfg: Settings | None = None
    ) -> tuple[Any, str, str]:
        """Crea el LLM principal de chat."""
        active_cfg = cfg or default_settings
        provider = active_cfg.get_active_provider()
        model = active_cfg.get_active_model()
        api_key = active_cfg.get_active_api_key()

        llm = cls._instantiate(
            provider=provider,
            model=model,
            api_key=api_key,
            temperature=active_cfg.llm_temperature,
        )
        logger.info("LLM de chat creado → proveedor=%s, modelo=%s", provider, model)
        return llm, provider, model

    @classmethod
    def create_vision_llm(
        cls,
        cfg: Settings | None = None,
        max_tokens: int = 550,
    ) -> tuple[Any, str, str]:
        """Crea el LLM multimodal para análisis de capturas de pantalla."""
        active_cfg = cfg or default_settings
        provider = active_cfg.get_vision_provider()
        model = active_cfg.get_vision_model_for_provider(provider)
        api_key = active_cfg.get_api_key_for_provider(provider)
        if not api_key:
            raise RuntimeError(
                f"No se encontró API key para el proveedor de visión '{provider}'."
            )

        llm = cls._instantiate(
            provider=provider,
            model=model,
            api_key=api_key,
            temperature=0.0,
            max_tokens=max_tokens,
        )
        logger.info("LLM de visión creado → proveedor=%s, modelo=%s", provider, model)
        return llm, provider, model

    @classmethod
    def test_llm_connection(cls, cfg: Settings | None = None) -> tuple[bool, str]:
        """Verifica conectividad real haciendo una petición mínima al proveedor activo."""
        try:
            from langchain_core.messages import HumanMessage

            active_cfg = cfg or default_settings
            provider = active_cfg.get_active_provider()
            model = active_cfg.get_active_model()
            api_key = active_cfg.get_active_api_key()

            llm = cls._instantiate(
                provider=provider,
                model=model,
                api_key=api_key,
                temperature=0.0,
                max_tokens=8,
            )
            response = llm.invoke([HumanMessage(content="Responde solo: OK")])
            content = getattr(response, "content", "")
            if content is None:
                return False, f"IA ({provider.upper()}): respuesta vacía"
            return True, f"IA OK ({provider.upper()} - {model})"
        except Exception as e:
            logger.warning("Fallo al probar conexión con IA: %s", e)
            return False, f"IA Error: {e}"
