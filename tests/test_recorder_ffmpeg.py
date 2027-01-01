import platform
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from iptv_pilot.recorder import main as recorder


@pytest.mark.parametrize(
    "configured, override, system, expected",
    [
        (" custom ", "override", "system", "custom"),
        ("auto", "override", "system", "override"),
        ("auto", "", "system", "system"),
        ("", "", "system", "system"),
        ("auto", "", None, "bundled"),
    ],
)
def test_recorder_ffmpeg_resolution_on_arm64(monkeypatch, configured, override, system, expected):
    monkeypatch.setattr(platform, "machine", lambda: "aarch64")
    monkeypatch.setenv("FFMPEG_BIN", configured)
    monkeypatch.setenv("IMAGEIO_FFMPEG_EXE", override)
    which = Mock(return_value=system)
    fallback = Mock(return_value="bundled")
    monkeypatch.setattr(recorder.shutil, "which", which)
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", SimpleNamespace(get_ffmpeg_exe=fallback))

    assert recorder._ffmpeg_executable() == expected
    if override:
        which.assert_not_called()
    else:
        which.assert_called_once_with("ffmpeg")
    assert fallback.call_count == int(expected == "bundled")
