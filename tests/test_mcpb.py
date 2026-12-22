"""The one-click extension for Claude Desktop, ``packaging/mcpb`` (ife-bat/batbase#1486).

That it starts on Windows is checked by ``packaging/mcpb/check.py`` in CI.
"""

from __future__ import annotations

import importlib.util
import json
import zipfile
from pathlib import Path

import pytest

import cellpy_connectors
from cellpy_connectors.batbase.settings import BatBaseSettings

FOLDER = Path(__file__).resolve().parents[1] / "packaging" / "mcpb"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"mcpb_{name}", FOLDER / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build = _load("build")
check = _load("check")


@pytest.fixture
def bundle(tmp_path: Path) -> Path:
    """The extension with a stand-in for ``uv.exe``, unpacked."""
    output = tmp_path / "batbase.mcpb"
    build.build(output, version=build.package_version(), constraints="mcp==2.3\n", uv_exe=b"uv")
    folder = tmp_path / "Claude Extensions" / "batbase"
    zipfile.ZipFile(output).extractall(folder)
    return folder


def test_manifest_has_the_package_version(bundle: Path) -> None:
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == cellpy_connectors.__version__
    assert f"cellpy-connectors[mcp]=={cellpy_connectors.__version__}" in manifest["server"]["mcp_config"]["args"]


def test_every_file_the_manifest_names_is_in_the_bundle(bundle: Path) -> None:
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    config = manifest["server"]["mcp_config"]
    assert config["command"] == "${__dirname}/uv.exe"
    constraints = config["args"][config["args"].index("--constraints") + 1]
    assert " " not in constraints and "$" not in constraints  # uv splits this value at spaces
    for name in ["uv.exe", constraints, manifest["icon"], manifest["server"]["entry_point"]]:
        assert (bundle / name).is_file(), name


@pytest.mark.parametrize("allow_drafts", [False, True])
def test_batbase_mcp_reads_the_settings(bundle: Path, tmp_path: Path, allow_drafts: bool) -> None:
    _, env = check.server_command(bundle, tmp_path, allow_drafts=allow_drafts, uv=None)
    settings = BatBaseSettings.from_env(env)
    assert settings.url == "http://127.0.0.1:9"
    assert settings.mcp_allow_drafts is allow_drafts


def test_adding_records_is_off_and_the_address_is_required(bundle: Path) -> None:
    asked = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))["user_config"]
    assert asked["allow_drafts"]["default"] is False
    assert asked["batbase_url"]["required"] is True
    assert "default" not in asked["batbase_url"]


def test_a_changed_uv_download_is_refused(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    fake = tmp_path / "uv.zip"
    with zipfile.ZipFile(fake, "w") as archive:
        archive.writestr("uv.exe", b"not uv")
    monkeypatch.setattr(build, "UV_ZIP_URL", fake.as_uri())
    with pytest.raises(ValueError, match="checksum"):
        build.download_uv()
