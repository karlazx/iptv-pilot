import tomllib
from pathlib import Path

from packaging.version import Version

from iptv_pilot import __version__
from iptv_pilot.web.main import app
from scripts.package_portable import normalize_version


def test_release_version():
    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    tag = "v0.2.0-rc.5"
    assert app.version == __version__ == normalize_version(tag)
    assert project["version"] == str(Version(__version__))
    cli = tomllib.loads((root / "cli/pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert cli["version"] == project["version"]
    assert cli["dependencies"] == []
    notes = (root / "docs/releases" / f"{tag}.md").read_text(encoding="utf-8")
    assert f"iptv_pilot_cli-{cli['version']}-py3-none-any.whl" in notes
