"""Windows media pipeline. FFmpeg receives local paths as separate arguments."""
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from pathlib import Path
import json
import os
import shutil
import subprocess
import tempfile
import unicodedata
import uuid

FPS = 30
MIN_FRAMES, TARGET_FRAMES, MAX_FRAMES = 750, 810, 900
SAMPLE_RATE = 48_000
APP_DIR = Path(__file__).resolve().parent


class JobError(Exception):
    pass


@dataclass(frozen=True)
class Timeline:
    source_frames: int
    total_frames: int
    cuts: tuple

    @property
    def seconds(self):
        return Fraction(self.total_frames, FPS)

    @classmethod
    def from_duration(cls, duration):
        if duration <= 0:
            raise JobError("读不到有效的视频时长。")
        source = max(1, min(901, int(duration * FPS)))
        if duration > 30:
            total = TARGET_FRAMES
        elif source >= MIN_FRAMES:
            total = source
        else:
            lower = (MIN_FRAMES + source - 1) // source
            upper = MAX_FRAMES // source
            preferred = (2 * TARGET_FRAMES + source) // (2 * source)
            total = min(upper, max(lower, preferred)) * source if lower <= upper else TARGET_FRAMES
        section = ((15 + source - 1) // source) * source
        return cls(source, total, tuple(range(section, total - 8, section)))


def time_arg(frames):
    return f"{frames / FPS:.9f}"


def micros(frames):
    return (frames * 1_000_000) // FPS


def execute(args, stage, *, cwd=None, timeout=900):
    try:
        result = subprocess.run(
            [str(arg) for arg in args],
            cwd=cwd, timeout=timeout, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        raise JobError(f"{stage}失败。{exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise JobError(f"{stage}超时。") from exc
    if result.returncode:
        details = "\n".join(result.stderr.strip().splitlines()[-6:])
        raise JobError(f"{stage}失败。\n{details}".strip())
    return result.stdout


def find_tools():
    names = ("ffmpeg", "ffprobe")
    suffix = ".exe" if os.name == "nt" else ""
    folders = [APP_DIR / "bin", APP_DIR]
    if os.name == "nt":
        app_data = os.environ.get("LOCALAPPDATA")
        if app_data:
            folders.append(Path(app_data) / "Microsoft/WinGet/Links")
    for folder in folders:
        paths = tuple(folder / (name + suffix) for name in names)
        if all(path.is_file() for path in paths):
            return paths
    paths = tuple(shutil.which(name) for name in names)
    if all(paths):
        return paths
    raise JobError("找不到 FFmpeg 和 FFprobe。请按《使用说明》安装后重新打开软件。")


def probe(ffprobe, path):
    raw = execute([ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", path],
                  "读取素材", timeout=45)
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise JobError("无法读取素材信息。") from exc


def stream(info, kind):
    return next((item for item in info.get("streams", [])
                 if item.get("codec_type") == kind
                 and not item.get("disposition", {}).get("attached_pic")), None)


def duration(info, track, *, use_container=True):
    candidates = [(track.get("duration_ts"), track.get("time_base")), (track.get("duration"), "1")]
    if use_container:
        candidates.append((info.get("format", {}).get("duration"), "1"))
    for value, base in candidates:
        try:
            seconds = Fraction(value) * Fraction(base)
            if seconds > 0:
                return seconds
        except (TypeError, ValueError, OverflowError, ZeroDivisionError):
            pass
    raise JobError("素材没有可读取的时长。")


def locate_font():
    windows_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    local_fonts = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Windows/Fonts"
    candidates = [
        windows_fonts / "msyh.ttc", windows_fonts / "msyh.ttf", windows_fonts / "simsun.ttc",
        windows_fonts / "simhei.ttf", windows_fonts / "Deng.ttf",
        local_fonts / "msyh.ttc", Path("/System/Library/Fonts/Hiragino Sans GB.ttc"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise JobError("没有找到可渲染中文的字体。请在 Windows 中安装微软雅黑或宋体后重试。")


def caption_filter(caption, width, height, work):
    font_size = max(8, int(min(width * 0.052, height * 0.045)))
    for size in range(font_size, 7, -1):
        wrapped = []
        for line in caption.split("\n"):
            current, used = "", 0.0
            for char in line:
                units = 1.0 if unicodedata.east_asian_width(char) in "FWA" else 0.65
                if current and (used + units) * size > width * 0.82:
                    wrapped.append(current)
                    current, used = "", 0.0
                current += char
                used += units
            wrapped.append(current)
        if len(wrapped) * size * 1.25 <= height * 0.44:
            break
    else:
        raise JobError("文案太长，放不进画面。请缩短文案后重试。")

    shutil.copyfile(locate_font(), work / "caption-font")
    (work / "caption.txt").write_text("\n".join(wrapped), encoding="utf-8")
    return (
        "drawtext=fontfile=caption-font:textfile=caption.txt:expansion=none:"
        f"fontsize={size}:fontcolor=white:borderw={max(1, size // 15)}:"
        f"bordercolor=black:line_spacing={size // 4}:text_align=C:"
        "x=(w-tw)/2:y=max(h*0.05\\,min(h*0.94-th\\,h*0.77-th/2))"
    )


def normalize_video(ffmpeg, source, video_index, frames, destination):
    graph = (
        "fps=30,scale=w='max(2,min(1920,iw*sar))':h='max(2,min(1920,ih))':"
        "force_original_aspect_ratio=decrease:force_divisible_by=2:reset_sar=1,"
        f"tpad=stop_mode=clone:stop_duration=0.2,trim=end_frame={frames}"
    )
    execute([ffmpeg, "-hide_banner", "-loglevel", "error", "-n", "-i", source,
             "-map", f"0:{video_index}", "-an", "-vf", graph, "-frames:v", frames,
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p",
             destination], "准备视频素材")


def render(ffmpeg, ffprobe, source, info, video, plan, caption, music, music_track,
           destination, work, status):
    status("正在处理视频方向和帧率…")
    normalized = work / "source.mp4"
    normalize_video(ffmpeg, source, video["index"], min(plan.source_frames, plan.total_frames), normalized)
    normalized_info = probe(ffprobe, normalized)
    normalized_video = stream(normalized_info, "video")
    if normalized_video is None or int(normalized_video.get("nb_frames", 0)) != min(
            plan.source_frames, plan.total_frames):
        raise JobError("素材的实际帧数和读取到的时长不一致。请先用剪映重新导出原视频。")

    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-n",
               "-stream_loop", "-1", "-i", normalized]
    timing = f"[0:v]trim=end_frame={plan.total_frames},settb=expr=1/30,setpts=N"
    graph = []
    if plan.cuts:
        # Keep the temporal filter running continuously so it has the prior frames
        # at each loop boundary. Select its output only across the cut.
        windows = "+".join(f"between(n,{cut},{cut + 2})" for cut in plan.cuts)
        graph.extend([timing + ",split[clean][sample]",
                      "[sample]tmix=frames=4:weights='1 2 4 8'[mixed]"])
        timing = f"[clean][mixed]blend=all_expr=B:enable='{windows}'"
    if caption is not None:
        timing += "," + caption_filter(caption, normalized_video["width"], normalized_video["height"], work)
    graph.append(timing + "[picture]")

    audio = stream(info, "audio")
    sample_count = plan.total_frames * (SAMPLE_RATE // FPS)
    if audio:
        command += ["-i", source]
        loop_samples = min(plan.source_frames * (SAMPLE_RATE // FPS), sample_count)
        graph.append(
            f"[1:{audio['index']}]aresample={SAMPLE_RATE},aformat=channel_layouts=stereo,"
            f"apad=whole_len={loop_samples},atrim=end_sample={loop_samples},"
            f"asetpts=N/SR/TB,aloop=loop=-1:size={loop_samples},atrim=end_sample={sample_count},"
            f"volume={'0.40' if music else '1'}[original]"
        )
    if music:
        command += ["-i", music]
        index = 2 if audio else 1
        graph.append(
            f"[{index}:{music_track['index']}]aresample={SAMPLE_RATE},aformat=channel_layouts=stereo,"
            f"apad=whole_len={sample_count},atrim=end_sample={sample_count},asetpts=N/SR/TB[music]"
        )
        if audio:
            graph.append("[original][music]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[mix]")
    command += ["-filter_complex", ";".join(graph), "-map", "[picture]"]
    if music or audio:
        audio_output = "mix" if music and audio else "music" if music else "original"
        command += ["-map", f"[{audio_output}]", "-c:a", "aac", "-b:a", "192k"]
    command += ["-t", time_arg(plan.total_frames), "-c:v", "libx264",
                "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", destination]
    status(f"正在导出 {float(plan.seconds):.2f} 秒的视频…")
    execute(command, "导出成片", cwd=work)
    result = probe(ffprobe, destination)
    result_video = stream(result, "video")
    if (result_video is None or int(result_video.get("nb_frames", 0)) != plan.total_frames
            or ((music or audio) and not stream(result, "audio"))):
        raise JobError("导出后的画面帧数或音轨不完整。")


def write_subtitles(caption, frames, destination):
    milliseconds = (frames * 1000 + FPS // 2) // FPS
    seconds, milliseconds = divmod(milliseconds, 1000)
    minutes, seconds = divmod(seconds, 60)
    end = f"00:{minutes:02d}:{seconds:02d},{milliseconds:03d}"
    # Blank lines delimit subtitle blocks. Preserve the line with a non-breaking space.
    lines = "\n".join(line if line.strip() else "\u00a0" for line in caption.split("\n"))
    destination.write_text(f"1\n00:00:00,000 --> {end}\n{lines}\n\n", encoding="utf-8-sig")


def template_names(draft_root):
    """List local draft names in a Jianying draft directory."""
    folder = Path(draft_root).resolve() if draft_root else Path()
    if not folder.is_dir():
        return []
    meta = folder / "root_meta_info.json"
    names = []
    if meta.is_file():
        try:
            data = json.loads(meta.read_text(encoding="utf-8-sig"))
            names = [item.get("draft_name", "") for item in data.get("all_draft_store", [])
                     if item.get("draft_name") and not item.get("draft_is_invisible")
                     and not item.get("tm_draft_removed")]
        except (OSError, ValueError, TypeError):
            names = []
    if not names:
        names = [item.name for item in folder.iterdir()
                 if item.is_dir() and (item / "draft_content.json").is_file()]
    return sorted(set(names))


def default_draft_root():
    """Find Jianying's configured local draft directory."""
    try:
        meta = (Path(os.environ.get("LOCALAPPDATA", "")) / "JianyingPro/User Data/Projects"
                / "com.lveditor.draft/root_meta_info.json")
        data = json.loads(meta.read_text(encoding="utf-8-sig"))
        for item in data.get("all_draft_store", []):
            path = Path(item.get("draft_root_path", ""))
            if path.is_dir():
                return str(path)
    except (OSError, ValueError, TypeError):
        pass
    return ""


def output_name(prefix):
    return f"{prefix}-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}"


def process(source, caption, mode, output, music=None, template=None, save_mode="draft",
            status=lambda _: None):
    source = Path(source).resolve()
    output = Path(output).resolve()
    music = Path(music).resolve() if music else None
    caption = caption.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not source.is_file() or "\x00" in caption:
        raise JobError("请选择有效的视频。")
    if mode == "template" and not template:
        raise JobError("请选择模板草稿。")
    if mode != "template" and not caption:
        raise JobError("请填写画面文案。")
    if not output.is_dir():
        raise JobError("请选择一个已有的文件夹。")

    ffmpeg, ffprobe = find_tools()
    status("正在读取视频…")
    info = probe(ffprobe, source)
    video = stream(info, "video")
    if not video:
        raise JobError("这个文件没有可用的视频轨道。")
    plan = Timeline.from_duration(duration(info, video))

    if mode == "template":
        from draft_export import create_from_template
        draft = create_from_template(output, template, source, output, status)
        if save_mode == "draft":
            return draft
        from jianying_export import export_draft
        return export_draft(draft.name, output, status)
    if mode == "draft":
        from draft_export import create_draft
        return create_draft(source, caption, video, plan, output, status, music)
    if mode not in ("mp4", "assets"):
        raise JobError("未知的输出模式。")

    music_track = None
    if mode == "mp4":
        if music is None or not music.is_file():
            raise JobError("直接导出 MP4 时请选择本地配乐。")
        music_info = probe(ffprobe, music)
        music_track = stream(music_info, "audio")
        if not music_track or duration(music_info, music_track) < plan.seconds:
            raise JobError(f"请选一首至少 {float(plan.seconds):.2f} 秒的本地音乐。")
    else:
        music = None

    with tempfile.TemporaryDirectory(prefix="jianying-") as working, \
            tempfile.TemporaryDirectory(prefix=".jianying-", dir=output) as staging:
        work, stage = Path(working), Path(staging)
        name = output_name("成片" if mode == "mp4" else "剪映素材")
        if mode == "mp4":
            temporary = stage / f"{name}.mp4"
            destination = output / temporary.name
            render(ffmpeg, ffprobe, source, info, video, plan, caption, music, music_track,
                   temporary, work, status)
            if destination.exists():
                raise JobError("目标成片已存在，请重新生成。")
            temporary.rename(destination)
        else:
            asset_folder = stage / name
            asset_folder.mkdir()
            destination = output / name
            render(ffmpeg, ffprobe, source, info, video, plan, None, None, None,
                   asset_folder / "循环视频.mp4", work, status)
            write_subtitles(caption, plan.total_frames, asset_folder / "画面文案.srt")
            asset_folder.rename(destination)
    return destination
