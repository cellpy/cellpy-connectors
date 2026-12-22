"""Build ``dist/batbase.mcpb``, the one-click BatBase extension for Claude Desktop on Windows.

    uv run packaging/mcpb/build.py

The file is a zip with ``manifest.json``, an icon and ``uv.exe``. On the first
start uv downloads Python and this version of ``cellpy-connectors[mcp]`` from
PyPI, so the user needs neither uv nor Python (ife-bat/batbase#1486).
uv is inside the file because Claude Desktop on Windows often cannot find one
that the user has installed (anthropics/claude-code#46064).

The manifest gives ``--directory`` and a relative ``constraints.txt``, because uv
splits the value of ``--constraints`` at spaces and the extension is installed
under ``Claude Extensions``.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import subprocess
import tomllib
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DEFAULT_OUTPUT = ROOT / "dist" / "batbase.mcpb"

# To upgrade uv, change both; the checksum is in the release's ``.zip.sha256`` file.
UV_VERSION = "0.14.0"
UV_ZIP_SHA256 = "4599e5fcab7f4eb1c1524c2ead0a95f825971b5d32015cdc22477193b4b7e27f"
UV_ZIP_URL = f"https://github.com/astral-sh/uv/releases/download/{UV_VERSION}/uv-x86_64-pc-windows-msvc.zip"


def package_version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def manifest_text(version: str) -> str:
    """``manifest.json`` for this version of the package. Raises ``ValueError`` if it is not JSON."""
    text = (HERE / "manifest.json").read_text(encoding="utf-8").replace("{version}", version)
    json.loads(text)
    return text


def constraints_text() -> str:
    """The dependency versions in ``uv.lock``, so a later release of one cannot break an installed file."""
    command = ["uv", "export", "--locked", "--extra", "mcp", "--no-dev", "--no-emit-project", "--no-hashes"]
    command += ["--no-annotate", "--no-header", "--quiet"]
    return subprocess.run(command, cwd=ROOT, check=True, capture_output=True, text=True).stdout


def download_uv() -> bytes:
    """``uv.exe`` from uv's release. Raises ``ValueError`` if the download is not the expected one."""
    with urllib.request.urlopen(UV_ZIP_URL, timeout=120) as response:
        archive = response.read()
    found = hashlib.sha256(archive).hexdigest()
    if found != UV_ZIP_SHA256:
        raise ValueError(f"{UV_ZIP_URL} has checksum {found}, expected {UV_ZIP_SHA256}")
    return zipfile.ZipFile(io.BytesIO(archive)).read("uv.exe")


def build(output: Path, *, version: str, constraints: str, uv_exe: bytes) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("manifest.json", manifest_text(version))
        bundle.writestr("constraints.txt", constraints)
        bundle.writestr("uv.exe", uv_exe)
        bundle.write(HERE / "icon.png", "icon.png")
        bundle.write(HERE / "LICENSE-uv.txt", "LICENSE-uv.txt")
        bundle.write(ROOT / "LICENSE", "LICENSE")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the BatBase extension for Claude Desktop.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    output = parser.parse_args().output
    version = package_version()
    build(output, version=version, constraints=constraints_text(), uv_exe=download_uv())
    print(f"{output}: BatBase {version}, uv {UV_VERSION}, {output.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
