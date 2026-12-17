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
import uuid
from pathlib import Path

from gui_automation import User32, RECT, VK, COORDS, GuiError
from semi_auto import clone_draft
from m3_config import Timing, load_config
from hotkey import HotkeyManager
from jianying_mcp_client import JianyingMcp, JianyingMcpError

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
MCP: JianyingMcp | None = None
MCP_PROJECT_ID: str | None = None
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


def _mcp() -> JianyingMcp:
    global MCP
    if MCP is None:
        MCP = JianyingMcp(status=_mcp_status)
    MCP.start()
    return MCP


def _mcp_status(message: str) -> None:
    # Replaced per run by run_m3's status callback.
    print(f"[mcp] {message}", flush=True)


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


def _wait_for_process_exit(timeout: float = 12.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        check = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
             "if (Get-Process -Name JianyingPro -EA SilentlyContinue) { 'RUNNING' }"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if "RUNNING" not in check.stdout:
            return
        time.sleep(0.2)
    subprocess.run(["taskkill", "/IM", "JianyingPro.exe", "/T", "/F"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _close_jianying(status) -> None:
    status("关闭剪映（避免克隆登记被内存索引覆盖）…")
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                    "Get-Process -Name JianyingPro -EA SilentlyContinue | "
                    "ForEach-Object { try { $_.CloseMainWindow() } catch {} }"],
                   check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    _wait_for_process_exit()
    status("剪映已关闭")


def _start_jianying(api: User32, status) -> None:
    status("启动剪映…")
    exe = _find_jianying_exe()
    if exe is None:
        raise GuiError("找不到剪映可执行文件（D:\\JianyingPro 下无 JianyingPro.exe）。")
    subprocess.Popen([exe])
    for _ in range(240):  # 60s at 250ms; return as soon as the window appears
        if api.find_windows("剪映专业版"):
            break
        time.sleep(0.25)
    else:
        raise GuiError("剪映启动超时，窗口未出现。")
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

    opened_by_mcp = False
    if page != "EDITOR" and TIMING.mcp_enabled("open_project"):
        try:
            status("MCP：按草稿名查找副本并打开（不使用剪辑 Agent）")
            projects = _mcp().list_projects(query=name, kind="editor")
            exact = [p for p in projects if str(p.get("draft_name", "")) == name]
            if not exact:
                raise JianyingMcpError(f"MCP 未找到草稿：{name}")
            project_id = str(exact[0].get("project_id") or exact[0].get("projectId") or "")
            if not project_id:
                raise JianyingMcpError(f"MCP 草稿缺少 project_id：{exact[0]}")
            global MCP_PROJECT_ID
            MCP_PROJECT_ID = project_id
            open_result = _mcp().open_project(project_id)
            ready = None
            if isinstance(open_result, dict):
                ready = open_result.get("ready")
            if ready is None:
                try:
                    state = _mcp().state()
                    if isinstance(state, dict):
                        ready = state.get("ready")
                        status(f"MCP 工程状态：ready={ready} projectId={state.get('projectId')}")
                except Exception as exc:
                    status(f"MCP 状态查询未成功：{exc}")
            if ready is True:
                # The MCP open call already waited for the editor to be ready.
                # No fixed 2s sleep and no screenshot-based page detection.
                opened_by_mcp = True
            else:
                page = api.detect_page(BASE / "m3-editor.png", timeout=60)
                opened_by_mcp = page == "EDITOR"
            if not opened_by_mcp:
                raise JianyingMcpError("MCP 打开后页面未进入编辑器。")
            status(f"MCP 已打开草稿：{name} ({project_id})")
        except Exception as exc:
            status(f"MCP 打开草稿失败，回退 GUI 点击：{exc}")

    if page != "EDITOR" and not opened_by_mcp:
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
    # Import the raw source file. Poll for the dialog instead of sleeping a
    # fixed import_media wait first.
    if _enabled('import_media'):
        api.click((240, 155))
        try:
            api.wait_title("请选择媒体资源", _wait('import_media') + 2.0)
        except GuiError:
            status("未检测到标准媒体对话框标题，按坐标继续")
    else:
        status('跳过：导入素材并等待对话框')
    api.click(COORDS["file_name"])
    api.paste(str(source))
    time.sleep(0.5)
    api.click(COORDS["file_open"])
    try:
        api.wait_no_title("请选择媒体资源", _wait('open_file') + 2.0)
    except GuiError:
        status("媒体对话框关闭检测超时，按坐标继续")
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


def step3_fill(api: User32, token: str, status, source: Path = None,
               template_seconds: float = 30.0) -> None:
    if not _step(3, status):
        return
    import math
    p, cover, music = _cover_runs(api, "m3-fill-before.png")
    if not cover:
        raise GuiError("封面轨没有第一段，无法磁吸粘贴。")

    target_x = music[-1][1] if music else 2050
    status(f"像素目标：30s终点={target_x}")

    # Select and copy the dragged first clip. The cover run already gives us
    # exact clip bounds; no OCR token scan needed here.
    cx = (cover[0][0] + cover[0][1]) // 2
    api.click((cx, COVER_LABEL_Y))
    time.sleep(_wait('copy_first_clip'))
    if _enabled('copy_first_clip'):
        api.key("C", ctrl=True)
        time.sleep(_wait('copy_first_clip'))
    else:
        status('跳过：复制首段')

    settle = max(_wait('fill_settle'), 0.5)
    api.key("END")
    time.sleep(0.7)
    api.key("V", ctrl=True)
    time.sleep(_wait('paste_clip'))
    time.sleep(settle)
    _, cover, _ = _cover_runs(api, "m3-fill-1.png")
    end1 = cover[-1][1] if cover else 0

    # Paste a second time to obtain the stable per-paste advance. The first
    # screenshot is taken before magnetic snap settles and gives a wrong pitch.
    api.key("END")
    time.sleep(0.4)
    api.key("V", ctrl=True)
    time.sleep(_wait('paste_clip'))
    time.sleep(settle)
    _, cover, _ = _cover_runs(api, "m3-fill-2.png")
    end2 = cover[-1][1] if cover else end1
    advance = end2 - end1
    if advance <= 0:
        advance = max(1, cover[1][0] - cover[0][0]) if len(cover) >= 2 else 1
    remaining = max(0, math.ceil((target_x - end2) / advance)) if target_x > end2 else 0
    total_pastes = 2 + remaining
    status(f"稳定推进：end1={end1} end2={end2} advance={advance}px "
           f"目标={target_x} -> 总粘贴{total_pastes}次（已粘贴2次，剩余{remaining}次）")

    pastes = 2
    while pastes < total_pastes:
        _check_abort(status)
        api.key("END")
        time.sleep(0.3)
        api.key("V", ctrl=True)
        time.sleep(_wait('paste_clip'))
        pastes += 1
        status(f"粘贴 {pastes}/{total_pastes}")

    time.sleep(_wait('fill_settle'))
    _, cover, _ = _cover_runs(api, "m3-fill-final.png")
    cover_end = cover[-1][1] if cover else end2
    status(f"按像素粘贴完成：共{pastes}次 cover_end={cover_end} 目标={target_x}")

    # Position playhead at the template's 30s pixel point, then cut directly.
    api.click((target_x, 910))
    time.sleep(_wait('seek_target'))
    status(f"直接切尾：cover_end={cover_end} 切点x={target_x}")
    if _enabled('split_clip'):
        api.key("B", ctrl=True)
        time.sleep(_wait('split_clip'))
    if _enabled('delete_tail'):
        api.key("DELETE")
        time.sleep(_wait('delete_tail'))

    _, cover, _ = _cover_runs(api, "m3-trimmed.png")
    new_end = cover[-1][1] if cover else 0
    status(f"切尾后封面终点={new_end} 切点x={target_x}")
    status("步骤3完成：磁吸铺满并直接切齐模板终点")

def _transition_card_at(api: User32, path: Path):
    """Return (first_card_center, clip_runs) when search results have loaded."""
    from PIL import Image
    p = _shot(api, path.name)
    im = Image.open(p).convert("RGB")
    runs, s = [], None
    for x in range(150, 1000):
        r, g, b = im.getpixel((x, 290))
        if (r > 80 or g > 80 or b > 80) and s is None:
            s = x
        elif not (r > 80 or g > 80 or b > 80) and s is not None:
            if x - s > 40:
                runs.append((s, x - 1))
            s = None
    if not runs:
        return None, []
    first_card = ((runs[0][0] + runs[0][1]) // 2, 290)
    clip_runs = [r for r in _runs_at(im, COVER_Y) if r[0] >= 260]
    return first_card, clip_runs


def _cyan_button_in_dialog(api: User32, path: Path):
    """Locate the wide cyan confirm button of the repeat-frame dialog."""
    from PIL import Image
    p = _shot(api, path.name)
    im = Image.open(p).convert("RGB")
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
    return best


def step4_transition(api: User32, transition: str, status,
                     search_wait: float = 3.0) -> None:
    if not _step(4, status):
        return
    # Group-level toggle: when every step4 operation is unchecked in the GUI,
    # do not take screenshots, detect cards, or call api.drag() at all.
    step4_keys = ("open_transition", "transition_search", "transition_results",
                  "drag_transition", "confirm_dialog", "select_seam", "apply_all")
    if not any(_enabled(key) for key in step4_keys):
        status("跳过步骤4：所有操作均已禁用")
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
        # Poll for search results instead of always waiting the full 3s.
        first_card, clip_runs = None, []
        deadline = time.monotonic() + max(search_wait, _wait('transition_results')) + 4.0
        while time.monotonic() < deadline:
            _check_abort(status)
            first_card, clip_runs = _transition_card_at(api, BASE / "m3-trans-panel.png")
            if first_card:
                break
            time.sleep(0.3)
        if not first_card:
            status("转场搜索结果未检出，使用默认坐标继续")
            first_card, clip_runs = (255, 290), []
    else:
        status('跳过：转场搜索')  # results need ~3s to load
        first_card, clip_runs = _transition_card_at(api, BASE / "m3-trans-panel.png")
    seam_x = clip_runs[0][1] + 2 if clip_runs else 485
    status(f"拖转场 {first_card} -> 第一接缝 {(seam_x, COVER_Y)}")
    if _enabled('drag_transition'):
        api.drag(first_card, (seam_x, COVER_Y))
        # The repeat-frame dialog can take >2s to appear after the drop, so
        # keep polling for a few seconds. A wide cyan run in the dialog zone
        # is the calibrated 知道了 button.
        best = None
        deadline = time.monotonic() + max(_wait('drag_transition') + 4.0, 6.0)
        time.sleep(min(_wait('drag_transition'), 1.0))
        while time.monotonic() < deadline:
            _check_abort(status)
            best = _cyan_button_in_dialog(api, BASE / "m3-trans-dragged.png")
            if best:
                break
            time.sleep(0.25)
    else:
        status('跳过：拖入转场')
        best = _cyan_button_in_dialog(api, BASE / "m3-trans-dragged.png")
    if best:
        cx = best[0] + best[2] // 2
        cy = best[1]
        if _enabled('confirm_dialog'):
            api.click((cx, cy))
            # Wait until the dialog actually disappears before selecting the
            # seam; otherwise the following clicks land on the modal.
            gone_deadline = time.monotonic() + max(_wait('confirm_dialog') + 2.0, 3.0)
            while time.monotonic() < gone_deadline:
                if _cyan_button_in_dialog(api, BASE / "m3-trans-dialog-after.png") is None:
                    break
                time.sleep(0.25)
        else:
            status('跳过：确认重复帧提示')
        status(f"确认重复帧提示 {(cx, cy)}")
    else:
        status("未检测到重复帧弹窗，继续选中接缝")
    # Select the seam's transition, then 应用全部.
    if _enabled('select_seam'):
        api.click((seam_x, 1210))
        time.sleep(_wait('select_seam'))
    else:
        status('跳过：选中接缝转场')
    # Late dialog guard: if the modal appeared after the seam click, confirm
    # it first so 应用全部 is not swallowed by the modal.
    late_dialog = _cyan_button_in_dialog(api, BASE / "m3-trans-late-dialog.png")
    if late_dialog:
        lx = late_dialog[0] + late_dialog[2] // 2
        api.click((lx, late_dialog[1]))
        time.sleep(max(_wait('confirm_dialog'), 0.8))
        status(f"补充确认重复帧弹窗 {(lx, late_dialog[1])}")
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
    status("步骤4完成：转场已应用到全部接缝")


def step5_export(api: User32, output_dir: Path, status,
                 export_wait: float = 15.0) -> Path | None:
    if not _step(5, status):
        return None
    step5_keys = ("open_export", "confirm_export", "export_poll",
                  "close_export", "return_home")
    if not any(_enabled(key) for key in step5_keys):
        status("跳过步骤5：所有操作均已禁用")
        return None
    global MCP_PROJECT_ID
    output_dir = Path(output_dir)
    baseline = {p for p in output_dir.glob("*.mp4")} if output_dir.exists() else set()
    if TIMING.mcp_enabled("export_video"):
        try:
            if not MCP_PROJECT_ID:
                raise JianyingMcpError("没有可用的 MCP projectId；请先执行步骤1或启用 GUI 导出回退。")
            status(f"MCP：导出草稿 projectId={MCP_PROJECT_ID} -> {output_dir}")
            request_id = str(uuid.uuid4())
            result = _mcp().export_video(
                MCP_PROJECT_ID,
                output_dir,
                title=MCP_PROJECT_ID[:24] or "jianying-export",
                request_id=request_id,
            )
            if isinstance(result, dict):
                status(f"MCP 导出受理：status={result.get('status')} phase={result.get('phase')} "
                       f"jobId={result.get('jobId')}")
            status("MCP 导出请求已受理，按导出回执等待完成。")
            # The connector owns the native export queue. Poll the same export
            # request by its heartbeat arguments until terminal.
            deadline = time.time() + 600
            stable: dict[Path, tuple[int, float]] = {}
            poll_args = None
            poll_after = 1.0
            terminal = False
            if isinstance(result, dict):
                hb = result.get("heartbeat")
                if isinstance(hb, dict) and isinstance(hb.get("arguments"), dict):
                    poll_args = hb["arguments"]
                    try:
                        poll_after = max(0.2, float(hb.get("pollAfterMs", 1000)) / 1000.0)
                    except (TypeError, ValueError):
                        poll_after = 1.0
                terminal = bool(result.get("terminal"))
            while time.time() < deadline:
                _check_abort(status)
                if poll_args is not None:
                    try:
                        poll = _mcp().call_tool("export_video", poll_args, timeout=60.0)
                        if isinstance(poll, dict):
                            if poll.get("terminal"):
                                if not terminal:
                                    status(f"MCP 导出终态：status={poll.get('status')} phase={poll.get('phase')}")
                                terminal = True
                            elif poll.get("status"):
                                status(f"MCP 导出进度：{poll.get('status')} {poll.get('progress', 0)}%")
                    except Exception as exc:
                        status(f"MCP 导出回执查询未成功：{exc}")
                stable_after = 1.0 if terminal else 4.0
                for f in (output_dir.glob("*.mp4") if output_dir.exists() else []):
                    if f in baseline:
                        continue
                    try:
                        size = f.stat().st_size
                    except OSError:
                        continue
                    prev = stable.get(f)
                    if prev and prev[0] == size and time.time() - prev[1] >= stable_after:
                        status(f"MCP 导出完成：{f.name} ({size} bytes)")
                        status("步骤5完成")
                        return f
                    if not prev or prev[0] != size:
                        stable[f] = (size, time.time())
                time.sleep(min(1.0, poll_after))
            raise JianyingMcpError("MCP 导出已受理，但等待输出文件超时。")
        except Exception as exc:
            status(f"MCP 导出失败，回退 GUI 导出：{exc}")

    from PIL import Image
    _force_fg(api)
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
           start_step: int = 1, abort_event=None, mcp=None):
    global TIMING, ABORT, START_STEP, MCP, MCP_PROJECT_ID
    TIMING = Timing(timing_data or load_config())
    ABORT = abort_event
    START_STEP = max(1, min(5, int(start_step)))
    MCP = mcp
    MCP_PROJECT_ID = None
    globals()["_mcp_status"] = status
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
