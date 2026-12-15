"""Automate Jianying Pro GUI export for template-replaced drafts."""
from pathlib import Path
import shutil
import time

from engine import JobError


def export_draft(draft_name, output_folder, status=lambda _: None):
    """Open the generated draft in Jianying and export it via the GUI."""
    try:
        import uiautomation as uia
    except ImportError as exc:
        raise JobError("缺少界面自动化组件。请重新运行「Install-Draft-Support.cmd」。") from exc

    def find_window():
        window = uia.WindowControl(searchDepth=1, Name="剪映专业版")
        if not window.Exists(0):
            raise JobError("找不到剪映专业版窗口。请先打开剪映并停留在本地草稿首页。")
        window.SetActive()
        return window

    def find_text(window, description, timeout=8):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            control = window.TextControl(
                searchDepth=2,
                Compare=lambda ctrl, depth: depth == 2
                and description.lower() in ctrl.GetPropertyValue(30159).lower(),
            )
            if control.Exists(0):
                return control
            time.sleep(0.5)
        raise JobError(f"剪映界面中找不到「{description}」。请确认剪映版本和当前页面。")

    status("正在打开剪映…")
    window = find_window()
    target = find_text(window, f"HomePageDraftTitle:{draft_name}")
    button = target.GetParentControl()
    if button is None:
        raise JobError("找不到模板草稿的卡片。")
    button.Click(simulateMove=False)
    time.sleep(10)
    window = find_window()

    status("正在打开导出窗口…")
    export = find_text(window, "MainWindowTitleBarExportBtn")
    export.Click(simulateMove=False)
    time.sleep(8)
    window = find_window()

    path_label = find_text(window, "ExportPath")
    path_control = path_label.GetSiblingControl(lambda ctrl: True)
    if path_control is None:
        raise JobError("找不到剪映的导出路径设置。")
    original_path = path_control.GetPropertyValue(30159)
    if not original_path:
        raise JobError("读不到剪映的默认导出路径。请先在剪映中手动导出一次。")

    status("正在导出视频…")
    confirm = find_text(window, "ExportOkBtn")
    confirm.Click(simulateMove=False)
    deadline = time.monotonic() + 1200
    while time.monotonic() < deadline:
        window = find_window()
        success = find_text(window, "ExportSucceedCloseBtn", timeout=1)
        if success:
            success.Click(simulateMove=False)
            break
        time.sleep(1)
    else:
        raise JobError("导出超时。")

    source = Path(original_path)
    if not source.is_file():
        raise JobError(f"剪映导出的文件不存在：{source}")
    destination = Path(output_folder).resolve() / source.name
    if source.resolve() != destination:
        shutil.move(str(source), str(destination))
    return destination
