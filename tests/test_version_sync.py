"""Guards the automatic versioning contract.

The release workflow (``.github/workflows/release.yml``) bumps the version via
python-semantic-release and must realign every artifact that carries it. These
tests make any drift a failing test instead of a broken ``uv sync --frozen``
Docker build or an inconsistent MCPB manifest.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

_ROOT = Path(__file__).parent.parent


def _pyproject_version() -> str:
    text = (_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
    assert match, "pyproject.toml has no project version line"
    return match.group(1)


def _manifest_version() -> str:
    manifest = json.loads((_ROOT / "manifest.json").read_text(encoding="utf-8"))
    version = manifest.get("version")
    assert isinstance(version, str), "manifest.json has no version field"
    return version


def _uv_lock_root_version() -> str | None:
    """The root package's version entry in uv.lock (name/version adjacency)."""
    text = (_ROOT / "uv.lock").read_text(encoding="utf-8")
    match = re.search(
        r'name = "dspace-mcp-write"\nversion = "([^"]+)"', text
    )
    return match.group(1) if match else None


def test_version_sources_are_in_sync() -> None:
    pyproject = _pyproject_version()
    assert pyproject == _manifest_version(), (
        "manifest.json version drifted from pyproject.toml; run "
        "`uv run semantic-release version --no-commit` or align them manually."
    )
    lock = _uv_lock_root_version()
    assert lock is not None, "uv.lock lost the dspace-mcp-write root entry"
    assert pyproject == lock, (
        "uv.lock drifted from pyproject.toml; run `uv lock` to realign it."
    )


def test_release_workflow_and_config_agree() -> None:
    """The workflow must drive the tool this pyproject configures."""
    workflow = (_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert "semantic-release version" in workflow
    assert "manifest.json:version" in (
        (_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )
