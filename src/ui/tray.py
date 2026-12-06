"""
Icono nativo en la bandeja del sistema (System Tray) para Windows.

Permite que SteamAgent siga funcionando en segundo plano al cerrar la ventana:
- Icono dinámico generado con Pillow (coherente con Valve Steel + Signal Amber):
  muestra un indicador ámbar cuando la voz Push-To-Talk está activa.
- Clic izquierdo / doble clic: vuelve a abrir y enfocar la ventana principal.
- Clic derecho: menú nativo con ``Abrir SteamAgent``, ``Activar/Detener voz`` y ``Salir``.
- Notificación discreta la primera vez que se oculta en segundo plano.
- Cero dependencias externas adicionales (Win32 nativo vía ``ctypes``).
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import tempfile
import threading
from collections.abc import Callable
from ctypes import wintypes
from typing import Any

from PIL import Image, ImageDraw

logger = logging.getLogger(__name__)

# Constantes Win32 para Shell_NotifyIconW y menú contextual
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002

NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010
NIIF_INFO = 0x00000001

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100
TPM_NONOTIFY = 0x0080

CMD_OPEN = 1001
CMD_TOGGLE_VOICE = 1002
CMD_QUIT = 1003


def create_tray_icon_image(voice_active: bool = False, size: int = 64) -> Image.Image:
    """Genera un icono RGBA nítido de SteamAgent para la bandeja del sistema."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Fondo redondeado Valve Steel
    pad = max(2, size // 16)
    radius = max(6, size // 4)
    border_col = (232, 163, 61, 255) if voice_active else (79, 163, 255, 220)
    draw.rounded_rectangle(
        (pad, pad, size - pad, size - pad),
        radius=radius,
        fill=(24, 30, 38, 255),
        outline=border_col,
        width=max(2, size // 22),
    )

    # Emblema de gamepad minimalista centrado
    cx = size * 0.5
    cy = size * 0.52
    gw = size * 0.56
    gh = size * 0.34
    gx0, gy0 = cx - gw * 0.5, cy - gh * 0.5
    gx1, gy1 = cx + gw * 0.5, cy + gh * 0.5
    body_col = (237, 241, 247, 255)
    draw.rounded_rectangle(
        (gx0, gy0, gx1, gy1),
        radius=max(4, int(gh * 0.45)),
        fill=body_col,
    )

    # Cruceta izquierda (oscura sobre el cuerpo)
    d_cx = gx0 + gw * 0.28
    d_cy = cy
    arm = max(2, int(size * 0.065))
    thick = max(2, int(size * 0.04))
    draw.line((d_cx - arm, d_cy, d_cx + arm, d_cy), fill=(24, 30, 38, 255), width=thick)
    draw.line((d_cx, d_cy - arm, d_cx, d_cy + arm), fill=(24, 30, 38, 255), width=thick)

    # Botones derechos (Azul Steam / Ámbar)
    btn_r = max(2, int(size * 0.042))
    bx1 = gx1 - gw * 0.30
    by1 = cy - gh * 0.14
    bx2 = gx1 - gw * 0.20
    by2 = cy + gh * 0.14
    dot_col = (232, 163, 61, 255) if voice_active else (79, 163, 255, 255)
    draw.ellipse((bx1 - btn_r, by1 - btn_r, bx1 + btn_r, by1 + btn_r), fill=dot_col)
    draw.ellipse((bx2 - btn_r, by2 - btn_r, bx2 + btn_r, by2 + btn_r), fill=(79, 163, 255, 255))

    # Punto de estado Signal Amber arriba a la derecha cuando la voz está activa
    if voice_active:
        r = max(4, int(size * 0.13))
        sx = size - pad - r + 1
        sy = pad + r - 1
        draw.ellipse(
            (sx - r - 2, sy - r - 2, sx + r + 2, sy + r + 2),
            fill=(18, 22, 28, 255),
        )
        draw.ellipse((sx - r, sy - r, sx + r, sy + r), fill=(232, 163, 61, 255))

    return img


def build_tray_tooltip(voice_active: bool, hotkey: str = "F9") -> str:
    """Genera el texto del tooltip del icono en la bandeja del sistema."""
    hk = (hotkey or "F9").strip().upper()
    if voice_active:
        return f"SteamAgent — Voz activa (Mantén {hk})"
    return "SteamAgent — En segundo plano"


if sys.platform == "win32":
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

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

    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class _NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256),
            ("uTimeoutOrVersion", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", _GUID),
            ("hBalloonIcon", wintypes.HICON),
        ]

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    _user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.DefWindowProcW.restype = LRESULT
    _user32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
    _user32.RegisterClassExW.restype = wintypes.ATOM
    _user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    _user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    _user32.CreateWindowExW.restype = wintypes.HWND
    _user32.DestroyWindow.argtypes = [wintypes.HWND]
    _user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    _user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.LoadImageW.argtypes = [
        wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT
    ]
    _user32.LoadImageW.restype = wintypes.HANDLE
    _user32.DestroyIcon.argtypes = [wintypes.HICON]
    _user32.CreatePopupMenu.restype = wintypes.HMENU
    _user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.WPARAM, wintypes.LPCWSTR]
    _user32.SetMenuDefaultItem.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT]
    _user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.TrackPopupMenu.argtypes = [
        wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.LPVOID,
    ]
    _user32.TrackPopupMenu.restype = wintypes.BOOL
    _user32.DestroyMenu.argtypes = [wintypes.HMENU]
    _kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
    _shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
    _shell32.Shell_NotifyIconW.restype = wintypes.BOOL


def _load_hicon_from_image(img: Image.Image) -> tuple[int, str]:
    """Guarda un ``.ico`` temporal y lo carga como ``HICON`` nativo de Windows."""
    with tempfile.NamedTemporaryFile(delete=False, suffix=".ico") as tmp:
        ico_path = tmp.name
    img.save(ico_path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48)])
    hicon = _user32.LoadImageW(None, ico_path, IMAGE_ICON, 32, 32, LR_LOADFROMFILE)
    return int(hicon or 0), ico_path


class Win32TrayBackend:
    """Hilo dedicado Win32 que administra el icono de la bandeja y su menú."""

    _class_counter = 0

    def __init__(
        self,
        *,
        on_open: Callable[[], None],
        on_toggle_voice: Callable[[], None],
        on_quit: Callable[[], None],
        is_voice_active: Callable[[], bool],
        hotkey: str = "F9",
    ) -> None:
        self._on_open = on_open
        self._on_toggle_voice = on_toggle_voice
        self._on_quit = on_quit
        self._is_voice_active = is_voice_active
        self._hotkey = (hotkey or "F9").upper()
        self._voice_active = False

        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._hwnd: int = 0
        self._started = threading.Event()
        self._stopped = threading.Event()
        self._hicon_idle: int = 0
        self._hicon_active: int = 0
        self._temp_ico_paths: list[str] = []

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stopped.clear()
        self._started.clear()
        self._thread = threading.Thread(
            target=self._run_loop, name="steam-tray-win32", daemon=True
        )
        self._thread.start()
        self._started.wait(timeout=2.0)

    def stop(self) -> None:
        self._stopped.set()
        hwnd = self._hwnd
        if hwnd:
            try:
                _user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self._thread and self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=2.0)
        self._thread = None

    def update_status(self, *, voice_active: bool, hotkey: str | None = None) -> None:
        with self._lock:
            self._voice_active = bool(voice_active)
            if hotkey is not None:
                self._hotkey = (hotkey or "F9").strip().upper() or "F9"
            hwnd = self._hwnd
            hicon = self._hicon_active if self._voice_active else self._hicon_idle
            tip = build_tray_tooltip(self._voice_active, self._hotkey)

        if hwnd and hicon:
            nid = self._make_nid(hwnd, hicon, tip)
            nid.uFlags = NIF_ICON | NIF_TIP
            try:
                _shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
            except Exception as exc:
                logger.debug("Error actualizando icono de bandeja: %s", exc)

    def show_notification(self, title: str, message: str) -> None:
        with self._lock:
            hwnd = self._hwnd
            hicon = self._hicon_active if self._voice_active else self._hicon_idle
            tip = build_tray_tooltip(self._voice_active, self._hotkey)

        if not hwnd:
            return
        nid = self._make_nid(hwnd, hicon, tip)
        nid.uFlags = NIF_INFO
        nid.szInfoTitle = title[:63]
        nid.szInfo = message[:255]
        nid.dwInfoFlags = NIIF_INFO
        try:
            _shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
        except Exception as exc:
            logger.debug("No se pudo mostrar notificación en bandeja: %s", exc)

    @staticmethod
    def _make_nid(hwnd: int, hicon: int, tip: str) -> _NOTIFYICONDATAW:
        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = hicon
        nid.szTip = tip[:127]
        return nid

    def _show_context_menu(self, hwnd: int) -> None:
        hmenu = _user32.CreatePopupMenu()
        if not hmenu:
            return
        try:
            voice_on = False
            try:
                voice_on = bool(self._is_voice_active())
            except Exception:
                voice_on = self._voice_active

            voice_label = "Detener voz" if voice_on else "Activar voz"
            _user32.AppendMenuW(hmenu, MF_STRING, CMD_OPEN, "Abrir SteamAgent")
            _user32.SetMenuDefaultItem(hmenu, CMD_OPEN, 0)
            _user32.AppendMenuW(hmenu, MF_STRING, CMD_TOGGLE_VOICE, voice_label)
            _user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            _user32.AppendMenuW(hmenu, MF_STRING, CMD_QUIT, "Salir")

            pt = wintypes.POINT()
            _user32.GetCursorPos(ctypes.byref(pt))
            _user32.SetForegroundWindow(hwnd)
            cmd = _user32.TrackPopupMenu(
                hmenu,
                TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY,
                pt.x,
                pt.y,
                0,
                hwnd,
                None,
            )
            # Requerido por Win32 para cerrar correctamente el menú al hacer clic fuera
            _user32.PostMessageW(hwnd, 0, 0, 0)

            if cmd == CMD_OPEN:
                self._dispatch_async(self._on_open)
            elif cmd == CMD_TOGGLE_VOICE:
                self._dispatch_async(self._on_toggle_voice)
            elif cmd == CMD_QUIT:
                self._dispatch_async(self._on_quit)
        finally:
            _user32.DestroyMenu(hmenu)

    @staticmethod
    def _dispatch_async(fn: Callable[[], None]) -> None:
        threading.Thread(target=fn, daemon=True).start()

    def _run_loop(self) -> None:
        if sys.platform != "win32":
            self._started.set()
            return

        Win32TrayBackend._class_counter += 1
        class_name = f"SteamAgentTray_{os.getpid()}_{Win32TrayBackend._class_counter}"
        hinstance = _kernel32.GetModuleHandleW(None)

        @WNDPROC
        def _wnd_proc(hwnd: Any, msg: int, wparam: int, lparam: int) -> int:
            if msg == WM_TRAYICON:
                event = lparam & 0xFFFF
                if event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    self._dispatch_async(self._on_open)
                elif event in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self._show_context_menu(hwnd)
                return 0
            if msg == WM_CLOSE:
                _user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                _user32.PostQuitMessage(0)
                return 0
            return int(_user32.DefWindowProcW(hwnd, msg, wparam, lparam))

        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.lpfnWndProc = _wnd_proc
        wc.hInstance = hinstance
        wc.lpszClassName = class_name

        if not _user32.RegisterClassExW(ctypes.byref(wc)):
            logger.warning("No se pudo registrar ventana Win32 para el icono de bandeja.")
            self._started.set()
            return

        hwnd = _user32.CreateWindowExW(
            0, class_name, "SteamAgent Tray", 0, 0, 0, 0, 0, None, None, hinstance, None
        )
        if not hwnd:
            _user32.UnregisterClassW(class_name, hinstance)
            self._started.set()
            return

        try:
            self._hicon_idle, p_idle = _load_hicon_from_image(create_tray_icon_image(False))
            self._hicon_active, p_active = _load_hicon_from_image(create_tray_icon_image(True))
            self._temp_ico_paths = [p_idle, p_active]

            with self._lock:
                self._hwnd = int(hwnd)
                hicon = self._hicon_active if self._voice_active else self._hicon_idle
                tip = build_tray_tooltip(self._voice_active, self._hotkey)

            nid = self._make_nid(int(hwnd), hicon, tip)
            _shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
            self._started.set()

            msg = wintypes.MSG()
            while not self._stopped.is_set() and _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                _user32.TranslateMessage(ctypes.byref(msg))
                _user32.DispatchMessageW(ctypes.byref(msg))
        except Exception as exc:
            logger.debug("Error en hilo de bandeja del sistema: %s", exc, exc_info=True)
            self._started.set()
        finally:
            try:
                nid_del = _NOTIFYICONDATAW()
                nid_del.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
                nid_del.hWnd = hwnd
                nid_del.uID = 1
                _shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid_del))
            except Exception:
                pass
            with self._lock:
                self._hwnd = 0
            for icon_handle in (self._hicon_idle, self._hicon_active):
                if icon_handle:
                    try:
                        _user32.DestroyIcon(icon_handle)
                    except Exception:
                        pass
            self._hicon_idle = 0
            self._hicon_active = 0
            for ico_path in self._temp_ico_paths:
                try:
                    if os.path.exists(ico_path):
                        os.remove(ico_path)
                except OSError:
                    pass
            self._temp_ico_paths = []
            try:
                _user32.UnregisterClassW(class_name, hinstance)
            except Exception:
                pass


class TrayManager:
    """Fachada multiplataforma para el icono en la bandeja del sistema."""

    def __init__(
        self,
        *,
        on_open: Callable[[], None],
        on_toggle_voice: Callable[[], None],
        on_quit: Callable[[], None],
        is_voice_active: Callable[[], bool],
        hotkey: str = "F9",
    ) -> None:
        self._backend: Win32TrayBackend | None = None
        if sys.platform == "win32" and not os.environ.get("STEAMAGENT_DISABLE_TRAY"):
            self._backend = Win32TrayBackend(
                on_open=on_open,
                on_toggle_voice=on_toggle_voice,
                on_quit=on_quit,
                is_voice_active=is_voice_active,
                hotkey=hotkey,
            )

    @property
    def is_supported(self) -> bool:
        return self._backend is not None

    def start(self) -> None:
        if self._backend is not None:
            self._backend.start()

    def stop(self) -> None:
        if self._backend is not None:
            self._backend.stop()

    def update_status(self, *, voice_active: bool, hotkey: str | None = None) -> None:
        if self._backend is not None:
            self._backend.update_status(voice_active=voice_active, hotkey=hotkey)

    def show_notification(self, title: str, message: str) -> None:
        if self._backend is not None:
            self._backend.show_notification(title, message)
