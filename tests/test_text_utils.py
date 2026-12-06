from src.utils.text import (
    clean_text_for_tts,
    split_discord_message,
    split_into_tts_chunks,
)


def test_clean_text_for_tts_removes_markdown_and_urls():
    raw = (
        "### Consejo rápido 🎮\n"
        "- Usa **esquive** contra [Margit](https://wiki.example.com/margit).\n"
        "- Más info en https://youtube.com/watch?v=12345 y `comando`.\n"
        "```python\nprint('ignorar')\n```"
    )
    cleaned = clean_text_for_tts(raw)
    assert "**" not in cleaned
    assert "###" not in cleaned
    assert "https://" not in cleaned
    assert "print(" not in cleaned
    assert "Margit" in cleaned
    assert "esquive" in cleaned


def test_split_into_tts_chunks_respects_sentences():
    text = (
        "Primera oración corta. "
        "Segunda oración también clara para hablar. "
        "Tercera oración pensada para forzar un segundo bloque de audio."
    )
    chunks = split_into_tts_chunks(text, max_chars=70)
    assert len(chunks) >= 2
    assert all(len(c) <= 80 for c in chunks)


def test_split_discord_message_handles_long_text():
    text = ("Linea de guia importante.\n") * 120
    parts = split_discord_message(text, limit=2000)
    assert len(parts) >= 2
    assert all(len(p) <= 2000 for p in parts)
