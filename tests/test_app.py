import os
from pathlib import Path

import localscribe.app as app_module


def test_source_checkout_uses_portable_data_directory(tmp_path, monkeypatch):
    monkeypatch.delenv("LOCALSCRIBE_DATA_DIR", raising=False)
    monkeypatch.setattr(app_module, "PROJECT_ROOT", tmp_path)
    (tmp_path / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    assert app_module.default_data_dir() == tmp_path / "data"


def test_installed_package_uses_per_user_data_directory(tmp_path, monkeypatch):
    monkeypatch.delenv("LOCALSCRIBE_DATA_DIR", raising=False)
    monkeypatch.setattr(app_module, "PROJECT_ROOT", tmp_path / "site-packages")
    if os.name == "nt":
        base = tmp_path / "LocalAppData"
        monkeypatch.setenv("LOCALAPPDATA", str(base))
    else:
        base = tmp_path / "XDGData"
        monkeypatch.setenv("XDG_DATA_HOME", str(base))
    assert app_module.default_data_dir() == base / "LocalScribe"


def test_explicit_data_directory_overrides_all_defaults(tmp_path, monkeypatch):
    selected = tmp_path / "custom-data"
    monkeypatch.setenv("LOCALSCRIBE_DATA_DIR", str(selected))
    assert app_module.default_data_dir() == selected
    assert app_module.build_parser().parse_args([]).data_dir == selected
