# -*- mode: python ; coding: utf-8 -*-
"""
Receta de PyInstaller para construir el ejecutable portátil de Windows (SteamAgent.exe).

Usa modo --onedir (comprimido luego en .zip por GitHub Actions) para:
- Arranque instantáneo (sin descomprimir archivos temporales en cada inicio).
- Menor tasa de falsos positivos en Windows Defender.
- Tamaño liviano (~60–90 MB) al omitir modelos offline pesados (torch / faster-whisper);
  el ejecutable usa Groq Whisper API (gratis y 0% GPU local) + Edge-TTS.
"""

from pathlib import Path

SPEC_DIR = Path(SPECPATH).resolve()
ROOT_DIR = SPEC_DIR.parent
ICON_FILE = SPEC_DIR / "steamagent.ico"

block_cipher = None

a = Analysis(
    [str(ROOT_DIR / "src" / "ui" / "app.py")],
    pathex=[str(ROOT_DIR)],
    binaries=[],
    datas=[
        (str(ROOT_DIR / "src" / "ui" / "templates" / "index.html"), "src/ui/templates"),
    ],
    hiddenimports=[
        "webview.platforms.edgechromium",
        "webview.platforms.winforms",
        "clr",
        "pythonnet",
        "edge_tts",
        "sounddevice",
        "pynput.keyboard._win32",
        "pynput.mouse._win32",
        "pygame",
        "langchain_openai",
        "langchain_groq",
        "langchain_google_genai",
        "langchain_anthropic",
        "ddgs",
        "youtube_transcript_api",
        "bs4",
        "rank_bm25",
        "mss",
        "PIL",
        "sqlite3",
        "pydantic_settings",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "torch",
        "torchaudio",
        "torchvision",
        "faster_whisper",
        "ctranslate2",
        "onnxruntime",
        "whisper",
        "tensorflow",
        "scipy",
        "matplotlib",
        "pytest",
        "ruff",
        "discord",
        "PyQt6",
        "tkinter",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="SteamAgent",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICON_FILE) if ICON_FILE.exists() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="SteamAgent",
)
