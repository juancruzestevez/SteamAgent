from unittest.mock import MagicMock, patch

from src.tools.vision import take_screenshot_and_analyze_tool


@patch("src.tools.vision.LLMFactory.create_vision_llm")
@patch("src.tools.vision.detect_active_monitor_index", return_value=1)
@patch("src.tools.vision.mss")
def test_take_screenshot_success(mock_mss, _mock_mon, mock_create_vision):
    mock_sct = MagicMock()
    mock_sct.monitors = [{}, {"width": 1920, "height": 1080}]

    mock_img = MagicMock()
    mock_img.size = (1920, 1080)
    mock_img.bgra = b"fake_bgra_bytes" * 1000
    mock_sct.grab.return_value = mock_img
    mock_mss.return_value.__enter__.return_value = mock_sct

    mock_vision_llm = MagicMock()
    mock_vision_llm.invoke.return_value = MagicMock(content="Veo al jefe final con poca vida.")
    mock_create_vision.return_value = (mock_vision_llm, "gemini", "gemini-2.0-flash")

    with patch("src.tools.vision.Image.frombytes") as mock_pil:
        mock_pil_img = MagicMock()
        mock_pil_img.save = MagicMock()
        mock_pil.return_value = mock_pil_img

        result = take_screenshot_and_analyze_tool("¿Cómo lo mato?")

    assert "Análisis" in result
    assert "jefe final" in result
    mock_vision_llm.invoke.assert_called_once()
