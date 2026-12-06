from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from src.tools.youtube import _extract_video_id, get_youtube_transcript_tool


def test_extract_video_id_variants():
    assert _extract_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert _extract_video_id("https://youtu.be/abc12345?t=42") == "abc12345"
    assert _extract_video_id("https://www.youtube.com/shorts/shortID99") == "shortID99"


@patch("src.tools.youtube.DDGS")
@patch("src.tools.youtube.YouTubeTranscriptApi")
def test_get_youtube_transcript_v1_fetch_api(mock_yt_cls, mock_ddgs):
    """Soporta youtube-transcript-api >= 1.0 con instancia .fetch() y objetos snippet."""
    mock_search = MagicMock()
    mock_search.text.return_value = [
        {"href": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "title": "Guía Jefe Final"}
    ]
    mock_ddgs.return_value.__enter__.return_value = mock_search

    # Simular clase v1.x (sin get_transcript estático)
    del mock_yt_cls.get_transcript
    mock_yt_instance = MagicMock()
    mock_yt_instance.fetch.return_value = [
        SimpleNamespace(text="Esquiva hacia la izquierda"),
        SimpleNamespace(text="y ataca por la espalda."),
    ]
    mock_yt_cls.return_value = mock_yt_instance

    result = get_youtube_transcript_tool("Elden Ring guide")

    assert "Guía Jefe Final" in result
    assert "Esquiva hacia la izquierda y ataca por la espalda." in result
    mock_yt_instance.fetch.assert_called_once_with("dQw4w9WgXcQ", languages=["es", "en"])


@patch("src.tools.youtube.DDGS")
@patch("src.tools.youtube.YouTubeTranscriptApi")
def test_get_youtube_transcript_no_subs(mock_yt_cls, mock_ddgs):
    from youtube_transcript_api import TranscriptsDisabled

    mock_search = MagicMock()
    mock_search.text.return_value = [
        {"href": "https://youtu.be/test1234", "title": "Video sin subs"}
    ]
    mock_ddgs.return_value.__enter__.return_value = mock_search

    mock_yt_cls.get_transcript.side_effect = TranscriptsDisabled("test1234")

    result = get_youtube_transcript_tool("Test")
    assert "están desactivados por el autor" in result
