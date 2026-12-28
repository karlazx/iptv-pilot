"""Build and verify self-contained versioned IPTVPilot portable install bundles.

Uses Python standard library only so CI and release jobs need zero extra packages.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import tarfile
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

BUNDLE_FILES: tuple[tuple[str, int], ...] = (
    ("iptv-pilot.sh", 0o755),
    ("mac.command", 0o755),
    ("docker-compose.yml", 0o644),
    ("docker-compose.demo.yml", 0o644),
    ("docker-compose.portable.yml", 0o644),
    ("docker-compose.portable-demo.yml", 0o644),
    ("docker-compose.macos.yml", 0o644),
    ("config/mongod-core.conf", 0o644),
    ("scripts/db/init_mongo.js", 0o644),
    ("scripts/db/backup.sh", 0o755),
)

QUICKSTART_EN = """# IPTVPilot Portable Bundle v{version}

No Git, no manual `.env`, and no local Docker build required.

## Tier 1 Hosts
- **Linux x86-64** (Docker Engine + Compose >= 2.24.4 + AVX CPU)
- **Apple Silicon macOS** (Docker Desktop + Compose >= 2.24.4)

## Quick Start
- **macOS**: double-click `mac.command` (or run `./iptv-pilot.sh start --open`)
- **Linux**: `./iptv-pilot.sh start`
- **Isolated Demo**: `./iptv-pilot.sh --lang en demo start` (http://127.0.0.1:5191/, `compact` profile with `background`)
  The launcher language sets the initial sample language only. To choose independently, run `./iptv-pilot.sh --lang en demo config` and set `DEMO_LOCALE=en` or `zh-CN` in `.env.portable-demo.local` before first start. Later language changes leave saved settings and data intact. Legacy files without this key default to Chinese.
- **Preflight**: `./iptv-pilot.sh [--lang zh|en] preflight`
- **Optional Smart/AI mode**: `./iptv-pilot.sh enable-smart` (switches config only after pull/model download succeed)
- **Status / Allowlist Diagnostics / Stop**: `./iptv-pilot.sh status | diagnose [--lang zh|en] | stop`
- **Backup / Upgrade / Rollback**: `./iptv-pilot.sh backup | upgrade <ver> [--confirm-downgrade] | rollback [snap]`

Web UI binds to `127.0.0.1` by default; MongoDB is never published to the host.
Rollback never runs `--drop` or guesses `latest`; it verifies only the snapshot-bound archive inside the `backup` container (`--dryRun`).
"""

QUICKSTART_ZH = """# IPTVPilot 极简安装包 v{version}

无需 Git、无需手填 `.env`、无需本地编译镜像。

## 第一批目标主机
- **Linux x86-64**（Docker Engine + Compose >= 2.24.4 + AVX 指令集）
- **Apple Silicon macOS**（Docker Desktop + Compose >= 2.24.4）

## 快速开始
- **macOS**：双击 `mac.command`（或执行 `./iptv-pilot.sh start --open`）
- **Linux**：执行 `./iptv-pilot.sh start`
- **隔离体验版（Demo）**：`./iptv-pilot.sh --lang zh demo start`（http://127.0.0.1:5191/，`compact` 模式含 `background` 调度）
  启动器语言仅在首次生成 Demo 配置时决定样例语言。要单独选择，请先运行 `./iptv-pilot.sh --lang zh demo config`，首次启动前在 `.env.portable-demo.local` 中设置 `DEMO_LOCALE=zh-CN` 或 `en`。之后切换提示语言会保留配置和数据，旧配置缺少此项时仍默认中文。
- **环境预检**：`./iptv-pilot.sh [--lang zh|en] preflight`
- **按需升级智能版（SenseVoice CPU）**：`./iptv-pilot.sh enable-smart`（拉取与模型下载成功后再切换正式配置）
- **状态 / 白名单脱敏诊断 / 保留数据停机**：`./iptv-pilot.sh status | diagnose [--lang zh|en] | stop`
- **备份 / 升级 / 回退**：`./iptv-pilot.sh backup | upgrade <版本> [--confirm-downgrade] | rollback [快照名]`

管理台默认仅监听 `127.0.0.1`，数据库不对外暴露端口。
回退绝不执行 `--drop` 或猜测 `latest` 归档，仅核对快照绑定归档（在 `backup` 容器内 `--dryRun`）。
"""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def normalize_version(raw: str) -> str:
    version = raw.strip()
    if version.startswith("v"):
        version = version[1:]
    if not version or "/" in version or "\\" in version or ".." in version:
        raise ValueError(f"invalid version string: {raw!r}")
    return version


def build_bundle(
    *,
    version: str,
    output_dir: Path,
    image_repo: str = "ghcr.io/karlazx/iptv-pilot",
    source_root: Path = ROOT,
    mongodb_tag: str = "8.2.0-ubi9",
) -> dict[str, Path]:
    ver = normalize_version(version)
    bundle_name = f"iptv-pilot-portable-{ver}"
    output_dir.mkdir(parents=True, exist_ok=True)

    payloads: dict[str, tuple[bytes, int]] = {}
    for rel, mode in BUNDLE_FILES:
        src = source_root / rel
        if not src.is_file():
            raise FileNotFoundError(f"missing required portable bundle file: {src}")
        data = src.read_bytes()
        if rel.endswith((".sh", ".command")):
            data = data.replace(b"\r\n", b"\n")
        payloads[rel] = (data, mode)

    payloads["README.md"] = (QUICKSTART_EN.format(version=ver).encode("utf-8"), 0o644)
    payloads["README.zh-CN.md"] = (QUICKSTART_ZH.format(version=ver).encode("utf-8"), 0o644)

    checksums = {rel: sha256_bytes(data) for rel, (data, _mode) in sorted(payloads.items())}
    manifest = {
        "schema_version": 1,
        "version": ver,
        "image_repo": image_repo,
        "app_tag": ver,
        "ai_tag": f"{ver}-ai",
        "mongodb_tag": mongodb_tag,
        "platforms": ["linux/amd64", "linux/arm64"],
        "intel_only_variants": ["live-normalizer", "asr-intel"],
        "files": checksums,
    }
    manifest_bytes = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
    payloads[".portable-manifest.json"] = (manifest_bytes, 0o644)

    tar_path = output_dir / f"{bundle_name}.tar.gz"
    with tarfile.open(tar_path, "w:gz") as tf:
        for rel, (data, mode) in sorted(payloads.items()):
            info = tarfile.TarInfo(name=f"{bundle_name}/{rel}")
            info.size = len(data)
            info.mode = mode
            info.mtime = 0
            tf.addfile(info, io.BytesIO(data))

    zip_path = output_dir / f"{bundle_name}.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, (data, mode) in sorted(payloads.items()):
            zinfo = zipfile.ZipInfo(filename=f"{bundle_name}/{rel}")
            zinfo.date_time = (2026, 1, 1, 0, 0, 0)
            zinfo.compress_type = zipfile.ZIP_DEFLATED
            zinfo.external_attr = (0o100000 | mode) << 16
            zf.writestr(zinfo, data)

    sums_path = output_dir / "SHA256SUMS.txt"
    sum_lines = [
        f"{sha256_bytes(tar_path.read_bytes())}  {tar_path.name}",
        f"{sha256_bytes(zip_path.read_bytes())}  {zip_path.name}",
    ]
    sums_path.write_text("\n".join(sum_lines) + "\n", encoding="utf-8")
    return {"tar_gz": tar_path, "zip": zip_path, "checksums": sums_path}


def verify_bundle_dir(bundle_dir: Path) -> dict:
    manifest_path = bundle_dir / ".portable-manifest.json"
    if not manifest_path.is_file():
        raise ValueError(f"missing .portable-manifest.json in {bundle_dir}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != 1:
        raise ValueError(f"unsupported manifest schema_version: {manifest.get('schema_version')}")
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        raise ValueError("manifest files map is empty")
    for rel, expected_hash in files.items():
        target = bundle_dir / rel
        if not target.is_file():
            raise ValueError(f"missing file listed in manifest: {rel}")
        actual_hash = sha256_bytes(target.read_bytes())
        if actual_hash != expected_hash:
            raise ValueError(f"checksum mismatch for {rel}: expected {expected_hash}, got {actual_hash}")
    return manifest


def verify_bundle(path: Path) -> dict:
    if path.is_dir():
        return verify_bundle_dir(path)
    with tempfile.TemporaryDirectory(prefix="iptv-portable-verify-") as tmp:
        tmp_path = Path(tmp)
        if path.name.endswith(".tar.gz") or path.name.endswith(".tgz"):
            with tarfile.open(path, "r:gz") as tf:
                tf.extractall(tmp_path, filter="data")
        elif path.name.endswith(".zip"):
            with zipfile.ZipFile(path, "r") as zf:
                zf.extractall(tmp_path)
        else:
            raise ValueError(f"unsupported bundle format: {path}")
        children = [p for p in tmp_path.iterdir() if p.is_dir()]
        target_dir = children[0] if len(children) == 1 else tmp_path
        return verify_bundle_dir(target_dir)


def main() -> int:
    parser = argparse.ArgumentParser(description="Package or verify IPTVPilot portable install bundles.")
    parser.add_argument("--version", help="Release version without leading v (e.g. 0.1.0).")
    parser.add_argument("--output-dir", default="dist/portable", help="Directory for output archives.")
    parser.add_argument("--image", default="ghcr.io/karlazx/iptv-pilot", help="GHCR image repository.")
    parser.add_argument("--verify", help="Verify an existing bundle directory, .tar.gz, or .zip.")
    args = parser.parse_args()

    if args.verify:
        manifest = verify_bundle(Path(args.verify))
        print(f"verified portable bundle v{manifest['version']} ({len(manifest['files'])} files)")
        return 0
    if not args.version:
        parser.error("--version is required when not using --verify")
    out = build_bundle(version=args.version, output_dir=Path(args.output_dir), image_repo=args.image)
    print(f"built: {out['tar_gz']} | {out['zip']} | {out['checksums']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
