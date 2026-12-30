"""Validate the standalone npm package and assemble local or CI artifacts."""

import hashlib
import json
import os
import re
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEST = ROOT / "artifacts"
SKILL = ROOT.parent / "skills/iptv-pilot/SKILL.md"


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def check():
    package = json.loads((ROOT / "package.json").read_bytes())
    lock = json.loads((ROOT / "package-lock.json").read_bytes())
    version = package["version"]
    require(re.fullmatch(r"(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){2}", version), "Invalid version")
    require(
        package["name"] == "iptv-pilot" and package["license"] == "Apache-2.0", "Metadata mismatch"
    )
    require(not package.get("dependencies"), "Unexpected runtime dependencies")
    require(lock["lockfileVersion"] == 3, "Unexpected lock format")
    for key in ("name", "version", "license", "engines", "bin", "devDependencies"):
        require(lock["packages"][""][key] == package[key], "Stale package lock")
    require(lock["name"] == package["name"] and lock["version"] == version, "Stale lock version")
    for path, entry in lock["packages"].items():
        if not path:
            continue
        name = path.removeprefix("node_modules/")
        require(name in {"typescript", "@types/node", "undici-types"}, "Review new dependency")
        require(entry["dev"] and entry["license"] in {"MIT", "Apache-2.0"}, "Review license")
        require(re.fullmatch(r"\d+\.\d+\.\d+", entry["version"]), "Invalid dependency version")
        tar = f"{name.split('/')[-1]}-{entry['version']}.tgz"
        require(
            entry["resolved"] == f"https://registry.npmjs.org/{name}/-/{tar}",
            "Unexpected registry or path",
        )
        require(
            re.fullmatch(r"sha512-[A-Za-z0-9+/]{86}==", entry["integrity"]), "Invalid integrity"
        )
    require(
        not re.search(
            r"file:|_auth|password|token|npm_[a-z0-9]{20}|\\\\|[a-z]:/",
            json.dumps(lock).replace("https://registry.npmjs.org/", ""),
            re.I,
        ),
        "Review private lock metadata",
    )
    require(
        (ROOT / "LICENSE").read_text() == (ROOT.parent / "LICENSE").read_text(), "License mismatch"
    )
    if "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf8") as output:
            print(f"version={version}", file=output)
    return version


def bundle(version):
    stem = f"iptv-pilot-{version}"
    tgz = DEST / f"{stem}.tgz"
    archive = DEST / f"{stem}-skill.zip"
    files = {
        "LICENSE",
        "NOTICE",
        "README.md",
        "package.json",
        "dist/client.js",
        "dist/main.js",
        "dist/mcp.js",
    }
    with tarfile.open(tgz, "r:gz") as tar:
        require(
            sorted(tar.getnames()) == sorted("package/" + f for f in files),
            "Unexpected tarball files",
        )
        for member in tar:
            require(
                member.isfile()
                and tar.extractfile(member).read() == (ROOT / member.name[8:]).read_bytes(),
                "Stale package content",
            )
    require(SKILL.read_text("utf8").startswith("---\nname: iptv-pilot\n"), "Invalid Skill")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(SKILL, "iptv-pilot/SKILL.md")
    with zipfile.ZipFile(archive) as z:
        require(z.read("iptv-pilot/SKILL.md") == SKILL.read_bytes(), "Skill mismatch")
    for path in (tgz, archive):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        path.with_name(path.name + ".sha256").write_bytes(f"{digest}  {path.name}\n".encode())


if __name__ == "__main__":
    require(sys.argv[1:] in (["check"], ["bundle"]), "Expected check or bundle")
    version = check()
    if sys.argv[1] == "bundle":
        bundle(version)
