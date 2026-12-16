"""M3 template replacement entry point (GUI + engine).

The actual calibrated 5-step workflow lives in template_m3.py:
clone -> lock/clear/import -> magnetic fill+trim -> transition apply-all ->
export and return home. This module only adapts it to the engine.JobError
interface used by app.pyw / engine.process.
"""
from __future__ import annotations

from pathlib import Path

from engine import JobError
from gui_automation import GuiError


def run_template(source, draft_root, template, save_mode, output, status,
                 timing_data=None, start_step=1, abort_event=None):
    source = Path(source).resolve()
    draft_root = Path(draft_root).resolve()
    if not source.is_file():
        raise JobError("请选择有效的视频文件。")
    if not draft_root.is_dir():
        raise JobError("请选择有效的剪映草稿目录。")
    if not (draft_root / template).is_dir():
        raise JobError(f"草稿目录中没有名为「{template}」的模板。")
    export_dir = None
    if save_mode == "video":
        export_dir = Path(output).resolve()
        if not export_dir.is_dir():
            raise JobError("请选择已有的导出文件夹。")
    try:
        from template_m3 import run_m3
        return run_m3(source, draft_root, template, output_dir=export_dir,
                      save_mode=save_mode, status=status, timing_data=timing_data,
                      start_step=start_step, abort_event=abort_event)
    except GuiError as exc:
        raise JobError(str(exc)) from exc
    except JobError:
        raise
    except Exception as exc:  # keep the GUI alive on unexpected failures
        raise JobError(f"自动操作失败。{exc}") from exc
