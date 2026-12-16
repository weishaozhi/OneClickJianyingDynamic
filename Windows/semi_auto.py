"""M2: Semi-automatic template replacement for encrypted Jianying drafts.

The draft JSON is encrypted in Jianying 11.7+, so we never parse or rewrite it.
Instead we copy the whole template folder (encryption-safe), build a replacement
clip with FFmpeg that matches the template duration exactly, register the copy
in Jianying, and guide the user through the single in-app step that only the app
itself can do: replacing the video material. The user saves in Jianying; this
module verifies the save by observing the draft's timeline update timestamp.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from engine import JobError, duration, execute, find_tools, normalize_video, output_name, probe, stream


META_NAME = "root_meta_info.json"


def meta_path(draft_root: Path) -> Path:
    return (Path(os.environ.get("LOCALAPPDATA", "")) / "JianyingPro/User Data/Projects"
            / "com.lveditor.draft" / META_NAME)


def read_meta(draft_root: Path) -> dict:
    path = meta_path(draft_root)
    if not path.is_file():
        raise JobError("找不到剪映草稿索引文件（root_meta_info.json）。请先启动一次剪映。")
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise JobError(f"读取剪映草稿索引失败。{exc}") from exc


def write_meta(draft_root: Path, meta: dict) -> None:
    try:
        meta_path(draft_root).write_text(
            json.dumps(meta, ensure_ascii=False, separators=(",", ":")), encoding="utf-8-sig")
    except OSError as exc:
        raise JobError(f"写入剪映草稿索引失败。{exc}") from exc


def template_duration(draft_root: Path, template: str) -> int:
    """Return template timeline duration in microseconds from Jianying's index."""
    for item in read_meta(draft_root).get("all_draft_store", []):
        if item.get("draft_name") == template:
            try:
                value = int(item.get("tm_duration", 0))
            except (TypeError, ValueError):
                value = 0
            if value > 0:
                return value
    raise JobError("读不到模板草稿时长，请确认该草稿在剪映草稿列表中可见。")


def prepare_loop_video(ffmpeg, ffprobe, source: Path, video: dict, duration_us: int,
                       destination: Path, work: Path, status) -> None:
    """Normalize source video and loop/truncate to the template duration exactly."""
    info = probe(ffprobe, source)
    track = stream(info, "video")
    if not track:
        raise JobError("新视频没有可用的视频轨。")
    from engine import normalize_video
    # Normalize at native frame count up to a generous cap; then stream-loop and trim
    # by time so the result ends at the template duration (microsecond precision).
    native_frames = max(1, min(900, int(float(track.get("duration") or 1) * 30)))
    normalized = work / "loop-source.mp4"
    normalize_video(ffmpeg, source, video["index"], native_frames, normalized)
    total_seconds = duration_us / 1_000_000
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-n",
               "-stream_loop", "-1", "-i", normalized,
               "-t", f"{total_seconds:.6f}", "-an", "-c:v", "libx264",
               "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
               "-movflags", "+faststart", destination]
    status("正在按模板时长生成替换视频…")
    execute(command, "生成替换视频", timeout=900)
    result = probe(ffprobe, destination)
    result_video = stream(result, "video")
    if not result_video:
        raise JobError("替换视频没有视频轨。")
    seconds = float(result_video.get("duration") or duration(result, result_video))
    if abs(seconds - total_seconds) > 0.08:
        raise JobError(f"替换视频时长与目标不一致（{seconds:.3f}s vs {total_seconds:.3f}s）。")


def clone_draft(draft_root: Path, template: str, status) -> tuple[Path, str]:
    """Copy an encrypted draft folder and register the copy in Jianying's index."""
    template_dir = (draft_root / template).resolve()
    if not (template_dir / "draft_content.json").is_file():
        raise JobError(f"草稿目录中没有名为「{template}」的模板。")
    name = output_name("模板替换")
    destination = draft_root / name
    if destination.exists():
        raise JobError("新草稿目录已存在，请稍后重试。")
    status("正在复制模板草稿…")
    try:
        running = subprocess.run(["tasklist", "/FI", "IMAGENAME eq JianyingPro.exe"],
                                 stdout=subprocess.PIPE, text=True, encoding="utf-8",
                                 errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if "JianyingPro.exe" in (running.stdout or ""):
            status("提示：剪映正在运行，副本登记可能被剪映覆盖；请重启剪映后再在首页打开该副本。")
    except Exception:
        pass
    shutil.copytree(template_dir, destination)
    # Draft copy keeps identical internal IDs; clear stale caches so the app rebuilds
    # derived data for the copy instead of reusing the template's cached state.
    for relative in [".backup", "qr_upload", "deepagent"]:
        cached = destination / relative
        if cached.is_dir():
            shutil.rmtree(cached, ignore_errors=True)
    for path in destination.glob("draft_content.json.bak"):
        path.unlink(missing_ok=True)
    for path in destination.glob("*.db"):
        path.unlink(missing_ok=True)

    meta = read_meta(draft_root)
    source_item = next((item for item in meta.get("all_draft_store", [])
                        if item.get("draft_name") == template), None)
    if source_item is None:
        shutil.rmtree(destination, ignore_errors=True)
        raise JobError("模板草稿不在剪映草稿索引中，请先打开一次剪映。")
    import uuid
    new_item = dict(source_item)
    new_item["draft_name"] = name
    new_item["draft_id"] = str(uuid.uuid4()).upper()
    new_item["draft_fold_path"] = str(destination).replace("\\", "/")
    new_item["draft_root_path"] = str(draft_root).replace("\\", "/")
    # Home page sorts drafts by tm_draft_modified DESC (latest first) --
    # verified against root_meta_info.json: all_draft_store is ordered by
    # tm_draft_modified, and there is NO create_time/update_time field in
    # this Jianying version. Stamp the clone strictly newer than every
    # existing draft so it lands in the first slot; also refresh the
    # filesystem mtimes, which the app may consult as a fallback.
    now_us = int(time.time() * 1_000_000)
    newest = 0
    for item in meta.get("all_draft_store", []):
        for key in ("tm_draft_modified", "tm_draft_create"):
            try:
                newest = max(newest, int(item.get(key) or 0))
            except (TypeError, ValueError):
                pass
    stamp_us = max(now_us, newest + 1_000_000)
    new_item["tm_draft_modified"] = stamp_us
    new_item["tm_draft_create"] = stamp_us
    # Drop the wrong field names if the template item happened to carry them.
    new_item.pop("create_time", None)
    new_item.pop("update_time", None)
    now_s = time.time()
    if stamp_us // 1_000_000 > int(now_s):
        now_s = stamp_us / 1_000_000
    # CRITICAL: on startup Jianying rescans draft folders and rebuilds
    # tm_draft_modified from the folder's own draft_settings
    # (draft_last_edit_time, epoch seconds). Verified: a clone stamped only
    # in root_meta_info.json reverted to the template's exact timestamp
    # after one restart and dropped out of the first slot. Update the
    # copied draft_settings too so the rescan keeps the new time.
    settings_path = destination / "draft_settings"
    if settings_path.is_file():
        try:
            text = settings_path.read_text(encoding="utf-8-sig", errors="replace")
            new_text, n = re.subn(r"draft_last_edit_time=\d+",
                                  f"draft_last_edit_time={stamp_us // 1_000_000}", text)
            if n:
                settings_path.write_text(new_text, encoding="utf-8")
        except OSError:
            pass
    try:
        os.utime(destination, (now_s, now_s))
        content = destination / "draft_content.json"
        if content.is_file():
            os.utime(content, (now_s, now_s))
    except OSError:
        pass
    meta.setdefault("all_draft_store", []).append(new_item)
    if isinstance(meta.get("draft_ids"), list):
        meta["draft_ids"].append(new_item["draft_id"])
    write_meta(draft_root, meta)
    return destination, name


def wait_for_save(draft_dir: Path, baseline: float, timeout: float, status) -> None:
    """Wait until Jianying writes the copied draft (user saved after replacement)."""
    status("正在等待剪映保存…（请在剪映中替换视频并保存）")
    deadline = time.monotonic() + timeout
    watched = draft_dir / "draft_content.json"
    while time.monotonic() < deadline:
        if watched.is_file() and watched.stat().st_mtime > baseline + 1:
            return
        time.sleep(1)
    raise JobError("等待保存超时。请在剪映中完成「替换素材」并保存后重试。")


def open_in_jianying(draft_dir: Path) -> None:
    """Ask the shell to open the copied draft folder in File Explorer."""
    try:
        os.startfile(str(draft_dir))
    except OSError:
        pass


def create_semi_auto(draft_root, template, source, video, status) -> tuple[Path, Path, str]:
    draft_root = Path(draft_root).resolve()
    source = Path(source).resolve()
    if not draft_root.is_dir():
        raise JobError("请选择有效的剪映草稿目录。")
    if not source.is_file():
        raise JobError("请选择有效的视频文件。")

    duration_us = template_duration(draft_root, template)
    ffmpeg, ffprobe = find_tools()
    import tempfile
    with tempfile.TemporaryDirectory(prefix="jianying-loop-") as tmp:
        work = Path(tmp)
        built = work / "replacement.mp4"
        prepare_loop_video(ffmpeg, ffprobe, source, video, duration_us, built, work, status)
        draft_dir, name = clone_draft(draft_root, template, status)
        try:
            shutil.copyfile(built, draft_dir / "替换视频.mp4")
        except OSError as exc:
            shutil.rmtree(draft_dir, ignore_errors=True)
            raise JobError(f"复制替换视频失败。{exc}") from exc
    return draft_dir, draft_dir / "替换视频.mp4", name
