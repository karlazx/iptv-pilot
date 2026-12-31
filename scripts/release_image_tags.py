"""Select explicit docker/metadata-action tags for the shared image repository."""

import os
import re


def image_tags(event: str, ref: str, variant: str, suffix: str) -> list[str]:
    if event == "workflow_dispatch":
        return [f"cache-preview-{variant}"]

    number = r"(?:0|[1-9][0-9]*)"
    match = re.fullmatch(rf"refs/tags/v({number})\.({number})\.({number})(-rc\.{number})?", ref)
    if event != "push" or not match:
        raise ValueError("Expected a stable or RC release tag")

    major, minor, patch, rc = match.groups()
    version = f"{major}.{minor}.{patch}"
    if rc:
        return [version + rc + suffix]

    tags = [version + suffix, f"{major}.{minor}{suffix}"]
    if major != "0":
        tags.append(major + suffix)
    if variant == "app":
        tags.append("latest")
    return tags


if __name__ == "__main__":
    tags = image_tags(
        os.environ["GITHUB_EVENT_NAME"],
        os.environ["GITHUB_REF"],
        os.environ["VARIANT"],
        os.environ["SUFFIX"],
    )
    print("tags<<EOF")
    for tag in tags:
        print(f"type=raw,value={tag}")
    print("EOF")
