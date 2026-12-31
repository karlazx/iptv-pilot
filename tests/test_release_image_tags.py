import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    "event,ref,versions",
    [
        ("push", "refs/tags/v0.2.0", ["0.2.0", "0.2"]),
        ("push", "refs/tags/v2.3.4", ["2.3.4", "2.3", "2"]),
        ("push", "refs/tags/v0.2.0-rc.6", ["0.2.0-rc.6"]),
        ("push", "refs/tags/v2.3.4-rc.12", ["2.3.4-rc.12"]),
        ("workflow_dispatch", "refs/tags/v2.3.4", []),
        ("workflow_dispatch", "refs/heads/main", []),
    ],
)
def test_shared_image_tags(event, ref, versions):
    workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text("utf-8"))
    job = workflow["jobs"]["images"]
    steps = job["steps"]
    selector = next(step for step in steps if step.get("id") == "image_tags")
    assert selector["run"] == 'python3 scripts/release_image_tags.py >> "$GITHUB_OUTPUT"'
    assert selector["env"] == {"VARIANT": "${{ matrix.variant }}", "SUFFIX": "${{ matrix.suffix }}"}
    meta = next(step for step in steps if step.get("id") == "meta")["with"]
    assert meta["flavor"] == "latest=false"
    assert meta["tags"] == "${{ steps.image_tags.outputs.tags }}"
    build = next(step for step in steps if "docker/build-push-action" in step.get("uses", ""))
    assert build["with"]["push"] == "${{ github.event_name == 'push' }}"
    assert build["with"]["tags"] == "${{ steps.meta.outputs.tags }}"

    matrix = job["strategy"]["matrix"]["include"]
    assert {row["variant"] for row in matrix} == {"app", "ai", "live-normalizer", "asr-intel"}
    seen = set()
    for row in matrix:
        variant = row["variant"]
        output = subprocess.check_output(
            [sys.executable, "scripts/release_image_tags.py"],
            cwd=ROOT,
            env=dict(
                os.environ,
                GITHUB_EVENT_NAME=event,
                GITHUB_REF=ref,
                VARIANT=variant,
                SUFFIX=row["suffix"],
            ),
            text=True,
        ).splitlines()
        suffix = "" if variant == "app" else "-" + variant
        expected = [v + suffix for v in versions] or ["cache-preview-" + variant]
        if variant == "app" and len(versions) > 1:
            expected.append("latest")
        assert output == ["tags<<EOF", *(f"type=raw,value={t}" for t in expected), "EOF"]
        assert seen.isdisjoint(expected)
        seen.update(expected)
