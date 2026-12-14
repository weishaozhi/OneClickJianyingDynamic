"""Create a new editable Jianying draft without changing its template or index."""
import json
from pathlib import Path
import tempfile

from engine import FPS, JobError, micros, output_name


def create_draft(source, caption, video, plan, output, status, music=None):
    try:
        import pyJianYingDraft as draft
    except ImportError as exc:
        raise JobError("草稿组件未安装。请运行「Install-Draft-Support.cmd」后重试。") from exc

    # Keep the editor's list refresh under the editor's control. Write the completed
    # project in one rename, with a fresh name and a separate video and text track.
    status("正在生成可编辑的剪映草稿…")
    name = output_name("一键出片")
    width, height = int(video["width"]), int(video["height"])
    rotation = next((item.get("rotation", 0) for item in video.get("side_data_list", [])
                     if "rotation" in item), 0)
    if abs(round(float(rotation))) % 180 == 90:
        width, height = height, width
    try:
        with tempfile.TemporaryDirectory(prefix=".jianying-", dir=output) as staging:
            script = draft.DraftFolder(staging).create_draft(name, width, height, fps=FPS)
            material = draft.VideoMaterial(str(source))
            script.add_track(draft.TrackType.video, "画面", mute=True)
            script.add_track(draft.TrackType.text, "文案")
            draft_duration = micros(plan.total_frames)
            if music:
                script.add_track(draft.TrackType.audio, "配乐")
                audio = draft.AudioMaterial(music)
                if audio.duration <= 0:
                    raise JobError("本地配乐读不到有效的时长。")
                # 短视频循环铺满成片，长音乐截取到与成片结束时间完全一致。
                offset = 0
                while offset < draft_duration:
                    length = min(audio.duration, draft_duration - offset)
                    clip = draft.AudioSegment(
                        audio, draft.trange(offset, length),
                        source_timerange=draft.trange(0, length),
                    )
                    script.add_segment(clip, "配乐")
                    offset += length
            transitions = draft.TransitionType
            transition = getattr(transitions, "柔雅衔接", None) or getattr(transitions, "叠化", None)
            if plan.cuts and transition is None:
                raise JobError("草稿组件没有可用的循环转场。")
            for start in range(0, plan.total_frames, plan.source_frames):
                end = min(start + plan.source_frames, plan.total_frames)
                clip_duration = micros(end) - micros(start)
                # MediaInfo may report the end a fraction of a frame early.
                actual = min(clip_duration, material.duration)
                if actual <= 0 or clip_duration - actual > micros(1):
                    raise JobError("剪映组件读出的素材时长与视频时长不符。可改用「生成导入素材」。")
                clip = draft.VideoSegment(material, draft.trange(micros(start), clip_duration),
                                          source_timerange=draft.trange(0, actual))
                if end in plan.cuts:
                    next_length = min(plan.source_frames, plan.total_frames - end)
                    frames = min(6, clip_duration * FPS // 2_000_000, next_length // 2)
                    if frames > 0:
                        clip.add_transition(transition, duration=micros(frames))
                script.add_segment(clip, "画面")

            text = draft.TextSegment(
                caption, draft.trange(0, micros(plan.total_frames)),
                style=draft.TextStyle(color=(1.0, 1.0, 1.0)),
                clip_settings=draft.ClipSettings(transform_y=-0.62),
            )
            script.add_segment(text, "文案")
            script.save()
            project = Path(staging) / name
            content = project / "draft_content.json"
            metadata = project / "draft_meta_info.json"
            data = json.loads(content.read_text(encoding="utf-8-sig"))
            tracks = [track.get("type") for track in data.get("tracks", [])]
            if (data.get("duration") != micros(plan.total_frames)
                    or "video" not in tracks or "text" not in tracks
                    or (music and "audio" not in tracks)
                    or any(track.get("type") == "video" and not track.get("attribute")
                           for track in data.get("tracks", []))
                    or not metadata.is_file()):
                raise JobError("草稿文件缺少完整的视频、文字或静音画面轨。")
            destination = output / name
            project.rename(destination)
    except (OSError, RuntimeError, ValueError) as exc:
        raise JobError(f"生成草稿失败。{exc}") from exc
    return destination
