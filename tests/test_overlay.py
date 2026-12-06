"""Tests para el HUD flotante en segundo plano (animador, renderizador y utilidades)."""

from __future__ import annotations

import numpy as np
from PIL import Image

from src.ui.overlay import (
    HUDAnimator,
    HUDRenderer,
    OverlayManager,
    compute_window_origin,
    normalize_overlay_position,
    rgba_image_to_premultiplied_bgra,
)


def test_normalize_overlay_position():
    assert normalize_overlay_position("top-left") == "top-left"
    assert normalize_overlay_position("BOTTOM-RIGHT") == "bottom-right"
    assert normalize_overlay_position("invalid-corner") == "top-right"
    assert normalize_overlay_position(None) == "top-right"


def test_compute_window_origin_all_corners():
    work_area = (0, 0, 1920, 1040)
    win_w, win_h = 286, 128

    x_tr, y_tr = compute_window_origin(work_area, win_w, win_h, "top-right", dpi_scale=1.0)
    x_tl, y_tl = compute_window_origin(work_area, win_w, win_h, "top-left", dpi_scale=1.0)
    x_br, y_br = compute_window_origin(work_area, win_w, win_h, "bottom-right", dpi_scale=1.0)
    x_bl, y_bl = compute_window_origin(work_area, win_w, win_h, "bottom-left", dpi_scale=1.0)

    assert x_tr > x_tl
    assert y_br > y_tr
    assert x_br == x_tr
    assert x_bl == x_tl
    assert y_tl == y_tr
    assert y_bl == y_br


def test_hud_animator_smooth_transitions_and_idle_sleep():
    anim = HUDAnimator(hotkey="f9", position="top-right")
    frame, needs_more = anim.step(0.016)
    assert frame.visibility == 0.0
    assert needs_more is False

    # Activar → entra suavemente hacia IDLE
    anim.set_state("IDLE")
    frame1, more1 = anim.step(0.05)
    assert 0.0 < frame1.visibility < 1.0
    assert more1 is True

    for _ in range(120):
        frame_idle, more_idle = anim.step(0.03)
    assert frame_idle.visibility == 1.0
    assert frame_idle.visual_state == "IDLE"
    assert more_idle is False  # Quieto en IDLE → 0% CPU

    # Grabar → expande cápsula, sube glow y reacciona al nivel de audio
    anim.set_state("RECORDING")
    anim.set_audio_level(0.85)
    for _ in range(40):
        frame_rec, more_rec = anim.step(0.02)
    assert frame_rec.visual_state == "RECORDING"
    assert frame_rec.pill_width > frame_idle.pill_width + 60
    assert frame_rec.glow_strength > 0.9
    assert frame_rec.audio_level > 0.5
    assert more_rec is True

    # Pensando → cambia color hacia azul Steam y mantiene animación del loader
    anim.set_state("THINKING")
    for _ in range(45):
        frame_think, more_think = anim.step(0.02)
    assert frame_think.visual_state == "THINKING"
    assert frame_think.accent_rgb[2] > frame_think.accent_rgb[0]  # Más azul que rojo
    assert more_think is True

    # Detener → desaparece suavemente hasta visibilidad 0
    anim.set_state("STOPPED")
    for _ in range(120):
        frame_end, more_end = anim.step(0.03)
    assert frame_end.visibility == 0.0
    assert more_end is False


def test_hud_renderer_produces_clean_frames_without_edge_clipping():
    renderer = HUDRenderer(dpi_scale=1.0)
    anim = HUDAnimator(hotkey="f9", position="top-right")

    # Frame oculto → totalmente transparente
    hidden_frame, _ = anim.step(0.016)
    hidden_img = renderer.render(hidden_frame)
    assert hidden_img.size == (renderer.width, renderer.height)
    assert np.asarray(hidden_img)[:, :, 3].max() == 0

    for state in ("IDLE", "RECORDING", "TRANSCRIBING", "THINKING", "SPEAKING", "ERROR"):
        anim = HUDAnimator(hotkey="f9", position="top-right")
        anim.set_state(state)
        for _ in range(45):
            if state == "RECORDING":
                anim.set_audio_level(0.92)
            frame, _ = anim.step(0.03)
        img = renderer.render(frame)
        arr = np.asarray(img)
        alpha = arr[:, :, 3]
        assert alpha.max() > 180, f"Estado {state} debe renderizar contenido visible"
        # Los 2 píxeles exteriores del lienzo deben estar prácticamente en 0 (sin recortes de glow)
        assert int(alpha[0, :].max()) <= 3
        assert int(alpha[-1, :].max()) <= 3
        assert int(alpha[:, 0].max()) <= 3
        assert int(alpha[:, -1].max()) <= 3


def test_rgba_to_premultiplied_bgra():
    img = Image.new("RGBA", (2, 1), (200, 100, 50, 128))
    raw = rgba_image_to_premultiplied_bgra(img)
    arr = np.frombuffer(raw, dtype=np.uint8).reshape((1, 2, 4))
    # B, G, R premultiplicados por 128/255 (~0.502), A = 128
    assert arr[0, 0, 3] == 128
    assert abs(int(arr[0, 0, 0]) - 25) <= 1  # B
    assert abs(int(arr[0, 0, 1]) - 50) <= 1  # G
    assert abs(int(arr[0, 0, 2]) - 100) <= 1  # R


def test_overlay_manager_disabled_by_env(monkeypatch):
    monkeypatch.setenv("STEAMAGENT_DISABLE_OVERLAY", "1")
    mgr = OverlayManager(enabled=True, position="bottom-left", hotkey="f8")
    assert mgr.is_supported is False
    assert mgr.position == "bottom-left"
    assert mgr.preview_demo() is False
    mgr.set_state("IDLE")
    mgr.set_audio_level(0.5)
    mgr.stop()
