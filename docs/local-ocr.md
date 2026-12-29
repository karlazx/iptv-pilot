# 单录像本地 OCR / Local OCR for one recording

安装可选依赖后，传入本地文件和时长（秒）。命令只打印预览，不写库、不改录像或转录。
Install the optional extra and supply a local file and duration in seconds. The command prints JSON and leaves the database, media and transcript untouched.

```sh
python -m pip install ".[ocr]"
python -m iptv_pilot.llm.local_ocr sample.mp4 30
```

优先使用 PATH 中的 FFmpeg 和 ffprobe，缺少 FFmpeg 时使用 imageio-ffmpeg 0.6.0，缺少 ffprobe 时解析 FFmpeg 元数据。模型由 RapidOCR 依赖提供，项目不分发模型。仅使用可信本地普通文件（MP4/MOV、Matroska、MPEG-TS、AVI、MPEG），拒绝网络协议与播放列表。
System FFmpeg and ffprobe take priority. Fallbacks are imageio-ffmpeg 0.6.0 for decoding and FFmpeg metadata when ffprobe is absent. RapidOCR supplies the models separately from this repository. Use trusted local regular files in the containers listed above. Network protocols and playlists are blocked.

按 offset 排序处理已封口、无重叠的 recording_parts（path、offset、duration），最多 180 段。采样顶部与底部关键帧，间隔至少 8 秒，可能漏字。单次命中按 1 秒估计，截止于分段末尾。请人工核对文字与时间。
Sealed, non-overlapping parts are sorted by offset (up to 180). Top and bottom keyframe strips are sampled at least eight seconds apart within each part. Brief captions can be missed. A single hit spans up to one second, clipped to its part. Review text and timing manually.

## Python

在已有 PyMongo 数据库 db 中，按录像 ID 重新预览并人工确认版本。命令行文件预览不绑定数据库 ID。
Preview the database recording by ID, then review its version before selection. The standalone file preview has no database identity.

```python
from iptv_pilot.llm.local_ocr import preview, select_track, set_summary_permission

candidate = preview(db.recordings.find_one({"_id": recording_id}))
print(candidate)
# After review / 人工确认后
select_track(db, recording_id, candidate["version"])
```

选用时重新识别，核对文件路径、大小、修改时间、分段与文字，拒绝空、过期或不完整的候选。仅插入 screen_text_tracks v1，相同文档重复选用无副作用，已有不同轨道受保护。摘要默认关闭。单条明确授权可在选用时传 allow_summary=True，或复核完整轨道后单独修改。
Selection repeats OCR and checks paths, sizes, modification times, parts and text. Empty, stale or incomplete candidates are rejected. Identical inserts are idempotent and differing tracks are protected. Summary hints default to off. Pass allow_summary=True only with recording-specific consent, or review the stored document separately.

```python
track = db.screen_text_tracks.find_one({"_id": recording_id})
print(track)
# Only after consent / 仅在授权后执行，撤回时使用 False
set_summary_permission(db, recording_id, track, enabled=True)
```

轨道变动后须重新读取并复核。撤回不追溯已生成摘要。
Re-read and review any changed track. Set enabled=False to revoke future use. Existing summaries remain unchanged.
