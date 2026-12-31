import subprocess

import pytest


def test_capture_and_replay_synthetic_stream(tmp_path):
    av = pytest.importorskip("av")
    ffmpeg = pytest.importorskip("imageio_ffmpeg")
    pytest.importorskip("numpy")
    from iptv_pilot.asr.audio import audio_windows
    from iptv_pilot.recorder.capture import capture
    from iptv_pilot.web.remux import remux

    source = tmp_path / "tone.ts"
    recording = tmp_path / "recording.ts"
    replay = tmp_path / "replay.mp4"
    subprocess.run(
        [
            ffmpeg.get_ffmpeg_exe(), "-loglevel", "error",
            "-f", "lavfi", "-i", "color=size=64x64:rate=10",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
            "-t", "1.5", "-c:v", "libx264", "-c:a", "aac", str(source),
        ],
        check=True,
        timeout=30,
    )
    capture(str(source), recording, duration_seconds=10)
    remux(recording, replay)
    with av.open(str(replay)) as container:
        assert sum(1 for _ in container.decode(video=0)) == 15

    for path in (recording, replay):
        windows = list(audio_windows(str(path), seconds=1))
        assert [offset for offset, _ in windows] == [0, 1]
        assert len(windows[0][1]) == 16000
        assert 7000 < len(windows[1][1]) < 10000
        assert all(abs(samples).max() > 0.05 for _, samples in windows)
