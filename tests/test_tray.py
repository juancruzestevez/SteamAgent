"""Tests para el icono en bandeja del sistema (System Tray) y cierre a segundo plano."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import numpy as np

from src.ui.api import BridgeAPI
from src.ui.tray import TrayManager, build_tray_tooltip, create_tray_icon_image


def test_create_tray_icon_image_distinguishes_active_voice():
    idle_img = create_tray_icon_image(voice_active=False, size=64)
    active_img = create_tray_icon_image(voice_active=True, size=64)

    assert idle_img.size == (64, 64)
    assert active_img.size == (64, 64)
    # La versión activa debe diferir (punto ámbar + borde ámbar)
    assert not np.array_equal(np.asarray(idle_img), np.asarray(active_img))


def test_build_tray_tooltip():
    assert "Voz activa" in build_tray_tooltip(True, "f8")
    assert "F8" in build_tray_tooltip(True, "f8")
    assert "segundo plano" in build_tray_tooltip(False, "f9")


def test_tray_manager_disabled_by_env(monkeypatch):
    monkeypatch.setenv("STEAMAGENT_DISABLE_TRAY", "1")
    mgr = TrayManager(
        on_open=lambda: None,
        on_toggle_voice=lambda: None,
        on_quit=lambda: None,
        is_voice_active=lambda: False,
    )
    assert mgr.is_supported is False
    mgr.start()
    mgr.update_status(voice_active=True, hotkey="F9")
    mgr.show_notification("Test", "Msg")
    mgr.stop()


def test_bridge_api_close_hides_to_tray_and_quit_exits(monkeypatch, tmp_path):
    monkeypatch.setenv("STEAMAGENT_DISABLE_OVERLAY", "1")
    monkeypatch.setenv("STEAMAGENT_DISABLE_TRAY", "1")
    api = BridgeAPI(memory_db_path=tmp_path / "memory.db")
    fake_window = MagicMock()
    api.set_window(fake_window)

    # Simular soporte de tray activo
    fake_tray = MagicMock()
    fake_tray.is_supported = True
    api._tray = fake_tray

    with patch("src.ui.api.settings") as mock_settings:
        mock_settings.close_to_tray = True
        mock_settings.voice_hotkey = "f9"

        # Botón X → oculta en bandeja en vez de destruir ventana
        api.close_window()
        fake_window.hide.assert_called_once()
        fake_window.destroy.assert_not_called()
        fake_tray.show_notification.assert_called_once()

        # Evento closing (Alt+F4) → devuelve False para cancelar cierre
        assert api.handle_window_closing() is False

        # Restaurar ventana desde tray
        api.show_window()
        fake_window.show.assert_called_once()
        fake_window.restore.assert_called_once()

        # Salir desde menú de bandeja → detiene y destruye ventana
        api.quit_app()
        fake_tray.stop.assert_called_once()
        fake_window.destroy.assert_called_once()
