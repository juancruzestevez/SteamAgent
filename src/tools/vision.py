"""
Herramienta de visión de pantalla para SteamAgent.

Captura automáticamente el monitor donde está la ventana activa del usuario,
reduce la resolución para ahorrar tokens y utiliza ``LLMFactory.create_vision_llm``
(con soporte multimodal para Gemini, OpenAI, Anthropic y Groq Vision).
"""

from __future__ import annotations

import base64
import logging
from io import BytesIO

from langchain_core.messages import HumanMessage
from langchain_core.tools import StructuredTool
from mss import mss
from PIL import Image
from pydantic import BaseModel, Field

from src.api.local_steam import detect_active_monitor_index
from src.config.settings import settings
from src.llm.factory import LLMFactory

logger = logging.getLogger(__name__)


class AnalyzeScreenInput(BaseModel):
    query: str = Field(
        default="",
        description="Pregunta o duda específica del usuario sobre lo que aparece en pantalla.",
    )
    monitor_index: int | None = Field(
        default=None,
        ge=1,
        description="Índice opcional de monitor (1 = principal). Si se omite, se detecta el monitor activo.",
    )


def take_screenshot_and_analyze_tool(
    query: str = "",
    monitor_index: int | None = None,
) -> str:
    """Toma una captura de la pantalla activa y la analiza usando un LLM multimodal."""
    try:
        logger.debug("Tomando captura de pantalla...")
        with mss() as sct:
            if monitor_index is not None and 1 <= monitor_index < len(sct.monitors):
                idx = monitor_index
            else:
                idx = detect_active_monitor_index(sct.monitors)
            monitor = sct.monitors[idx]
            sct_img = sct.grab(monitor)
            img = Image.frombytes("RGB", sct_img.size, sct_img.bgra, "raw", "BGRX")

        # Reducir resolución para ahorrar tokens y acelerar inferencia
        img.thumbnail((1280, 720))

        buffered = BytesIO()
        img.save(buffered, format="JPEG", quality=82)
        img_str = base64.b64encode(buffered.getvalue()).decode("utf-8")

        vision_llm, provider, model_name = LLMFactory.create_vision_llm(
            cfg=settings, max_tokens=550
        )
        logger.debug("Analizando imagen con %s (%s)...", provider, model_name)

        prompt = (
            "Eres el módulo de visión de SteamAgent. Acabo de tomar una captura de pantalla "
            "del monitor activo del usuario.\n"
            f"Duda del usuario: '{query or 'Describe la situación actual del juego y cómo avanzar.'}'\n\n"
            "Describe con precisión y de forma concisa lo que ves: juego probable, escena/ubicación, "
            "enemigos o jefes, estado del HUD (vida, recursos, inventario), texto relevante en pantalla "
            "y obstáculos o pistas visuales."
        )

        message = HumanMessage(
            content=[
                {"type": "text", "text": prompt},
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{img_str}"},
                },
            ]
        )

        response = vision_llm.invoke([message])
        return f"Análisis de lo que el usuario está viendo ahora mismo:\n{response.content}"

    except Exception as e:
        logger.error("Error en módulo de visión: %s", e)
        return f"Error técnico al analizar la pantalla: {str(e)}"


def get_vision_tools() -> list[StructuredTool]:
    """Devuelve las herramientas de visión."""
    return [
        StructuredTool.from_function(
            func=take_screenshot_and_analyze_tool,
            name="analyze_screen",
            description=(
                "Toma una captura del monitor activo del usuario y la analiza visualmente. "
                "Úsala cuando el usuario diga que está atascado, pida que 'mires' algo o haga "
                "una pregunta visual ('¿qué hago aquí?', '¿cómo mato a este jefe?')."
            ),
            args_schema=AnalyzeScreenInput,
        )
    ]
