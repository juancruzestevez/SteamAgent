"""
HUD flotante nativo (overlay en segundo plano) para SteamAgent.

Diseñado para juegos en modo ventana / ventana sin bordes:
- Ventana Win32 nativa con ``UpdateLayeredWindow`` y alfa real de 8 bits por píxel
  (sin cajas oscuras, sin bordes serrucho ni chroma-key).
- 100% click-through (``WS_EX_TRANSPARENT``), siempre encima (``WS_EX_TOPMOST``),
  oculta de la barra de tareas y Alt+Tab (``WS_EX_TOOLWINDOW``) y nunca roba foco
  al juego (``WS_EX_NOACTIVATE``).
- Animaciones fluidas a 60 FPS solo cuando está animando; 0% CPU cuando está
  oculta o quieta en estado IDLE.
- Estados visuales con transiciones continuas (morfismo de tamaño, color, glow,
  deslizamiento y opacidad):
  - ``IDLE``: indicador compacto y discreto con tecla PTT (p. ej. F9).
  - ``RECORDING``: glow cálido ámbar reactivo en tiempo real al nivel de micrófono
    + ecualizador vivo de 5 barras.
  - ``TRANSCRIBING`` / ``THINKING``: transición a azul Steam con loader orbital
    de arco difuminado que indica procesamiento/pensamiento.
  - ``SPEAKING``: pulso esmeralda suave con ondas acústicas.
  - ``ERROR``: pulso coral breve y claro.
"""

from __future__ import annotations

import ctypes
import logging
import math
import os
import sys
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger(__name__)

VALID_OVERLAY_POSITIONS = ("top-right", "top-left", "bottom-right", "bottom-left")

# Paleta coherente con SteamAgent Desktop (Valve Steel + Signal Amber + Steam Blue)
COLOR_BG_CORE = (19, 24, 32)  # #131820
COLOR_BORDER_IDLE = (66, 82, 104)  # #425268
COLOR_TEXT_PRIMARY = (237, 241, 247)  # #edf1f7
COLOR_TEXT_SECONDARY = (154, 168, 186)  # #9aa8ba
COLOR_AMBER = (232, 163, 61)  # #e8a33d
COLOR_AMBER_GLOW = (245, 166, 35)  # #f5a623
COLOR_AMBER_BRIGHT = (255, 214, 128)  # #ffd680
COLOR_STEAM_BLUE = (79, 163, 255)  # #4fa3ff
COLOR_STEAM_BRIGHT = (176, 218, 255)  # #b0daff
COLOR_EMERALD = (70, 184, 122)  # #46b87a
COLOR_CORAL = (224, 93, 93)  # #e05d5d


@dataclass(frozen=True)
class _StateStyle:
    width: float
    height: float
    accent: tuple[float, float, float]
    glow_color: tuple[float, float, float]
    glow_strength: float
    bg_alpha: float
    label: str
    animated: bool


_STATE_STYLES: dict[str, _StateStyle] = {
    "IDLE": _StateStyle(
        width=82.0,
        height=34.0,
        accent=COLOR_AMBER,
        glow_color=COLOR_AMBER,
        glow_strength=0.14,
        bg_alpha=0.82,
        label="",
        animated=False,
    ),
    "RECORDING": _StateStyle(
        width=186.0,
        height=42.0,
        accent=COLOR_AMBER,
        glow_color=COLOR_AMBER_GLOW,
        glow_strength=1.0,
        bg_alpha=0.92,
        label="Escuchando",
        animated=True,
    ),
    "TRANSCRIBING": _StateStyle(
        width=154.0,
        height=42.0,
        accent=COLOR_STEAM_BLUE,
        glow_color=COLOR_STEAM_BLUE,
        glow_strength=0.58,
        bg_alpha=0.91,
        label="Procesando",
        animated=True,
    ),
    "THINKING": _StateStyle(
        width=142.0,
        height=42.0,
        accent=COLOR_STEAM_BLUE,
        glow_color=COLOR_STEAM_BLUE,
        glow_strength=0.72,
        bg_alpha=0.92,
        label="Pensando",
        animated=True,
    ),
    "SPEAKING": _StateStyle(
        width=136.0,
        height=42.0,
        accent=COLOR_EMERALD,
        glow_color=COLOR_EMERALD,
        glow_strength=0.56,
        bg_alpha=0.90,
        label="Hablando",
        animated=True,
    ),
    "ERROR": _StateStyle(
        width=140.0,
        height=40.0,
        accent=COLOR_CORAL,
        glow_color=COLOR_CORAL,
        glow_strength=0.65,
        bg_alpha=0.92,
        label="Error de voz",
        animated=True,
    ),
}


def normalize_overlay_position(position: str | None) -> str:
    """Normaliza la esquina del HUD a un valor soportado."""
    pos = (position or "top-right").strip().lower()
    return pos if pos in VALID_OVERLAY_POSITIONS else "top-right"


def _exp_smooth(current: float, target: float, speed: float, dt: float) -> float:
    """Interpolación exponencial independiente del framerate."""
    factor = 1.0 - math.exp(-speed * max(dt, 0.0))
    return current + (target - current) * factor


def _ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    inv = 1.0 - t
    return 1.0 - inv * inv * inv


@dataclass
class HUDFrameState:
    """Snapshot interpolado listo para renderizar en un frame."""

    visual_state: str
    prev_visual_state: str
    content_blend: float
    visibility: float
    pill_width: float
    pill_height: float
    accent_rgb: tuple[float, float, float]
    glow_rgb: tuple[float, float, float]
    glow_strength: float
    bg_alpha: float
    audio_level: float
    peak_pulse: float
    elapsed: float
    hotkey: str
    position: str


class HUDAnimator:
    """Máquina de estados e interpolador continuo para el HUD flotante."""

    def __init__(self, hotkey: str = "F9", position: str = "top-right") -> None:
        self._hotkey = (hotkey or "F9").upper()
        self._position = normalize_overlay_position(position)
        self._enabled = True

        self._target_state = "STOPPED"
        self._visual_state = "IDLE"
        self._prev_visual_state = "IDLE"
        self._content_blend = 1.0

        idle = _STATE_STYLES["IDLE"]
        self._visibility = 0.0
        self._pill_w = idle.width
        self._pill_h = idle.height
        self._accent = list(idle.accent)
        self._glow_rgb = list(idle.glow_color)
        self._glow_strength = idle.glow_strength
        self._bg_alpha = idle.bg_alpha

        self._target_audio = 0.0
        self._smooth_audio = 0.0
        self._peak_pulse = 0.0
        self._elapsed = 0.0

    @property
    def target_state(self) -> str:
        return self._target_state

    @property
    def is_visible(self) -> bool:
        return self._visibility > 0.005

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)

    def set_hotkey(self, hotkey: str) -> None:
        self._hotkey = (hotkey or "F9").strip().upper() or "F9"

    def set_position(self, position: str) -> None:
        self._position = normalize_overlay_position(position)

    def set_state(self, state: str) -> None:
        norm = (state or "STOPPED").strip().upper()
        if norm not in _STATE_STYLES and norm != "STOPPED":
            norm = "IDLE"
        if norm != self._target_state:
            self._target_state = norm
            if norm != "STOPPED" and norm != self._visual_state:
                self._prev_visual_state = self._visual_state
                self._visual_state = norm
                self._content_blend = 0.0
                # Si está apareciendo desde oculto, inicializar dimensiones directo al estado
                if self._visibility < 0.05:
                    style = _STATE_STYLES[norm]
                    self._pill_w = style.width
                    self._pill_h = style.height
                    self._accent = list(style.accent)
                    self._glow_rgb = list(style.glow_color)
                    self._glow_strength = style.glow_strength
                    self._bg_alpha = style.bg_alpha
                    self._content_blend = 1.0
            if norm != "RECORDING":
                self._target_audio = 0.0

    def set_audio_level(self, level: float) -> None:
        clamped = max(0.0, min(1.0, float(level)))
        self._target_audio = clamped
        if clamped > 0.35 and clamped > self._smooth_audio + 0.08:
            self._peak_pulse = min(1.0, max(self._peak_pulse, clamped))

    def step(self, dt: float) -> tuple[HUDFrameState, bool]:
        """Avanza la animación ``dt`` segundos. Devuelve ``(frame_state, needs_more_frames)``."""
        dt = max(0.0, min(dt, 0.1))
        self._elapsed += dt

        want_visible = self._enabled and (self._target_state != "STOPPED")
        target_vis = 1.0 if want_visible else 0.0

        vis_speed = 11.0 if want_visible else 13.0
        self._visibility = _exp_smooth(self._visibility, target_vis, vis_speed, dt)
        if abs(self._visibility - target_vis) < 0.004:
            self._visibility = target_vis

        style = _STATE_STYLES.get(self._visual_state, _STATE_STYLES["IDLE"])

        # Ajustar ancho si el hotkey en IDLE es largo (ej. SCROLL_LOCK -> SCRLK)
        target_w = style.width
        if self._visual_state == "IDLE":
            hk_display = _format_hotkey_label(self._hotkey)
            extra = max(0, len(hk_display) - 2) * 7.0
            target_w = style.width + extra

        self._pill_w = _exp_smooth(self._pill_w, target_w, 13.5, dt)
        self._pill_h = _exp_smooth(self._pill_h, style.height, 13.5, dt)
        self._glow_strength = _exp_smooth(self._glow_strength, style.glow_strength, 10.0, dt)
        self._bg_alpha = _exp_smooth(self._bg_alpha, style.bg_alpha, 10.0, dt)

        for idx in range(3):
            self._accent[idx] = _exp_smooth(self._accent[idx], style.accent[idx], 11.0, dt)
            self._glow_rgb[idx] = _exp_smooth(self._glow_rgb[idx], style.glow_color[idx], 11.0, dt)

        if self._content_blend < 1.0:
            self._content_blend = min(1.0, self._content_blend + dt * 5.8)

        # Suavizado rápido al subir, más orgánico al bajar (estilo VU-meter profesional)
        audio_speed = 24.0 if self._target_audio >= self._smooth_audio else 10.5
        self._smooth_audio = _exp_smooth(self._smooth_audio, self._target_audio, audio_speed, dt)
        if self._smooth_audio < 0.005 and self._target_audio == 0.0:
            self._smooth_audio = 0.0

        if self._peak_pulse > 0.0:
            self._peak_pulse = max(0.0, self._peak_pulse - dt * 1.9)

        # Determinar si debemos seguir animando a 60 FPS o podemos dormir a 0% CPU
        settled = (
            abs(self._visibility - target_vis) < 0.004
            and abs(self._pill_w - target_w) < 0.25
            and abs(self._pill_h - style.height) < 0.25
            and abs(self._glow_strength - style.glow_strength) < 0.006
            and self._content_blend >= 0.999
            and self._smooth_audio < 0.005
            and self._peak_pulse <= 0.001
            and all(abs(self._accent[i] - style.accent[i]) < 0.8 for i in range(3))
        )

        needs_more = (not settled) or (want_visible and style.animated)

        frame = HUDFrameState(
            visual_state=self._visual_state,
            prev_visual_state=self._prev_visual_state,
            content_blend=self._content_blend,
            visibility=self._visibility,
            pill_width=self._pill_w,
            pill_height=self._pill_h,
            accent_rgb=(self._accent[0], self._accent[1], self._accent[2]),
            glow_rgb=(self._glow_rgb[0], self._glow_rgb[1], self._glow_rgb[2]),
            glow_strength=self._glow_strength,
            bg_alpha=self._bg_alpha,
            audio_level=self._smooth_audio,
            peak_pulse=self._peak_pulse,
            elapsed=self._elapsed,
            hotkey=self._hotkey,
            position=self._position,
        )
        return frame, needs_more


def _format_hotkey_label(hotkey: str) -> str:
    """Compacta nombres largos de tecla para la micro-tecla del HUD."""
    raw = (hotkey or "F9").strip().upper()
    aliases = {
        "SCROLL_LOCK": "SCRLK",
        "CAPS_LOCK": "CAPS",
        "NUM_LOCK": "NUMLK",
        "PRINT_SCREEN": "PRTSC",
        "SPACE": "SPC",
    }
    return aliases.get(raw, raw[:6])


def _load_font(candidates: tuple[str, ...], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    win_fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    search_dirs = [win_fonts, "/usr/share/fonts/truetype/dejavu", "/System/Library/Fonts"]
    for name in candidates:
        for base in search_dirs:
            path = os.path.join(base, name)
            if os.path.isfile(path):
                try:
                    return ImageFont.truetype(path, size=size)
                except Exception:
                    continue
        try:
            return ImageFont.truetype(name, size=size)
        except Exception:
            continue
    return ImageFont.load_default()


class HUDRenderer:
    """Renderizador RGBA de alta precisión (SDF analítico + 2x supersampling)."""

    LOGICAL_WIDTH = 286
    LOGICAL_HEIGHT = 128
    GLOW_MARGIN = 42  # Margen transparente amplio para que el glow jamás toque los bordes

    def __init__(self, dpi_scale: float = 1.0) -> None:
        self.dpi_scale = max(1.0, min(2.5, float(dpi_scale)))
        self.width = int(round(self.LOGICAL_WIDTH * self.dpi_scale))
        self.height = int(round(self.LOGICAL_HEIGHT * self.dpi_scale))

        # Rejilla de coordenadas lógicas precalculada para SDF ultra rápido (<0.5ms/frame)
        xs = (np.arange(self.width, dtype=np.float32) + 0.5) / self.dpi_scale
        ys = (np.arange(self.height, dtype=np.float32) + 0.5) / self.dpi_scale
        self._xx, self._yy = np.meshgrid(xs, ys)

        # Fuentes renderizadas a 2x para downscale LANCZOS ultra nítido
        ss = 2.0 * self.dpi_scale
        self._font_label = _load_font(
            ("seguisb.ttf", "bahnschrift.ttf", "segoeui.ttf", "DejaVuSans-Bold.ttf"),
            max(14, int(round(13.0 * ss))),
        )
        self._font_keycap = _load_font(
            ("consolab.ttf", "seguisb.ttf", "DejaVuSansMono-Bold.ttf"),
            max(12, int(round(10.5 * ss))),
        )

    def _pill_anchor_center(self, frame: HUDFrameState) -> tuple[float, float]:
        """Calcula el centro (cx, cy) en coordenadas lógicas anclado a la esquina elegida."""
        w = frame.pill_width
        h = frame.pill_height
        pad = float(self.GLOW_MARGIN)

        # Anclaje horizontal: la cápsula se expande hacia el interior de la pantalla
        if frame.position.endswith("right"):
            cx = (self.LOGICAL_WIDTH - pad) - (w * 0.5)
        else:
            cx = pad + (w * 0.5)

        # Deslizamiento suave de entrada/salida hacia el borde más cercano
        eased = _ease_out_cubic(frame.visibility)
        slide_px = (1.0 - eased) * 14.0
        if frame.position.startswith("top"):
            cy = pad + (h * 0.5) - slide_px
        else:
            cy = (self.LOGICAL_HEIGHT - pad) - (h * 0.5) + slide_px

        return cx, cy

    def render(self, frame: HUDFrameState) -> Image.Image:
        """Genera una imagen PIL ``RGBA`` lista para premultiplicación o exportación."""
        if frame.visibility <= 0.002:
            return Image.new("RGBA", (self.width, self.height), (0, 0, 0, 0))

        eased_vis = _ease_out_cubic(frame.visibility)
        scale = 0.90 + 0.10 * eased_vis

        cx, cy = self._pill_anchor_center(frame)
        pw = frame.pill_width * scale
        ph = frame.pill_height * scale
        radius = ph * 0.5
        half_w = max(0.0, pw * 0.5 - radius)
        half_h = max(0.0, ph * 0.5 - radius)

        # ------------------------------------------------------------------
        # 1. Capa base en numpy: sombra + glow radial multi-capa + cápsula SDF
        # ------------------------------------------------------------------
        dx = np.maximum(np.abs(self._xx - cx) - half_w, 0.0)
        dy = np.maximum(np.abs(self._yy - cy) - half_h, 0.0)
        dist = np.hypot(dx, dy) - radius  # <=0 interior, >0 exterior

        # Sombra suave desplazada hacia abajo para legibilidad sobre juegos claros
        sdy = np.maximum(np.abs(self._yy - (cy + 3.5)) - half_h, 0.0)
        sdist = np.hypot(dx, sdy) - radius
        shadow_edge = np.clip((self.GLOW_MARGIN - 5.0 - np.maximum(sdist, 0.0)) / 10.0, 0.0, 1.0)
        shadow_alpha = (
            np.where(sdist > -2.0, np.exp(-np.maximum(sdist, 0.0) / 8.0) * 0.34, 0.34)
            * shadow_edge
            * eased_vis
        )

        # Intensidad del glow (respira suavemente y reacciona al volumen de voz en RECORDING)
        breathe = 0.5 + 0.5 * math.sin(frame.elapsed * (4.4 if frame.visual_state == "RECORDING" else 2.8))
        audio_boost = frame.audio_level * 0.55 if frame.visual_state == "RECORDING" else 0.0
        g_strength = frame.glow_strength * (0.86 + 0.18 * breathe + audio_boost)
        g_strength = min(1.45, max(0.0, g_strength)) * eased_vis

        out_dist = np.maximum(dist, 0.0)
        # Dos capas de aura: halo interno concentrado + resplandor externo ambiental suave sin recortes
        spread_inner = 7.0 + 3.5 * frame.audio_level
        spread_outer = 15.5 + 5.5 * frame.audio_level
        glow_inner = np.exp(-((out_dist / spread_inner) ** 1.35)) * 0.56 * g_strength
        glow_outer = np.exp(-((out_dist / spread_outer) ** 1.65)) * 0.30 * g_strength
        # Atenuación suave al acercarse al borde del lienzo para garantizar 0% de clipping
        edge_fade = np.clip((self.GLOW_MARGIN - 3.0 - out_dist) / 10.0, 0.0, 1.0)
        glow_alpha = np.clip((glow_inner + glow_outer) * edge_fade, 0.0, 0.92)

        # Onda de expansión acústica sutil alrededor de la cápsula al hablar fuerte
        if frame.visual_state == "RECORDING" and frame.peak_pulse > 0.02:
            ring_radius = (1.0 - frame.peak_pulse) * 20.0 + 3.0
            ring_band = np.exp(-(((out_dist - ring_radius) / 2.2) ** 2))
            ring_alpha = ring_band * (frame.peak_pulse ** 1.2) * 0.42 * eased_vis
            glow_alpha = np.clip(glow_alpha + ring_alpha, 0.0, 0.96)

        # Composición en espacio lineal flotante (H, W, 4) premultiplicado para mezclar capas limpias
        out_r = np.zeros((self.height, self.width), dtype=np.float32)
        out_g = np.zeros((self.height, self.width), dtype=np.float32)
        out_b = np.zeros((self.height, self.width), dtype=np.float32)
        out_a = np.zeros((self.height, self.width), dtype=np.float32)

        def _over(r: np.ndarray | float, g: np.ndarray | float, b: np.ndarray | float, a: np.ndarray) -> None:
            nonlocal out_r, out_g, out_b, out_a
            inv = 1.0 - a
            out_r = r * a + out_r * inv
            out_g = g * a + out_g * inv
            out_b = b * a + out_b * inv
            out_a = a + out_a * inv

        # Sombra negra debajo
        _over(4.0, 6.0, 10.0, shadow_alpha)

        # Halo de glow por fuera
        gr, gg, gb = frame.glow_rgb
        _over(gr, gg, gb, glow_alpha)

        # Cuerpo de la cápsula (antialiased subpíxel en bordes con gradiente vertical sutil)
        px_aa = 1.0 / self.dpi_scale
        fill_cov = np.clip(0.5 - dist / px_aa, 0.0, 1.0)
        # Gradiente sutil metálico estilo Valve Steel + leve baño del color activo en borde superior
        vert_t = np.clip((self._yy - (cy - ph * 0.5)) / max(ph, 1.0), 0.0, 1.0)
        tint_mix = min(0.22, 0.05 + 0.14 * frame.glow_strength)
        top_r = COLOR_BG_CORE[0] + 13.0 + (frame.accent_rgb[0] - COLOR_BG_CORE[0]) * tint_mix
        top_g = COLOR_BG_CORE[1] + 14.0 + (frame.accent_rgb[1] - COLOR_BG_CORE[1]) * tint_mix
        top_b = COLOR_BG_CORE[2] + 16.0 + (frame.accent_rgb[2] - COLOR_BG_CORE[2]) * tint_mix
        bot_r, bot_g, bot_b = float(COLOR_BG_CORE[0]), float(COLOR_BG_CORE[1]), float(COLOR_BG_CORE[2])

        body_r = top_r * (1.0 - vert_t) + bot_r * vert_t
        body_g = top_g * (1.0 - vert_t) + bot_g * vert_t
        body_b = top_b * (1.0 - vert_t) + bot_b * vert_t
        body_a = fill_cov * frame.bg_alpha * eased_vis
        _over(body_r, body_g, body_b, body_a)

        # Borde hairline luminoso (1.25px) que se tiñe suavemente del color activo
        border_mask = np.clip(1.0 - np.abs(dist + 0.6) / (0.85 * px_aa), 0.0, 1.0)
        border_tint = min(1.0, 0.25 + 0.75 * frame.glow_strength)
        br = COLOR_BORDER_IDLE[0] * (1.0 - border_tint) + frame.accent_rgb[0] * border_tint
        bg = COLOR_BORDER_IDLE[1] * (1.0 - border_tint) + frame.accent_rgb[1] * border_tint
        bb = COLOR_BORDER_IDLE[2] * (1.0 - border_tint) + frame.accent_rgb[2] * border_tint
        border_a = border_mask * (0.55 + 0.35 * min(1.0, frame.glow_strength)) * eased_vis
        _over(br, bg, bb, border_a)

        # Brillo especular finísimo en el canto superior interior
        spec_mask = np.clip(1.0 - np.abs(dist + 1.5) / (0.8 * px_aa), 0.0, 1.0) * np.clip(1.0 - vert_t * 2.6, 0.0, 1.0)
        _over(255.0, 255.0, 255.0, spec_mask * 0.14 * eased_vis)

        # ------------------------------------------------------------------
        # 2. Spinner orbital analítico (cometa suave con gradiente angular) en THINKING / TRANSCRIBING
        # ------------------------------------------------------------------
        if frame.visual_state in ("THINKING", "TRANSCRIBING"):
            content_alpha = _ease_out_cubic(frame.content_blend) * eased_vis
            spin_cx = cx - pw * 0.5 + 22.0 * scale
            spin_cy = cy
            self._draw_orbit_loader_np(
                out_r,
                out_g,
                out_b,
                out_a,
                spin_cx,
                spin_cy,
                radius=8.4 * scale,
                thickness=2.2 * scale,
                elapsed=frame.elapsed,
                accent=frame.accent_rgb,
                alpha_mult=content_alpha,
                fast=(frame.visual_state == "TRANSCRIBING"),
            )

        # Convertir buffer premultiplicado a RGBA estándar para PIL
        safe_a = np.where(out_a > 1e-4, out_a, 1.0)
        rgba = np.empty((self.height, self.width, 4), dtype=np.uint8)
        rgba[:, :, 0] = np.clip(out_r / safe_a, 0.0, 255.0).astype(np.uint8)
        rgba[:, :, 1] = np.clip(out_g / safe_a, 0.0, 255.0).astype(np.uint8)
        rgba[:, :, 2] = np.clip(out_b / safe_a, 0.0, 255.0).astype(np.uint8)
        rgba[:, :, 3] = np.clip(out_a * 255.0, 0.0, 255.0).astype(np.uint8)

        base_img = Image.fromarray(rgba, mode="RGBA")

        # ------------------------------------------------------------------
        # 3. Capa de iconos vectoriales y tipografía en 2x supersampling
        # ------------------------------------------------------------------
        fg_layer = self._render_foreground_2x(frame, cx, cy, pw, ph, scale, eased_vis)
        base_img.alpha_composite(fg_layer)
        return base_img

    def _draw_orbit_loader_np(
        self,
        out_r: np.ndarray,
        out_g: np.ndarray,
        out_b: np.ndarray,
        out_a: np.ndarray,
        cx: float,
        cy: float,
        radius: float,
        thickness: float,
        elapsed: float,
        accent: tuple[float, float, float],
        alpha_mult: float,
        fast: bool = False,
    ) -> None:
        """Dibuja un loader orbital tipo cometa con cola difuminada y núcleo pulsante."""
        if alpha_mult <= 0.01:
            return

        # Recorte local para no recorrer toda la imagen
        pad = radius + thickness + 8.0
        x0 = max(0, int((cx - pad) * self.dpi_scale))
        x1 = min(self.width, int(math.ceil((cx + pad) * self.dpi_scale)))
        y0 = max(0, int((cy - pad) * self.dpi_scale))
        y1 = min(self.height, int(math.ceil((cy + pad) * self.dpi_scale)))
        if x1 <= x0 or y1 <= y0:
            return

        lx = self._xx[y0:y1, x0:x1] - cx
        ly = self._yy[y0:y1, x0:x1] - cy
        r = np.hypot(lx, ly)

        # Pista circular sutil de fondo
        px_aa = 1.0 / self.dpi_scale
        ring_dist = np.abs(r - radius) - (thickness * 0.45)
        track_a = np.clip(0.5 - ring_dist / px_aa, 0.0, 1.0) * 0.22 * alpha_mult

        # Arco orbital principal con cola difuminada (255° de arco rotando suavemente)
        speed = 5.4 if fast else 4.2
        head_angle = (elapsed * speed) % (2.0 * math.pi)
        ang = np.arctan2(ly, lx)
        # Distancia angular detrás de la cabeza en [0, 2pi)
        trail = (head_angle - ang) % (2.0 * math.pi)
        arc_span = 4.35  # ~250 grados
        tail_fade = np.maximum(0.0, 1.0 - trail / arc_span) ** 1.45
        arc_cov = np.clip(0.5 - (np.abs(r - radius) - thickness * 0.52) / px_aa, 0.0, 1.0)
        arc_a = arc_cov * tail_fade * 0.96 * alpha_mult

        # Punto brillante en la cabeza del cometa
        hx = math.cos(head_angle) * radius
        hy = math.sin(head_angle) * radius
        h_dist = np.hypot(lx - hx, ly - hy)
        head_glow = np.exp(-((h_dist / (thickness * 1.45)) ** 2)) * 0.85 * alpha_mult

        # Núcleo central que respira suavemente ("pensando")
        core_pulse = 0.55 + 0.45 * math.sin(elapsed * 4.8)
        core_r = (2.1 + 0.8 * core_pulse)
        core_a = np.clip(0.5 - (r - core_r) / px_aa, 0.0, 1.0) * (0.50 + 0.40 * core_pulse) * alpha_mult

        def _blend_local(cr: float, cg: float, cb: float, ca: np.ndarray) -> None:
            inv = 1.0 - ca
            out_r[y0:y1, x0:x1] = cr * ca + out_r[y0:y1, x0:x1] * inv
            out_g[y0:y1, x0:x1] = cg * ca + out_g[y0:y1, x0:x1] * inv
            out_b[y0:y1, x0:x1] = cb * ca + out_b[y0:y1, x0:x1] * inv
            out_a[y0:y1, x0:x1] = ca + out_a[y0:y1, x0:x1] * inv

        _blend_local(accent[0], accent[1], accent[2], track_a)
        _blend_local(accent[0], accent[1], accent[2], arc_a)
        _blend_local(COLOR_STEAM_BRIGHT[0], COLOR_STEAM_BRIGHT[1], COLOR_STEAM_BRIGHT[2], head_glow)
        _blend_local(COLOR_STEAM_BRIGHT[0], COLOR_STEAM_BRIGHT[1], COLOR_STEAM_BRIGHT[2], core_a)

    def _render_foreground_2x(
        self,
        frame: HUDFrameState,
        cx: float,
        cy: float,
        pw: float,
        ph: float,
        scale: float,
        eased_vis: float,
    ) -> Image.Image:
        """Renderiza iconos, barras de voz y texto en 2x para downscale LANCZOS nítido."""
        ss = 2.0 * self.dpi_scale
        img2 = Image.new("RGBA", (self.width * 2, self.height * 2), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img2)

        content_alpha = _ease_out_cubic(frame.content_blend) * eased_vis
        if content_alpha <= 0.02:
            return Image.new("RGBA", (self.width, self.height), (0, 0, 0, 0))

        def s(val: float) -> float:
            return val * ss

        def rgba(rgb: tuple[float, float, float], a: float) -> tuple[int, int, int, int]:
            return (
                int(max(0, min(255, rgb[0]))),
                int(max(0, min(255, rgb[1]))),
                int(max(0, min(255, rgb[2]))),
                int(max(0, min(255, round(a * 255.0)))),
            )

        left_x = cx - pw * 0.5
        right_x = cx + pw * 0.5
        state = frame.visual_state

        if state == "IDLE":
            # Punto de estado cálido + sutil aura interna + emblema compacto + micro-tecla [F9]
            dot_x = left_x + 17.5 * scale
            dot_y = cy
            # Pequeño halo suave detrás del LED
            draw.ellipse(
                (s(dot_x - 6.8 * scale), s(dot_y - 6.8 * scale), s(dot_x + 6.8 * scale), s(dot_y + 6.8 * scale)),
                fill=rgba(COLOR_AMBER, 0.20 * content_alpha),
            )
            draw.ellipse(
                (s(dot_x - 3.8 * scale), s(dot_y - 3.8 * scale), s(dot_x + 3.8 * scale), s(dot_y + 3.8 * scale)),
                fill=rgba(COLOR_AMBER, 0.95 * content_alpha),
            )
            # Brillo interior mínimo del LED
            draw.ellipse(
                (s(dot_x - 1.4 * scale), s(dot_y - 2.0 * scale), s(dot_x + 0.6 * scale), s(dot_y)),
                fill=rgba(COLOR_AMBER_BRIGHT, 0.85 * content_alpha),
            )

            # Separador sutil vertical centrado entre el LED y el keycap
            hk_text = _format_hotkey_label(frame.hotkey)
            bbox = draw.textbbox((0, 0), hk_text, font=self._font_keycap)
            tw = (bbox[2] - bbox[0]) / ss
            th = (bbox[3] - bbox[1]) / ss
            cap_w = max(28.0 * scale, tw + 13.0 * scale)
            cap_h = 20.0 * scale
            cap_x0 = right_x - 9.0 * scale - cap_w
            cap_y0 = cy - cap_h * 0.5
            cap_x1 = cap_x0 + cap_w
            cap_y1 = cap_y0 + cap_h

            sep_x = ((dot_x + 6.8 * scale) + cap_x0) * 0.5
            draw.line(
                (s(sep_x), s(cy - 6.0 * scale), s(sep_x), s(cy + 6.0 * scale)),
                fill=rgba(COLOR_BORDER_IDLE, 0.55 * content_alpha),
                width=max(1, int(round(s(1.0)))),
            )

            draw.rounded_rectangle(
                (s(cap_x0), s(cap_y0), s(cap_x1), s(cap_y1)),
                radius=s(5.0 * scale),
                fill=rgba((14, 18, 24), 0.90 * content_alpha),
                outline=rgba(COLOR_AMBER, 0.42 * content_alpha),
                width=max(1, int(round(s(1.0)))),
            )
            # Borde inferior más grueso estilo keycap físico
            draw.line(
                (s(cap_x0 + 3.0 * scale), s(cap_y1 - 0.8 * scale), s(cap_x1 - 3.0 * scale), s(cap_y1 - 0.8 * scale)),
                fill=rgba(COLOR_AMBER, 0.30 * content_alpha),
                width=max(1, int(round(s(1.4)))),
            )
            tx = cap_x0 + (cap_w - tw) * 0.5 - (bbox[0] / ss)
            ty = cap_y0 + (cap_h - th) * 0.5 - (bbox[1] / ss) - 0.4 * scale
            draw.text((s(tx), s(ty)), hk_text, font=self._font_keycap, fill=rgba(COLOR_AMBER_BRIGHT, 0.96 * content_alpha))

        elif state == "RECORDING":
            # Icono de micrófono con halo cálido pulsante
            mic_cx = left_x + 22.0 * scale
            mic_cy = cy
            pulse = 0.5 + 0.5 * math.sin(frame.elapsed * 6.5)
            halo_r = (11.0 + 2.2 * pulse + 3.0 * frame.audio_level) * scale
            draw.ellipse(
                (s(mic_cx - halo_r), s(mic_cy - halo_r), s(mic_cx + halo_r), s(mic_cy + halo_r)),
                fill=rgba(COLOR_AMBER_GLOW, (0.20 + 0.16 * frame.audio_level) * content_alpha),
            )
            self._draw_mic_icon(draw, mic_cx, mic_cy, scale, ss, rgba(COLOR_AMBER_BRIGHT, 0.98 * content_alpha))

            # Etiqueta "Escuchando"
            self._draw_centered_label(
                draw,
                "Escuchando",
                x_left=left_x + 39.5 * scale,
                cy=cy,
                ss=ss,
                fill=rgba(COLOR_TEXT_PRIMARY, 0.98 * content_alpha),
            )

            # Ecualizador reactivo de 5 barras a la derecha
            bars_right = right_x - 16.0 * scale
            bar_w = 3.0 * scale
            bar_gap = 3.2 * scale
            bar_weights = (0.48, 0.82, 1.0, 0.78, 0.52)
            bar_phases = (0.0, 1.25, 2.4, 3.65, 4.9)
            n_bars = len(bar_weights)
            total_w = n_bars * bar_w + (n_bars - 1) * bar_gap
            bx0 = bars_right - total_w

            for idx, (weight, phase) in enumerate(zip(bar_weights, bar_phases, strict=True)):
                organic = 0.5 + 0.5 * math.sin(frame.elapsed * 9.5 + phase)
                # Incluso en silencio se nota vivo suavemente; al hablar sube con la voz real
                energy = (0.20 + 0.22 * organic) + frame.audio_level * (0.65 + 0.35 * organic)
                bh = max(4.5, min(19.0, 4.5 + 15.0 * weight * energy)) * scale
                x0 = bx0 + idx * (bar_w + bar_gap)
                y0 = cy - bh * 0.5
                bar_col = COLOR_AMBER_BRIGHT if idx == 2 and frame.audio_level > 0.25 else COLOR_AMBER
                draw.rounded_rectangle(
                    (s(x0), s(y0), s(x0 + bar_w), s(y0 + bh)),
                    radius=s(bar_w * 0.5),
                    fill=rgba(bar_col, 0.96 * content_alpha),
                )

        elif state in ("TRANSCRIBING", "THINKING"):
            # El loader orbital ya fue renderizado analíticamente en numpy a la izquierda
            label = "Procesando" if state == "TRANSCRIBING" else "Pensando"
            dots_count = int(frame.elapsed * 2.6) % 4
            dots = "." * dots_count
            self._draw_centered_label(
                draw,
                f"{label}{dots}",
                x_left=left_x + 41.0 * scale,
                cy=cy,
                ss=ss,
                fill=rgba(COLOR_TEXT_PRIMARY, 0.97 * content_alpha),
            )

        elif state == "SPEAKING":
            # Icono de ondas acústicas suaves en esmeralda
            icx = left_x + 22.0 * scale
            icy = cy
            self._draw_speaking_waves(
                draw,
                icx,
                icy,
                scale,
                ss,
                frame.elapsed,
                rgba(COLOR_EMERALD, 0.96 * content_alpha),
                rgba((165, 240, 198), 0.92 * content_alpha),
            )
            self._draw_centered_label(
                draw,
                "Hablando",
                x_left=left_x + 41.0 * scale,
                cy=cy,
                ss=ss,
                fill=rgba(COLOR_TEXT_PRIMARY, 0.96 * content_alpha),
            )

        elif state == "ERROR":
            icx = left_x + 21.0 * scale
            icy = cy
            r = 7.5 * scale
            draw.ellipse(
                (s(icx - r), s(icy - r), s(icx + r), s(icy + r)),
                outline=rgba(COLOR_CORAL, 0.95 * content_alpha),
                width=max(2, int(round(s(1.8 * scale)))),
            )
            draw.line(
                (s(icx), s(icy - 3.4 * scale), s(icx), s(icy + 0.8 * scale)),
                fill=rgba(COLOR_CORAL, 0.98 * content_alpha),
                width=max(2, int(round(s(1.8 * scale)))),
            )
            draw.ellipse(
                (s(icx - 1.1 * scale), s(icy + 2.4 * scale), s(icx + 1.1 * scale), s(icy + 4.6 * scale)),
                fill=rgba(COLOR_CORAL, 0.98 * content_alpha),
            )
            self._draw_centered_label(
                draw,
                "Error de voz",
                x_left=left_x + 37.0 * scale,
                cy=cy,
                ss=ss,
                fill=rgba(COLOR_TEXT_PRIMARY, 0.96 * content_alpha),
            )

        return img2.resize((self.width, self.height), Image.Resampling.LANCZOS)

    def _draw_centered_label(
        self,
        draw: ImageDraw.ImageDraw,
        text: str,
        x_left: float,
        cy: float,
        ss: float,
        fill: tuple[int, int, int, int],
    ) -> None:
        bbox = draw.textbbox((0, 0), text, font=self._font_label)
        th = (bbox[3] - bbox[1]) / ss
        tx = x_left - (bbox[0] / ss)
        ty = cy - th * 0.5 - (bbox[1] / ss) - 0.6
        draw.text((tx * ss, ty * ss), text, font=self._font_label, fill=fill)

    @staticmethod
    def _draw_mic_icon(
        draw: ImageDraw.ImageDraw,
        cx: float,
        cy: float,
        scale: float,
        ss: float,
        color: tuple[int, int, int, int],
    ) -> None:
        def s(v: float) -> float:
            return v * ss

        # Cápsula del micrófono
        draw.rounded_rectangle(
            (s(cx - 2.7 * scale), s(cy - 7.0 * scale), s(cx + 2.7 * scale), s(cy + 1.2 * scale)),
            radius=s(2.7 * scale),
            fill=color,
        )
        # Arco soporte inferior
        lw = max(2, int(round(s(1.65 * scale))))
        draw.arc(
            (s(cx - 5.4 * scale), s(cy - 4.4 * scale), s(cx + 5.4 * scale), s(cy + 4.2 * scale)),
            start=15,
            end=165,
            fill=color,
            width=lw,
        )
        # Pie y base
        draw.line((s(cx), s(cy + 4.2 * scale), s(cx), s(cy + 7.0 * scale)), fill=color, width=lw)
        draw.line(
            (s(cx - 3.0 * scale), s(cy + 7.0 * scale), s(cx + 3.0 * scale), s(cy + 7.0 * scale)),
            fill=color,
            width=lw,
        )

    @staticmethod
    def _draw_speaking_waves(
        draw: ImageDraw.ImageDraw,
        cx: float,
        cy: float,
        scale: float,
        ss: float,
        elapsed: float,
        primary: tuple[int, int, int, int],
        bright: tuple[int, int, int, int],
    ) -> None:
        def s(v: float) -> float:
            return v * ss

        # 4 barras acústicas calmadas y rítmicas
        bar_w = 2.6 * scale
        gap = 2.6 * scale
        total_w = 4 * bar_w + 3 * gap
        x0 = cx - total_w * 0.5
        for i in range(4):
            wave = 0.5 + 0.5 * math.sin(elapsed * 6.2 + i * 1.15)
            h = (5.0 + 10.5 * wave) * scale
            bx = x0 + i * (bar_w + gap)
            col = bright if i in (1, 2) else primary
            draw.rounded_rectangle(
                (s(bx), s(cy - h * 0.5), s(bx + bar_w), s(cy + h * 0.5)),
                radius=s(bar_w * 0.5),
                fill=col,
            )


def rgba_image_to_premultiplied_bgra(img: Image.Image) -> bytes:
    """Convierte una imagen PIL RGBA en buffer BGRA premultiplicado para Win32."""
    arr = np.asarray(img.convert("RGBA"), dtype=np.uint16)
    alpha = arr[:, :, 3:4]
    premul_rgb = (arr[:, :, :3] * alpha + 127) // 255
    bgra = np.empty((arr.shape[0], arr.shape[1], 4), dtype=np.uint8)
    bgra[:, :, 0] = premul_rgb[:, :, 2]  # B
    bgra[:, :, 1] = premul_rgb[:, :, 1]  # G
    bgra[:, :, 2] = premul_rgb[:, :, 0]  # R
    bgra[:, :, 3] = alpha[:, :, 0]  # A
    return bgra.tobytes()


# ==============================================================================
# Backend nativo Windows (UpdateLayeredWindow — 0 dependencias externas)
# ==============================================================================

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    WS_POPUP = 0x80000000
    WS_EX_TOPMOST = 0x00000008
    WS_EX_TRANSPARENT = 0x00000020
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_LAYERED = 0x00080000
    WS_EX_NOACTIVATE = 0x08000000

    SW_HIDE = 0
    SW_SHOWNOACTIVATE = 4

    HWND_TOPMOST = wintypes.HWND(-1)
    SWP_NOSIZE = 0x0001
    SWP_NOMOVE = 0x0002
    SWP_NOACTIVATE = 0x0010
    SWP_NOOWNERZORDER = 0x0200

    PM_REMOVE = 0x0001
    SPI_GETWORKAREA = 0x0030
    DIB_RGB_COLORS = 0
    BI_RGB = 0
    AC_SRC_OVER = 0x00
    AC_SRC_ALPHA = 0x01
    ULW_ALPHA = 0x00000002

    class _WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", wintypes.HICON),
        ]

    class _POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    class _SIZE(ctypes.Structure):
        _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]

    class _BLENDFUNCTION(ctypes.Structure):
        _fields_ = [
            ("BlendOp", ctypes.c_ubyte),
            ("BlendFlags", ctypes.c_ubyte),
            ("SourceConstantAlpha", ctypes.c_ubyte),
            ("AlphaFormat", ctypes.c_ubyte),
        ]

    class _BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class _BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]

    _user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.DefWindowProcW.restype = LRESULT
    _user32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
    _user32.RegisterClassExW.restype = wintypes.ATOM
    _user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    _user32.UnregisterClassW.restype = wintypes.BOOL
    _user32.CreateWindowExW.argtypes = [
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.HMENU,
        wintypes.HINSTANCE,
        wintypes.LPVOID,
    ]
    _user32.CreateWindowExW.restype = wintypes.HWND
    _user32.DestroyWindow.argtypes = [wintypes.HWND]
    _user32.DestroyWindow.restype = wintypes.BOOL
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wintypes.BOOL
    _user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    _user32.SetWindowPos.restype = wintypes.BOOL
    _user32.PeekMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
        wintypes.UINT,
    ]
    _user32.PeekMessageW.restype = wintypes.BOOL
    _user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.GetDC.argtypes = [wintypes.HWND]
    _user32.GetDC.restype = wintypes.HDC
    _user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    _user32.ReleaseDC.restype = ctypes.c_int
    _user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, wintypes.LPVOID, wintypes.UINT]
    _user32.SystemParametersInfoW.restype = wintypes.BOOL
    _user32.UpdateLayeredWindow.argtypes = [
        wintypes.HWND,
        wintypes.HDC,
        ctypes.POINTER(_POINT),
        ctypes.POINTER(_SIZE),
        wintypes.HDC,
        ctypes.POINTER(_POINT),
        wintypes.COLORREF,
        ctypes.POINTER(_BLENDFUNCTION),
        wintypes.DWORD,
    ]
    _user32.UpdateLayeredWindow.restype = wintypes.BOOL

    _gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    _gdi32.CreateCompatibleDC.restype = wintypes.HDC
    _gdi32.DeleteDC.argtypes = [wintypes.HDC]
    _gdi32.DeleteDC.restype = wintypes.BOOL
    _gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC,
        ctypes.POINTER(_BITMAPINFO),
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p),
        wintypes.HANDLE,
        wintypes.DWORD,
    ]
    _gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    _gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    _gdi32.SelectObject.restype = wintypes.HGDIOBJ
    _gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _gdi32.DeleteObject.restype = wintypes.BOOL

    _kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _kernel32.GetModuleHandleW.restype = wintypes.HMODULE


def _get_win32_dpi_scale() -> float:
    if sys.platform != "win32":
        return 1.0
    try:
        dpi = int(ctypes.windll.user32.GetDpiForSystem())
        if dpi >= 96:
            return dpi / 96.0
    except Exception:
        pass
    return 1.0


def _get_win32_work_area() -> tuple[int, int, int, int]:
    """Devuelve ``(left, top, right, bottom)`` del área útil del monitor principal."""
    rect = wintypes.RECT()
    if _user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
        return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
    w = int(_user32.GetSystemMetrics(0)) or 1920
    h = int(_user32.GetSystemMetrics(1)) or 1080
    return 0, 0, w, h


def compute_window_origin(
    work_area: tuple[int, int, int, int],
    win_w: int,
    win_h: int,
    position: str,
    dpi_scale: float = 1.0,
    edge_margin_logical: float = 18.0,
) -> tuple[int, int]:
    """Calcula la coordenada ``(x, y)`` física del overlay compensando el margen de glow."""
    left, top, right, bottom = work_area
    pos = normalize_overlay_position(position)
    # Compensar el margen transparente del glow para que la cápsula quede a ~18px del borde real
    offset = int(round((HUDRenderer.GLOW_MARGIN - edge_margin_logical) * dpi_scale))

    if pos.endswith("right"):
        x = right - win_w + offset
    else:
        x = left - offset

    if pos.startswith("top"):
        y = top - offset
    else:
        y = bottom - win_h + offset

    return x, y


class Win32LayeredOverlay:
    """Ventana flotante Win32 en hilo dedicado con ``UpdateLayeredWindow`` a 60 FPS."""

    _class_counter = 0

    def __init__(
        self,
        *,
        enabled: bool = True,
        position: str = "top-right",
        hotkey: str = "F9",
    ) -> None:
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop_event = threading.Event()
        self._animator = HUDAnimator(hotkey=hotkey, position=position)
        self._animator.set_enabled(enabled)

        self._position = normalize_overlay_position(position)
        self._position_dirty = True
        self._window_shown = False

        self._thread: threading.Thread | None = None
        self._demo_cancel = threading.Event()
        self._demo_thread: threading.Thread | None = None
        self._real_state = "STOPPED"

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="steam-hud-overlay",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._demo_cancel.set()
        self._stop_event.set()
        self._wake.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.5)
        self._thread = None

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            self._animator.set_enabled(enabled)
        self._wake.set()

    def set_hotkey(self, hotkey: str) -> None:
        with self._lock:
            self._animator.set_hotkey(hotkey)
        self._wake.set()

    def set_position(self, position: str) -> None:
        norm = normalize_overlay_position(position)
        with self._lock:
            self._position = norm
            self._animator.set_position(norm)
            self._position_dirty = True
        self._wake.set()

    def update_state(self, state: str, *, _from_demo: bool = False) -> None:
        norm = (state or "STOPPED").strip().upper()
        if not _from_demo:
            self._real_state = norm
            self._demo_cancel.set()
        with self._lock:
            self._animator.set_state(norm)
        self._wake.set()

    def update_audio_level(self, level: float) -> None:
        with self._lock:
            self._animator.set_audio_level(level)
        self._wake.set()

    def preview_demo(self) -> None:
        """Reproduce una secuencia corta mostrando todos los estados y transiciones del HUD."""
        self.start()
        self._demo_cancel.set()
        if self._demo_thread and self._demo_thread.is_alive():
            self._demo_thread.join(timeout=0.5)

        cancel = threading.Event()
        self._demo_cancel = cancel

        def _run_demo() -> None:
            # Temporalmente aseguramos visibilidad durante la vista previa
            with self._lock:
                prev_enabled = self._animator._enabled
                self._animator.set_enabled(True)
            try:
                self.update_state("IDLE", _from_demo=True)
                if cancel.wait(1.05):
                    return

                # Simular voz activa con modulación realista
                self.update_state("RECORDING", _from_demo=True)
                t0 = time.monotonic()
                while time.monotonic() - t0 < 1.85:
                    if cancel.is_set():
                        return
                    dt_demo = time.monotonic() - t0
                    lvl = 0.25 + 0.55 * abs(math.sin(dt_demo * 5.2)) * (0.6 + 0.4 * math.sin(dt_demo * 13.0))
                    self.update_audio_level(lvl)
                    time.sleep(0.04)
                self.update_audio_level(0.0)

                self.update_state("TRANSCRIBING", _from_demo=True)
                if cancel.wait(0.85):
                    return

                self.update_state("THINKING", _from_demo=True)
                if cancel.wait(1.65):
                    return

                self.update_state("SPEAKING", _from_demo=True)
                if cancel.wait(1.2):
                    return
            finally:
                with self._lock:
                    self._animator.set_enabled(prev_enabled)
                if not cancel.is_set():
                    self.update_state(self._real_state, _from_demo=True)

        self._demo_thread = threading.Thread(target=_run_demo, name="steam-hud-demo", daemon=True)
        self._demo_thread.start()

    # ------------------------------------------------------------------
    # Bucle nativo Win32 (crea ventana, bombea mensajes y renderiza)
    # ------------------------------------------------------------------
    def _run_loop(self) -> None:
        if sys.platform != "win32":
            return

        dpi_scale = _get_win32_dpi_scale()
        renderer = HUDRenderer(dpi_scale=dpi_scale)
        win_w, win_h = renderer.width, renderer.height

        Win32LayeredOverlay._class_counter += 1
        class_name = f"SteamAgentHudOverlay_{os.getpid()}_{Win32LayeredOverlay._class_counter}"
        hinstance = _kernel32.GetModuleHandleW(None)

        @WNDPROC
        def _wnd_proc(hwnd: Any, msg: int, wparam: int, lparam: int) -> int:
            return int(_user32.DefWindowProcW(hwnd, msg, wparam, lparam))

        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.lpfnWndProc = _wnd_proc
        wc.hInstance = hinstance
        wc.lpszClassName = class_name

        if not _user32.RegisterClassExW(ctypes.byref(wc)):
            err = ctypes.get_last_error()
            logger.warning("No se pudo registrar clase Win32 del HUD (err=%s).", err)
            return

        ex_style = (
            WS_EX_LAYERED
            | WS_EX_TRANSPARENT
            | WS_EX_TOPMOST
            | WS_EX_TOOLWINDOW
            | WS_EX_NOACTIVATE
        )
        origin_x, origin_y = compute_window_origin(
            _get_win32_work_area(), win_w, win_h, self._position, dpi_scale
        )
        hwnd = _user32.CreateWindowExW(
            ex_style,
            class_name,
            "SteamAgent HUD",
            WS_POPUP,
            origin_x,
            origin_y,
            win_w,
            win_h,
            None,
            None,
            hinstance,
            None,
        )
        if not hwnd:
            logger.warning("No se pudo crear ventana Win32 del HUD.")
            _user32.UnregisterClassW(class_name, hinstance)
            return

        # Recursos GDI reutilizables (un único DIBSection para 0 allocs por frame)
        screen_dc = _user32.GetDC(None)
        mem_dc = _gdi32.CreateCompatibleDC(screen_dc)

        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = win_w
        bmi.bmiHeader.biHeight = -win_h  # Top-down DIB
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB

        dib_bits = ctypes.c_void_p()
        hbmp = _gdi32.CreateDIBSection(
            mem_dc,
            ctypes.byref(bmi),
            DIB_RGB_COLORS,
            ctypes.byref(dib_bits),
            None,
            0,
        )
        old_obj = _gdi32.SelectObject(mem_dc, hbmp)

        pt_src = _POINT(0, 0)
        size_win = _SIZE(win_w, win_h)
        blend = _BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        msg = wintypes.MSG()

        last_time = time.perf_counter()
        self._window_shown = False

        try:
            while not self._stop_event.is_set():
                # Bombear mensajes pendientes para mantener la ventana viva en Windows
                while _user32.PeekMessageW(ctypes.byref(msg), hwnd, 0, 0, PM_REMOVE):
                    _user32.TranslateMessage(ctypes.byref(msg))
                    _user32.DispatchMessageW(ctypes.byref(msg))

                now = time.perf_counter()
                dt = now - last_time
                last_time = now

                with self._lock:
                    if self._position_dirty:
                        origin_x, origin_y = compute_window_origin(
                            _get_win32_work_area(), win_w, win_h, self._position, dpi_scale
                        )
                        self._position_dirty = False
                    frame, needs_more = self._animator.step(dt)

                if frame.visibility <= 0.002:
                    if self._window_shown:
                        _user32.ShowWindow(hwnd, SW_HIDE)
                        self._window_shown = False
                else:
                    img = renderer.render(frame)
                    raw_bgra = rgba_image_to_premultiplied_bgra(img)
                    ctypes.memmove(dib_bits, raw_bgra, len(raw_bgra))

                    pt_dst = _POINT(origin_x, origin_y)
                    if not self._window_shown:
                        _user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
                        _user32.SetWindowPos(
                            hwnd,
                            HWND_TOPMOST,
                            origin_x,
                            origin_y,
                            win_w,
                            win_h,
                            SWP_NOACTIVATE | SWP_NOOWNERZORDER,
                        )
                        self._window_shown = True

                    _user32.UpdateLayeredWindow(
                        hwnd,
                        screen_dc,
                        ctypes.byref(pt_dst),
                        ctypes.byref(size_win),
                        mem_dc,
                        ctypes.byref(pt_src),
                        0,
                        ctypes.byref(blend),
                        ULW_ALPHA,
                    )

                if needs_more:
                    # ~60 FPS mientras haya transición o animación activa
                    self._wake.wait(timeout=0.016)
                    self._wake.clear()
                else:
                    # Quieto en IDLE o totalmente oculto → 0% CPU hasta nuevo evento
                    self._wake.wait(timeout=0.25)
                    self._wake.clear()
                    last_time = time.perf_counter()
        except Exception as exc:
            logger.debug("Error en bucle del HUD overlay: %s", exc, exc_info=True)
        finally:
            try:
                _gdi32.SelectObject(mem_dc, old_obj)
                _gdi32.DeleteObject(hbmp)
                _gdi32.DeleteDC(mem_dc)
                _user32.ReleaseDC(None, screen_dc)
                _user32.DestroyWindow(hwnd)
                _user32.UnregisterClassW(class_name, hinstance)
            except Exception:
                pass


class OverlayManager:
    """Fachada multiplataforma del HUD flotante (activo en Windows, seguro en otros SO)."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        position: str = "top-right",
        hotkey: str = "F9",
    ) -> None:
        self._enabled = bool(enabled)
        self._position = normalize_overlay_position(position)
        self._hotkey = (hotkey or "F9").strip().upper() or "F9"
        self._backend: Win32LayeredOverlay | None = None

        if sys.platform == "win32" and not os.environ.get("STEAMAGENT_DISABLE_OVERLAY"):
            self._backend = Win32LayeredOverlay(
                enabled=self._enabled,
                position=self._position,
                hotkey=self._hotkey,
            )

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def position(self) -> str:
        return self._position

    @property
    def is_supported(self) -> bool:
        return self._backend is not None

    def start(self) -> None:
        if self._backend is not None:
            self._backend.start()

    def stop(self) -> None:
        if self._backend is not None:
            self._backend.stop()

    def configure(
        self,
        *,
        enabled: bool | None = None,
        position: str | None = None,
        hotkey: str | None = None,
    ) -> None:
        if enabled is not None:
            self._enabled = bool(enabled)
            if self._backend is not None:
                self._backend.set_enabled(self._enabled)
        if position is not None:
            self._position = normalize_overlay_position(position)
            if self._backend is not None:
                self._backend.set_position(self._position)
        if hotkey is not None:
            self._hotkey = (hotkey or "F9").strip().upper() or "F9"
            if self._backend is not None:
                self._backend.set_hotkey(self._hotkey)

    def set_state(self, state: str) -> None:
        if self._backend is not None:
            if (state or "").strip().upper() != "STOPPED":
                self._backend.start()
            self._backend.update_state(state)

    def set_audio_level(self, level: float) -> None:
        if self._backend is not None:
            self._backend.update_audio_level(level)

    def preview_demo(self) -> bool:
        if self._backend is None:
            return False
        self._backend.preview_demo()
        return True
