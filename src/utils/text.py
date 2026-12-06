"""
Utilidades de limpieza y segmentación de texto para salida de voz (TTS) y Discord.
"""

from __future__ import annotations

import re

# Patrones compilados para limpieza de Markdown y URLs
_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^\)]+)\)")
_URL_RE = re.compile(r"https?://\S+")
_HEADER_RE = re.compile(r"^\s{0,3}#{1,6}\s+", re.MULTILINE)
_BULLET_RE = re.compile(r"^\s*[-*•]\s+", re.MULTILINE)
_EMPHASIS_RE = re.compile(r"(\*\*|__|\*|_|~~)")
_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F9FF"
    "\U0001FA00-\U0001FAFF"
    "\U00002600-\U000027BF"
    "]+",
    flags=re.UNICODE,
)
_MULTISPACE_RE = re.compile(r"\s+")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def clean_text_for_tts(text: str) -> str:
    """Limpia sintaxis Markdown, URLs y emojis para una lectura natural por TTS."""
    if not text:
        return ""

    cleaned = _CODE_BLOCK_RE.sub(" ", text)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _URL_RE.sub("", cleaned)
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = _HEADER_RE.sub("", cleaned)
    cleaned = _BULLET_RE.sub("", cleaned)
    cleaned = _EMPHASIS_RE.sub("", cleaned)
    cleaned = _EMOJI_RE.sub("", cleaned)
    cleaned = cleaned.replace("\n", ". ")
    cleaned = _MULTISPACE_RE.sub(" ", cleaned).strip()
    # Evitar doble puntuación creada por saltos de línea
    cleaned = re.sub(r"\.\s*\.", ".", cleaned)
    cleaned = re.sub(r":\s*\.", ":", cleaned)
    return cleaned.strip()


def split_into_tts_chunks(text: str, max_chars: int = 220) -> list[str]:
    """Divide texto limpio en fragmentos cortos por oración para bajar latencia de TTS."""
    cleaned = clean_text_for_tts(text)
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]

    sentences = _SENTENCE_SPLIT_RE.split(cleaned)
    chunks: list[str] = []
    current = ""

    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence:
            continue
        if not current:
            current = sentence
        elif len(current) + 1 + len(sentence) <= max_chars:
            current = f"{current} {sentence}"
        else:
            chunks.append(current)
            current = sentence

    if current:
        chunks.append(current)

    return chunks


def split_discord_message(text: str, limit: int = 2000) -> list[str]:
    """Parte mensajes largos para Discord respetando saltos de línea cuando es posible."""
    if len(text) <= limit:
        return [text]

    parts: list[str] = []
    remaining = text
    while len(remaining) > limit:
        split_at = remaining.rfind("\n", 0, limit)
        if split_at == -1 or split_at < limit // 2:
            split_at = remaining.rfind(" ", 0, limit)
        if split_at == -1:
            split_at = limit
        parts.append(remaining[:split_at].rstrip())
        remaining = remaining[split_at:].lstrip()

    if remaining:
        parts.append(remaining)
    return parts
