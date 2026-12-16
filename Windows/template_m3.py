"""M3 template replacement workflow (solidified from the verified 5-step runs).

Pipeline, all via the calibrated Win32 GUI (2560x1600, Jianying maximized):
  1. Close Jianying, clone the template draft folder + register in the index,
     restart Jianying, open the clone from the home page.
  2. No track locking and no clearing step: the template ships with FX/text
     tracks locked and an empty cover track. Just import the raw source file
     and drag it to the cover-track start.
  3. Duration-driven magnetic fill: clips_needed = ceil(template_seconds /
     clip_seconds) (e.g. a ~4s clip needs 8 clips = drag 1 + paste 7 to pass
     30s; a 3s clip needs 10 clips which lands exactly, no trim). Copy the
     first clip and paste (clips_needed - 1) times, then verify by pixels:
     only if the cover end overshoots the template end do Ctrl+B split at the
     template end and Delete the excess tail; if it undershoots, paste more.
  4. Search a transition (default 柔雅衔接), press ENTER and wait 3s for the
     search results, drag the first result onto the first seam, confirm the
     repeat-frame dialog if shown, select the seam and click 应用全部.
  5. Export: click 导出, click the cyan confirm button, wait (default 15s,
     configurable), click 关闭 on the completion dialog, then 回首页 via the
     top-left menu. Poll the output folder until the MP4 size is stable.

CLI:
  py -3.11 -B template_m3.py --source <video> --template 12.14模版 \
      --draft-root "D:\\JianyingPro Drafts" --output <export folder> \
      [--export-wait 15] [--transition 柔雅衔接] [--draft-only]
"""
from __future__ import annotations

import argparse
import ctypes
import re
import subprocess
import time
from pathlib import Path

from gui_automation import User32, RECT, VK, COORDS, GuiError
from semi_auto import clone_draft
from m3_config import Timing, load_config
from hotkey import HotkeyManager

BASE = Path(__file__).resolve().parent
VK.setdefault("END", 0x23)
VK.setdefault("HOME", 0x24)
LOCK_X, FX_Y, TEXT_Y = 70, 1101, 1140
COVER_Y, COVER_LABEL_Y = 1250, 1176
def _find_jianying_exe() -> str | None:
    root = Path(r"D:\JianyingPro")
    cands = sorted(root.rglob("JianyingPro.exe"),
                   key=lambda p: p.stat().st_mtime if p.exists() else 0,
                   reverse=True)
    # Prefer the versioned folder exe over the launcher shim when both exist.
    for p in cands:
        if p.parent != root:
            return str(p)
    return str(cands[0]) if cands else None


# Active timing configuration. GUI/run_m3 replace these with fresh objects.
TIMING = Timing()
ABORT = None  # threading.Event, checked between operations
START_STEP = 1
STEP_NAMES = {1: "克隆并打开草稿", 2: "导入素材", 3: "铺满并截取", 4: "转场应用全部", 5: "导出与返回首页"}


def _check_abort(status=None):
    if ABORT is not None and ABORT.is_set():
        if status:
            status("已触发全局中断热键 F12，正在安全停止。")
        raise GuiError("用户按 F12 中断自动化。")


def _step(step_no: int, status) -> bool:
    """Return True if this step should run, else log/skip it."""
    if step_no < START_STEP:
        status(f"跳过步骤{step_no}：从步骤{START_STEP}开始（{STEP_NAMES.get(START_STEP, '')}）")
        return False
    _check_abort(status)
    return True


def _enabled(key: str) -> bool:
    return TIMING.enabled(key)


def _wait(key: str) -> float:
    return TIMING.wait(key)


def _force_fg(api: User32) -> None:
    u = ctypes.windll.user32
    k = ctypes.windll.kernel32
    wins = api.find_windows("剪映专业版")
    if not wins:
        raise GuiError("找不到剪映专业版窗口。")
    target, best_area = wins[0], -1
    for h in wins:
        r = RECT()
        u.GetWindowRect(ctypes.c_void_p(h), ctypes.byref(r))
        area = (r.right - r.left) * (r.bottom - r.top)
        if area > best_area:
            best_area, target = area, h
    fg = u.GetForegroundWindow()
    cur = k.GetCurrentThreadId()
    fgt = u.GetWindowThreadProcessId(ctypes.c_void_p(fg), None)
    tgt = u.GetWindowThreadProcessId(ctypes.c_void_p(target), None)
    u.AttachThreadInput(cur, fgt, True)
    u.AttachThreadInput(cur, tgt, True)
    u.ShowWindow(ctypes.c_void_p(target), 3)
    u.BringWindowToTop(ctypes.c_void_p(target))
    u.SetForegroundWindow(ctypes.c_void_p(target))
    u.AttachThreadInput(cur, tgt, False)
    u.AttachThreadInput(cur, fgt, False)
    time.sleep(_wait('open_first_card') if _enabled('open_first_card') else 0)


def _close_jianying(status) -> None:
    status("关闭剪映（避免克隆登记被内存索引覆盖）…")
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                    "Get-Process -Name JianyingPro -EA SilentlyContinue | "
                    "ForEach-Object { try { $_.CloseMainWindow() } catch {} }; "
                    "Start-Sleep 4; "
                    "if (Get-Process -Name JianyingPro -EA SilentlyContinue) "
                    "{ taskkill /IM JianyingPro.exe /T /F | Out-Null }; Start-Sleep 2"],
                   check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    status("剪映已关闭")


def _start_jianying(api: User32, status) -> None:
    status("启动剪映…")
    exe = _find_jianying_exe()
    if exe is None:
        raise GuiError("找不到剪映可执行文件（D:\\JianyingPro 下无 JianyingPro.exe）。")
    subprocess.Popen([exe])
    for _ in range(30):
        time.sleep(2)
        if api.find_windows("剪映专业版"):
            break
    else:
        raise GuiError("剪映启动超时，窗口未出现。")
    time.sleep(3)
    _force_fg(api)
    status(f"剪映已前台：{api.foreground_title()!r}")


def _shot(api: User32, name: str) -> Path:
    p = BASE / name
    api.screenshot(p)
    return p


def _runs_at(im, y: int, x0: int = 200, x1: int = 2560):
    runs, s = [], None
    for x in range(x0, x1):
        r, g, b = im.getpixel((x, y))
        on = (r > 70 or g > 70 or b > 70)
        if on and s is None:
            s = x
        if not on and s is not None:
            if x - s > 30:
                runs.append((s, x - 1))
            s = None
    return runs


def _cover_runs(api: User32, name: str):
    from PIL import Image
    p = _shot(api, name)
    im = Image.open(p).convert("RGB")
    cover = [r for r in _runs_at(im, COVER_Y) if r[0] >= 260]
    music = _runs_at(im, 1290)
    return p, cover, music


def _cyan_runs(im, y0: int = 0, y1: int = 1600):
    out = []
    for y in range(y0, y1, 4):
        s = None
        for x in range(0, 2560):
            r, g, b = im.getpixel((x, y))
            on = (r < 90 and g > 140 and b > 160)
            if on and s is None:
                s = x
            if not on and s is not None:
                if x - s >= 50:
                    out.append((y, s, x - 1))
                s = None
    return out


def _token_of(source: Path) -> str:
    """Short OCR-friendly token of the source file, e.g. IMG_2981 -> 2981,
    IMG_2983_1 -> 2983 (longest digit run, not a trailing _1 suffix)."""
    stem = source.stem
    runs = re.findall(r"\d{3,}", stem)
    if runs:
        return max(runs, key=len)
    return stem


def step1_clone_and_open(api: User32, draft_root: Path, template: str, status):
    if not _step(1, status):
        return draft_root / template, template
    if _enabled('close_jianying'):
        _close_jianying(status)
    else:
        status("跳过：关闭剪映")
    dest, name = clone_draft(draft_root, template, status)
    time.sleep(_wait('clone_draft'))
    status(f"已克隆副本：{name}")
    if _enabled('start_jianying'):
        _start_jianying(api, status)
    else:
        status("跳过：启动剪映")
    try:
        page = api.detect_page(BASE / "m3-page.png", timeout=10)
    except Exception:
        page = "?"
    status(f"当前页面：{page}")
    if page != "EDITOR":
        # The clone is stamped with the newest modification time (see
        # semi_auto.clone_draft), and the home page lists drafts newest-first,
        # so the clone is always the first card -- no OCR needed. Double-click
        # its thumbnail (first grid slot, calibrated on 2560x1600 maximized).
        cx, cy = 430, 950
        status(f"双击第一张草稿卡片（最新修改时间即副本） {(cx, cy)}")
        if _enabled('open_first_card'):
            api.click((cx, cy), double=True)
            time.sleep(_wait('open_first_card'))
        else:
            status("跳过：打开第一张草稿卡")
        page = api.detect_page(BASE / "m3-editor.png", timeout=60)
        if page != "EDITOR":
            raise GuiError("副本草稿未打开进入编辑器。")
    status("步骤1完成：副本已打开")
    return dest, name


def step2_import(api: User32, source: Path, token: str, status) -> None:
    if not _step(2, status):
        return
    # No locking and no clearing: the template ships with FX/text tracks
    # locked and an empty cover track. Just import and drag in.
    status("封面轨模板为空，跳过清轨/锁轨，直接导入并复制")
    # Import the raw source file.
    if _enabled('import_media'):
        api.click((240, 155))
        time.sleep(_wait('import_media'))
    else:
        status('跳过：导入素材并等待对话框')
    try:
        api.wait_title("请选择媒体资源", 8)
    except Exception:
        pass  # dialog variants have different titles; coords below still work
    api.click(COORDS["file_name"])
    api.paste(str(source))
    time.sleep(0.5)
    api.click(COORDS["file_open"])
    time.sleep(_wait('open_file'))
    # Drag the imported thumbnail to the cover-track start.
    p = _shot(api, "m3-imported.png")
    rows = api.ocr_lines(p, "ocr.ps1")
    imp = [(t, x, y) for t, x, y in rows if token in t and y < 950]
    if imp:
        _, mx, my = imp[0]
        drag_from = (mx, max(120, my - 70))
    else:
        # First imported thumbnail: label at ~(200-310, 365), thumbnail
        # centre above it. (440,293) missed it and dragged empty panel.
        drag_from = (250, 300)
    status(f"拖入素材 {drag_from} -> (320,{COVER_LABEL_Y})")
    api.drag(drag_from, (320, COVER_LABEL_Y))
    time.sleep(_wait('drag_to_cover'))
    _, cover, _ = _cover_runs(api, "m3-dragged.png")
    status(f"拖入后封面段：{cover}")
    if not cover:
        raise GuiError("素材未拖到封面轨，停在素材面板。")
    status("步骤2完成：素材已导入并拖入封面轨起点")


def _read_playhead_seconds(api: User32, status) -> float | None:
    p = _shot(api, "m3-seek-read.png")
    rows = api.ocr_lines(p, "ocr_region.ps1")
    texts = []
    for t, x, y in rows:
        if 780 < y < 830 and 900 < x < 1350:
            norm = (t.replace("：", ":").replace("℃", ":").replace("佣", "00:")
                    .replace(" ", ""))
            while "::" in norm:
                norm = norm.replace("::", ":")
            texts.append(norm)
    for norm in texts:
        m = re.search(r"(\d{1,2}):(\d{2}):(\d{2})(?::(\d{2}))?", norm)
        if m:
            hh, mm, ss = int(m.group(1)), int(m.group(2)), int(m.group(3))
            secs = hh * 3600 + mm * 60 + ss
            if m.group(4):
                secs += int(m.group(4)) / 30.0
            status(f"播放头时间码 {norm} -> {secs:.2f}s")
            return secs
    status(f"时间码未读出: {texts}")
    return None


def _seek_ruler_seconds(api: User32, target_seconds: float, guess_x: int,
                        status, ruler_y: int = 910) -> int:
    """Click the ruler once at the precomputed target x, then verify.

    Previous feedback loop clicked 27s -> 30s -> 29s while calibrating and
    could return a 29s split point, cutting one clip short. The x is already
    computed from segment pitch (65 px/s here), so click it once. Only a
    small correction is allowed, and it is accepted only if a fresh read
    confirms the playhead is within tolerance of the target.
    """
    x = int(guess_x)
    api.click((x, ruler_y))
    time.sleep(0.8)
    cur = _read_playhead_seconds(api, status)
    plausible = cur is not None and 0 <= cur <= max(target_seconds * 1.25, target_seconds + 10)
    if plausible and abs(target_seconds - cur) <= 0.15:
        status(f"标定完成：一次命中 x={x} t={cur:.2f}s")
        return x
    # One bounded correction only. Estimate px/s from where the first click
    # landed, but never jump far away from the precomputed x.
    if plausible:
        px_per_sec = max(10.0, (x - 270) / max(cur, 0.1))
        corrected = int(round(x + (target_seconds - cur) * px_per_sec))
        corrected = max(x - 120, min(x + 120, corrected))
    else:
        status(f"首次时间码不可信 cur={cur}，微小右移试探")
        corrected = min(x + 20, 2500)
    api.click((corrected, ruler_y))
    time.sleep(0.8)
    cur2 = _read_playhead_seconds(api, status)
    ok2 = cur2 is not None and 0 <= cur2 <= max(target_seconds * 1.25, target_seconds + 10)
    if ok2 and abs(target_seconds - cur2) <= 0.25:
        status(f"标定完成：微调命中 x={corrected} t={cur2:.2f}s")
        return corrected
    err2 = abs(target_seconds - cur2) if ok2 else float("inf")
    err1 = abs(target_seconds - cur) if plausible else float("inf")
    if err2 < err1:
        status(f"标定结束：微调更接近目标 x={corrected} t={cur2}s")
        return corrected
    status(f"标定结束：保持首次估算 x={x}（t={cur}s, 微调t={cur2}s）")
    return x


def _probe_duration(source: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "default=noprint_wrappers=1:nokey=1", str(source)],
                         capture_output=True, text=True)
    try:
        return float((out.stdout or "0").strip())
    except ValueError:
        return 0.0


def step3_fill(api: User32, token: str, status, source: Path = None,
               template_seconds: float = 30.0) -> None:
    if not _step(3, status):
        return
    import math
    p, cover, music = _cover_runs(api, "m3-fill-before.png")
    template_end = music[-1][1] if music else 2050
    if not cover:
        raise GuiError("封面轨没有第一段，无法磁吸粘贴。")
    # Duration-driven count: clips_needed = ceil(template / clip).
    # e.g. ~4s clip -> 8 clips (drag 1 + paste 7, overshoots, must trim);
    #      ~3s clip -> 10 clips (lands exactly, no trim).
    clip_seconds = _probe_duration(source) if source else 0.0
    if clip_seconds > 0 and template_seconds > 0:
        clips_needed = max(1, math.ceil(template_seconds / clip_seconds))
        pastes_needed = clips_needed - 1
        status(f"时长初算：模板~{template_seconds:.2f}s / 片段~{clip_seconds:.2f}s "
               f"= {clips_needed}段，拖入1段+粘贴{pastes_needed}次 (ffprobe按帧取整有误差，后续OCR校正)")
    else:
        pastes_needed = None
        status(f"时长计算不可用（片段={clip_seconds}s 模板={template_seconds}s），改像素量测粘贴")
    # Estimate the ~30s split x directly from the first clip's pixel width so
    # the trim never needs a wasteful first jump to ~26-27s: the ruler seek
    # then starts at the 30s tick and only does feedback fine-tuning.
    seek_target = float(round(template_seconds)) if template_seconds else 30.0
    clip_w = cover[0][1] - cover[0][0] + 1
    if clip_seconds > 0:
        px_per_sec = clip_w / clip_seconds
        guess_30 = int(round(cover[0][0] + px_per_sec * seek_target))
    else:
        px_per_sec = None
        guess_30 = template_end
    fill_end = guess_30  # pixel reference for "filled / overshoot" decisions
    status(f"30s切点估算 x={guess_30} (片段宽={clip_w}px px/s={px_per_sec})")
    rows = api.ocr_lines(p, "ocr.ps1")
    hits = [(t, x, y) for t, x, y in rows if token in t and 1100 < y < 1300]
    cx = hits[0][1] + 40 if hits else (cover[0][0] + cover[0][1]) // 2
    api.click((cx, COVER_LABEL_Y))
    time.sleep(_wait('copy_first_clip'))
    if _enabled('copy_first_clip'):
        api.key("C", ctrl=True)
        time.sleep(_wait('copy_first_clip'))
    else:
        status('跳过：复制首段')
    # REQUIRED: move the playhead to the track end before pasting. Without
    # this, Ctrl+V pastes at the current playhead position (track start /
    # the just-clicked clip), so every paste stacks at the same spot instead
    # of appending via magnetic snap. This was verified in earlier runs:
    # END once + pastes appended correctly; removing END broke it.
    api.key("END")
    time.sleep(0.7)
    cover_end = cover[-1][1]
    pastes = 0
    # NOTE: the dragged first clip measures wider (~268px) than pasted clips
    # (~243px pitch), so guess_30 from it overshoots. Recompute the pitch
    # (start-to-start) after the first paste and recalibrate guess_30.
    def _recalibrate(cover_now):
        nonlocal fill_end, guess_30, px_per_sec
        if len(cover_now) >= 2 and clip_seconds > 0:
            starts = [r[0] for r in cover_now]
            pitches = [starts[i + 1] - starts[i] for i in range(len(starts) - 1)]
            pitches.sort()
            pitch = pitches[len(pitches) // 2]
            if pitch > 0:
                px_per_sec = pitch / clip_seconds
                guess_30 = int(round(cover_now[0][0] + px_per_sec * seek_target))
                fill_end = guess_30
                status(f"段距重标定 pitch={pitch}px px/s={px_per_sec:.1f} 30s估算x={guess_30}")
    timeline_seconds = None
    if pastes_needed is not None:
        while pastes < pastes_needed:
            _check_abort(status)
            api.key("END")
            time.sleep(0.4)
            if _enabled('paste_clip'):
                api.key("V", ctrl=True)
                time.sleep(_wait('paste_clip'))
            else:
                status('跳过：粘贴片段')
            pastes += 1
            _, cover, _ = _cover_runs(api, f"m3-fill-{pastes}.png")
            cover_end = cover[-1][1] if cover else 0
            if pastes == 1:
                _recalibrate(cover)
            # ffprobe can under-report 29.97fps media relative to Jianying's
            # frame-quantized timeline. Read the actual END timecode after
            # each paste and stop as soon as the timeline reaches 30s, so we
            # never perform the extra paste that would follow a 29.7s result.
            api.key("END")
            time.sleep(0.25)
            current = _read_playhead_seconds(api, status)
            plausible = current is not None and current <= template_seconds * 1.5
            if plausible:
                timeline_seconds = current
                status(f"时间轴校验：粘贴{pastes}次后结尾={current:.2f}s / 目标{template_seconds:.2f}s")
                if current >= template_seconds - 0.05:
                    status(f"时间轴已到目标，提前停止粘贴（少粘{pastes_needed - pastes}次）")
                    break
            status(f"粘贴 {pastes}/{pastes_needed}: cover_end={cover_end} 30s估算x={fill_end} 段数={len(cover)}")
    # Duration is authoritative: paste EXACTLY pastes_needed times and never
    # paste more based on pixel/segment measurements. Screenshot counts lag
    # behind rendering (a frame can still show the previous paste count),
    # which previously caused a spurious extra paste. Measurements below are
    # logging only.
    if pastes_needed is not None:
        time.sleep(_wait('fill_settle'))
        _, cover, _ = _cover_runs(api, "m3-fill-final.png")
        cover_end = cover[-1][1] if cover else cover_end
        tail_note = f" 结尾时间码={timeline_seconds:.2f}s" if timeline_seconds is not None else ""
        status(f"按时长粘贴完成：共{pastes}次（上限{pastes_needed}次）"
               f" 量测段数={len(cover)}（估算{clips_needed}段） cover_end={cover_end}{tail_note}")
    else:
        # No duration available: fall back to pixel-based pasting.
        while cover_end < fill_end - 8 and pastes < 40:
            _check_abort(status)
            if _enabled('paste_clip'):
                api.key("V", ctrl=True)
                time.sleep(_wait('paste_clip'))
            else:
                status('跳过：补粘贴片段')
            pastes += 1
            _, cover, _ = _cover_runs(api, f"m3-fill-extra-{pastes}.png")
            cover_end = cover[-1][1] if cover else 0
            status(f"补粘贴 {pastes}: cover_end={cover_end} 30s估算x={fill_end}")
        if cover_end < fill_end - 8:
            raise GuiError(f"粘贴后仍未铺满：cover_end={cover_end} 30s估算x={fill_end}。")
    # Trim decision by DURATION (authoritative), not by pixel comparison:
    # total = clips_needed * clip_seconds; trim iff total overshoots the
    # template by more than 0.35s. (Pixel-based "looks level, skip trim"
    # previously swallowed the trim step entirely.)
    if pastes_needed is not None and clip_seconds > 0:
        total_seconds = clips_needed * clip_seconds
        need_trim = total_seconds > template_seconds + 0.35
        status(f"时长判定截取：{clips_needed}段×{clip_seconds:.3f}s={total_seconds:.2f}s "
               f"vs 模板{template_seconds:.2f}s -> {'需要截取' if need_trim else '齐平不截取'}")
    else:
        need_trim = True
    if _enabled('seek_target'):
        seek_x = _seek_ruler_seconds(api, seek_target, guess_30, status)
    else:
        status('跳过：标尺时间码定位，使用估算像素点')
        seek_x = int(round(guess_30))
    if not need_trim:
        status(f"终点齐平（cover_end={cover_end} 30s切点x={seek_x}），按时长判定不截取")
        status("步骤3完成：磁吸铺满，齐平不截取")
        return
    # Hard guard (2026-12-16 incident): an OCR-misread timecode once drove
    # seek_x to x=280 (track start), so Ctrl+B split at the head and the
    # "right segment" delete removed a middle clip -- 7 clips instead of 8,
    # cover track ending ~3.4s short. The split point must lie inside the
    # filled cover, in its tail region, near the pixel-estimated 30s point.
    cover_start = cover[0][0] if cover else 270
    if not (cover_start + 200 < seek_x < cover_end - 5) or abs(seek_x - guess_30) > 300:
        status(f"警告：标定切分点不可信 seek_x={seek_x} guess_30={guess_30} "
               f"cover=[{cover_start},{cover_end}]，回退到估算点重新标定")
        if _enabled('seek_target'):
            seek_x = _seek_ruler_seconds(api, seek_target, guess_30, status)
        else:
            seek_x = int(round(guess_30))
        if not (cover_start + 200 < seek_x < cover_end - 5) or abs(seek_x - guess_30) > 300:
            seek_x = max(cover_start + 201, min(guess_30, cover_end - 6))
            status(f"再次标定仍不可信，最终回退估算切分点 x={seek_x}")
    status(f"终点超出（cover_end={cover_end} > 30s切点x={seek_x}），Ctrl+B切尾")
    if _enabled('split_clip'):
        api.key("B", ctrl=True)
        time.sleep(_wait('split_clip'))
    else:
        status('跳过：Ctrl+B切分')
    # Delete only the RIGHT segment: click just right of the split point.
    del_x = min(seek_x + 40, cover_end - 10)
    status(f"点击切分点右侧尾段 {(del_x, COVER_Y)} 删除")
    if _enabled('select_tail'):
        api.click((del_x, COVER_Y))
        time.sleep(_wait('select_tail'))
    else:
        status('跳过：选中右侧尾段')
    if _enabled('delete_tail'):
        api.key("DELETE")
        time.sleep(_wait('delete_tail'))
    else:
        status('跳过：删除尾段')
    _, cover, music = _cover_runs(api, "m3-trimmed.png")
    new_end = cover[-1][1] if cover else 0
    # Validate against the calibrated split x (the ruler's 30s tick), NOT the
    # music-track pixel end: the music run at y=1290 includes padding beyond
    # the real template end, so the split x is the ground truth (feedback
    # calibrated to timecode 00:00:30:00).
    status(f"切尾后封面={cover} 封面终点={new_end} 切分点x={seek_x} 轨道像素终点={template_end}")
    if abs(new_end - seek_x) > 20:
        # Pixel runs at y=1250 can fragment (thumbnails/gaps), so a mismatch
        # here is not proof the trim failed; the split itself was calibrated
        # by timecode feedback. Warn and continue to transition/export.
        status(f"警告：切尾终点与30s切分点像素偏差 {new_end} vs {seek_x}（量测可能碎片化），继续后续步骤")
    status("步骤3完成：磁吸铺满并切齐到模板终点")


def step4_transition(api: User32, transition: str, status,
                     search_wait: float = 3.0) -> None:
    if not _step(4, status):
        return
    from PIL import Image
    if _enabled('open_transition'):
        api.click((417, 102))  # 转场 panel
        time.sleep(_wait('open_transition'))
    else:
        status('跳过：打开转场面板')
    if _enabled('transition_search'):
        api.click((450, 155))  # search box
        time.sleep(_wait('transition_search'))
        api.paste(transition)
        time.sleep(_wait('transition_search'))
        api.key("ENTER")
        time.sleep(_wait('transition_results'))
    else:
        status('跳过：转场搜索')  # results need ~3s to load
    p = _shot(api, "m3-trans-panel.png")
    im = Image.open(p).convert("RGB")
    # First result card: first wide bright run on the thumbnail row.
    runs, s, y = [], None, 290
    for x in range(150, 1000):
        r, g, b = im.getpixel((x, y))
        on = (r > 80 or g > 80 or b > 80)
        if on and s is None:
            s = x
        if not on and s is not None:
            if x - s > 40:
                runs.append((s, x - 1))
            s = None
    first_card = ((runs[0][0] + runs[0][1]) // 2, 290) if runs else (255, 290)
    clip_runs = [r for r in _runs_at(im, COVER_Y) if r[0] >= 260]
    seam_x = clip_runs[0][1] + 2 if clip_runs else 485
    status(f"拖转场 {first_card} -> 第一接缝 {(seam_x, COVER_Y)}")
    api.drag(first_card, (seam_x, COVER_Y))
    time.sleep(_wait('drag_transition'))
    p = _shot(api, "m3-trans-dragged.png")
    im = Image.open(p).convert("RGB")
    # Confirm the repeat-frame dialog if present (wide cyan button, dialog zone).
    best = None
    for yy in range(450, 900, 4):
        rs = None
        for x in range(1000, 2560):
            r, g, b = im.getpixel((x, yy))
            on = (r < 90 and g > 140 and b > 160)
            if on and rs is None:
                rs = x
            if not on and rs is not None:
                w = x - rs
                if w >= 60 and (best is None or w > best[2]):
                    best = (rs, yy, w)
                rs = None
    if best:
        cx = best[0] + best[2] // 2
        if _enabled('confirm_dialog'):
            api.click((cx, best[1]))
            time.sleep(_wait('confirm_dialog'))
        else:
            status('跳过：确认重复帧提示')
        status(f"确认重复帧提示 {(cx, best[1])}")
    # Select the seam's transition, then 应用全部.
    if _enabled('select_seam'):
        api.click((seam_x, 1210))
        time.sleep(_wait('select_seam'))
    else:
        status('跳过：选中接缝转场')
    p = _shot(api, "m3-seam-selected.png")
    im = Image.open(p).convert("RGB")
    crop = im.crop((2000, 650, 2560, 1150))
    crop = crop.resize((crop.width * 2, crop.height * 2))
    cp = BASE / "m3-apply-crop.png"
    crop.save(cp)
    rows = api.ocr_lines(cp, "ocr_region.ps1")
    hit = [r for r in rows if "应用全部" in r[0]]
    if hit:
        _, cx2, cy2 = hit[0]
        bx, by = 2000 + cx2 // 2, 650 + cy2 // 2
    else:
        bx, by = 2474, 809  # calibrated fallback
    status(f"点击应用全部 {(bx, by)}")
    if _enabled('apply_all'):
        api.click((bx, by))
        time.sleep(_wait('apply_all'))
    else:
        status('跳过：应用全部')
    _shot(api, "m3-applied.png")
    status("步骤4完成：转场已应用到全部接缝")


def step5_export(api: User32, output_dir: Path, status,
                 export_wait: float = 15.0) -> Path:
    if not _step(5, status):
        return None
    from PIL import Image
    _force_fg(api)
    output_dir = Path(output_dir)
    baseline = {p for p in output_dir.glob("*.mp4")} if output_dir.exists() else set()
    if _enabled('open_export'):
        api.click(COORDS["export_button"])
        time.sleep(_wait('open_export'))
    else:
        status('跳过：打开导出对话框')
    p = _shot(api, "m3-exp-dialog.png")
    im = Image.open(p).convert("RGB")
    runs = [r for r in _cyan_runs(im) if r[0] > 1000]
    if runs:
        y, s, e = runs[len(runs) // 2]
        cx, cy = (s + e) // 2, y
    else:
        cx, cy = COORDS["export_confirm"]
    status(f"点击导出确认 {(cx, cy)}")
    if _enabled('confirm_export'):
        api.click((cx, cy))
        time.sleep(_wait('confirm_export'))
    else:
        status('跳过：确认导出')
    start = time.time()
    close_xy = None
    while time.time() - start < max(export_wait, 3):
        _check_abort(status)
        time.sleep(_wait('export_poll'))
        p = _shot(api, "m3-exp-wait.png")
        rows = api.ocr_lines(p, "ocr_region.ps1")
        hits = [r for r in rows if "关闭" in r[0]]
        status(f"导出等待 {int(time.time()-start)}s: {[h[0] for h in hits]}")
        if hits:
            close_xy = (hits[0][1], hits[0][2])
            break
    if close_xy is None:
        close_xy = (1683, 1149)  # calibrated 关闭 button on the completion dialog
    status(f"点击关闭 {close_xy}")
    if _enabled('close_export'):
        api.click(close_xy)
        time.sleep(_wait('close_export'))
    else:
        status('跳过：关闭导出完成对话框')
    # Return to the home page via the top-left menu.
    _force_fg(api)
    try:
        page = api.detect_page(BASE / "m3-page2.png", timeout=8)
    except Exception:
        page = "?"
    if page != "HOME":
        if _enabled('return_home'):
            api.click(COORDS["menu"])
            time.sleep(_wait('return_home'))
            api.click(COORDS["return_home"])
            time.sleep(_wait('return_home'))
        else:
            status('跳过：返回首页')
        try:
            page = api.detect_page(BASE / "m3-home.png", timeout=10)
        except Exception:
            page = "?"
    status(f"导出后页面：{page}")
    # Poll the output folder until the new MP4 size is stable for >=4s.
    deadline = time.time() + 600
    stable: dict[Path, tuple[int, float]] = {}
    while time.time() < deadline:
        _check_abort(status)
        for f in (output_dir.glob("*.mp4") if output_dir.exists() else []):
            if f in baseline:
                continue
            try:
                size = f.stat().st_size
            except OSError:
                continue
            prev = stable.get(f)
            # stable[f] holds (size, first_seen_at_this_size). It must NOT be
            # refreshed every poll, or the >=4s check can never pass once the
            # file stops growing and the loop spins until timeout.
            if prev and prev[0] == size and time.time() - prev[1] >= 4:
                status(f"导出完成：{f.name} ({size} bytes)")
                status("步骤5完成")
                return f
            if not prev or prev[0] != size:
                stable[f] = (size, time.time())
        time.sleep(1)
    raise GuiError(f"等待导出文件超时（{output_dir}）。请检查剪映导出进度。")


def run_m3(source, draft_root, template, output_dir=None, save_mode="video",
           status=print, transition: str = "柔雅衔接", export_wait: float = 15.0,
           search_wait: float = 3.0, timing_data: dict | None = None,
           start_step: int = 1, abort_event=None):
    global TIMING, ABORT, START_STEP
    TIMING = Timing(timing_data or load_config())
    ABORT = abort_event
    START_STEP = max(1, min(5, int(start_step)))
    _check_abort(status)
    source = Path(source).resolve()
    draft_root = Path(draft_root).resolve()
    if not source.is_file():
        raise GuiError(f"素材文件不存在：{source}")
    if not (draft_root / template).is_dir():
        raise GuiError(f"模板草稿不存在：{draft_root / template}")
    token = _token_of(source)
    api = User32()
    # Step 1 closes and restarts Jianying, so don't require it in the
    # foreground here; only verify the calibrated screen size.
    w = api.api.GetSystemMetrics(0)
    h = api.api.GetSystemMetrics(1)
    if (w, h) != (2560, 1600):
        raise GuiError(f"屏幕分辨率不匹配：当前 {w}x{h}，需要 2560x1600。")
    if api.find_windows("剪映专业版"):
        _force_fg(api)
    dest, _name = step1_clone_and_open(api, draft_root, template, status)
    _force_fg(api)
    try:
        from semi_auto import template_duration as _tpl_dur
        template_seconds = _tpl_dur(draft_root, template) / 1_000_000
    except Exception:
        template_seconds = 30.0
    status(f"模板时长 ~{template_seconds:.2f}s")
    step2_import(api, source, token, status)
    step3_fill(api, token, status, source=source, template_seconds=template_seconds)
    step4_transition(api, transition, status, search_wait=search_wait)
    if save_mode == "draft":
        status(f"已保存为草稿（未导出）：{dest}")
        return dest
    if output_dir is None:
        output_dir = Path.home() / "Videos"
    return step5_export(api, Path(output_dir), status, export_wait=export_wait)


def main() -> None:
    ap = argparse.ArgumentParser(description="M3 模板替换（自动操作剪映）")
    ap.add_argument("--source", required=True, help="新视频文件（原始文件，不要预生成循环片）")
    ap.add_argument("--template", default="12.14模版")
    ap.add_argument("--draft-root", default=r"D:\JianyingPro Drafts")
    ap.add_argument("--output", default=str(Path.home() / "Videos"), help="导出 MP4 文件夹")
    ap.add_argument("--export-wait", type=float, default=15.0, help="点导出确认后等待秒数（默认15）")
    ap.add_argument("--search-wait", type=float, default=3.0, help="转场搜索回车后等待秒数（默认3）")
    ap.add_argument("--transition", default="柔雅衔接")
    ap.add_argument("--draft-only", action="store_true", help="只做到第4步，不导出")
    args = ap.parse_args()

    def status(m):
        print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)

    result = run_m3(args.source, args.draft_root, args.template,
                    output_dir=args.output,
                    save_mode="draft" if args.draft_only else "video",
                    status=status, transition=args.transition,
                    export_wait=args.export_wait, search_wait=args.search_wait)
    status(f"M3_DONE result={result}")


if __name__ == "__main__":
    main()
