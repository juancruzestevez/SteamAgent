"""Tests para la resolución de rutas en modo fuente y modo ejecutable (PyInstaller)."""

from __future__ import annotations

import sys

from src.config import paths


def test_source_mode_resolves_project_root(monkeypatch):
    monkeypatch.delenv("STEAMAGENT_DATA_DIR", raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)

    assert paths.is_frozen() is False
    assert paths.get_template_path("index.html").is_file()
    assert paths.get_env_file().name == ".env"
    assert paths.get_data_dir().name == "data"


def test_env_override_controls_user_data_root(monkeypatch, tmp_path):
    custom_dir = tmp_path / "portable_data"
    monkeypatch.setenv("STEAMAGENT_DATA_DIR", str(custom_dir))

    assert paths.get_user_data_root() == custom_dir.resolve()
    assert paths.get_env_file() == custom_dir.resolve() / ".env"
    assert paths.get_data_dir() == custom_dir.resolve() / "data"


def test_frozen_mode_uses_meipass_for_bundle_and_exe_dir_for_data(monkeypatch, tmp_path):
    monkeypatch.delenv("STEAMAGENT_DATA_DIR", raising=False)
    bundle_dir = tmp_path / "_meipass"
    exe_dir = tmp_path / "SteamAgentPortable"
    exe_dir.mkdir()
    fake_exe = exe_dir / "SteamAgent.exe"
    fake_exe.write_bytes(b"")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle_dir), raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))

    assert paths.is_frozen() is True
    assert paths.get_bundle_root() == bundle_dir
    assert paths.get_template_path("index.html") == bundle_dir / "src" / "ui" / "templates" / "index.html"
    assert paths.get_user_data_root() == exe_dir.resolve()
