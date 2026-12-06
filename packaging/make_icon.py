"""Genera el icono multi-resolución ``packaging/steamagent.ico`` para el ejecutable Windows."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ui.tray import create_tray_icon_image  # noqa: E402


def main() -> None:
    out_path = Path(__file__).resolve().parent / "steamagent.ico"
    base_img = create_tray_icon_image(voice_active=True, size=256)
    base_img.save(
        out_path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print(f"Icono generado correctamente en: {out_path}")


if __name__ == "__main__":
    main()
