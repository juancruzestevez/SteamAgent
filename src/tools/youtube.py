"""
Herramienta de consulta de guías en YouTube mediante transcripciones.

Compatible tanto con ``youtube-transcript-api >= 1.0`` (``YouTubeTranscriptApi().fetch``)
como con la interfaz clásica ``get_transcript`` de versiones anteriores.
"""

from __future__ import annotations

import logging
import re
from urllib.parse import parse_qs, urlparse

from ddgs import DDGS
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field
from youtube_transcript_api import (
    NoTranscriptFound,
    TranscriptsDisabled,
    YouTubeTranscriptApi,
)

logger = logging.getLogger(__name__)


class YouTubeGuideInput(BaseModel):
    query: str = Field(
        ...,
        description="Tema o guía a buscar en YouTube (ej: 'Elden Ring Margit boss fight guide').",
    )


def _extract_video_id(href: str) -> str | None:
    """Extrae el ID de video de enlaces youtube.com/watch, youtu.be y shorts."""
    if "youtube.com/watch" in href:
        v = parse_qs(urlparse(href).query).get("v")
        return v[0] if v else None
    if "youtu.be/" in href:
        return href.split("youtu.be/", 1)[1].split("?", 1)[0].strip("/") or None
    if "youtube.com/shorts/" in href:
        return href.split("youtube.com/shorts/", 1)[1].split("?", 1)[0].strip("/") or None
    return None


def _fetch_transcript_texts(video_id: str, languages: list[str]) -> list[str]:
    """Obtiene los fragmentos de texto soportando youtube-transcript-api v1.x y v0.6.x."""
    if hasattr(YouTubeTranscriptApi, "get_transcript"):
        raw = YouTubeTranscriptApi.get_transcript(video_id, languages=languages)
    else:
        api = YouTubeTranscriptApi()
        raw = api.fetch(video_id, languages=languages)

    texts: list[str] = []
    for item in raw:
        if isinstance(item, dict):
            text = str(item.get("text", ""))
        else:
            text = str(getattr(item, "text", ""))
        if text:
            texts.append(text.replace("\n", " "))
    return texts


def get_youtube_transcript_tool(query: str) -> str:
    """Busca un video en YouTube y devuelve su transcripción limpia."""
    logger.debug("Buscando video de YouTube para: %s", query)
    try:
        with DDGS() as search:
            results = list(search.text(f"{query} site:youtube.com", max_results=5))

        if not results:
            return "No se encontraron videos de YouTube para esa búsqueda."

        video_url = None
        title = None
        video_id = None

        for r in results:
            href = r.get("href", "")
            extracted = _extract_video_id(href)
            if extracted:
                video_url = href
                title = r.get("title", "Video de YouTube")
                video_id = extracted
                break

        if not video_id:
            return "No se encontró un enlace válido de YouTube en los primeros resultados."

        logger.debug("Video encontrado: %s (ID: %s)", title, video_id)

        try:
            texts = _fetch_transcript_texts(video_id, languages=["es", "en"])
        except TranscriptsDisabled:
            return (
                f"Video encontrado ('{title}'), pero los subtítulos/transcripción "
                "están desactivados por el autor."
            )
        except NoTranscriptFound:
            return (
                f"Video encontrado ('{title}'), pero no hay transcripción disponible "
                "en español ni inglés."
            )

        full_text = re.sub(r"\s+", " ", " ".join(texts)).strip()

        max_chars = 15000
        truncated = False
        if len(full_text) > max_chars:
            full_text = full_text[:max_chars]
            truncated = True

        response = f"Video encontrado: {title}\nURL: {video_url}\n\nTranscripción:\n{full_text}"
        if truncated:
            response += "\n\n[Transcripción truncada por longitud...]"

        return response

    except Exception as e:
        logger.error("Error al procesar video de YouTube: %s", e)
        return f"Error al obtener la transcripción del video: {str(e)}"


def get_youtube_tools() -> list[StructuredTool]:
    """Devuelve las herramientas relacionadas con YouTube."""
    return [
        StructuredTool.from_function(
            func=get_youtube_transcript_tool,
            name="get_youtube_guide",
            description=(
                "Busca guías en video de YouTube y extrae su transcripción para obtener "
                "pasos detallados de un gameplay, puzzle o jefe."
            ),
            args_schema=YouTubeGuideInput,
        )
    ]
