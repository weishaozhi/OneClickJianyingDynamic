"""Configuration for the M3 template automation.

The file stores two things for every operation:
  * enabled -- whether the operation runs at all (all default to true)
  * wait_ms -- delay AFTER the operation, in milliseconds

It is plain JSON so it can be edited directly, and the GUI edits it through
the same load/save helpers. A missing file is created from DEFAULT_CONFIG.
"""
from __future__ import annotations

import json
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / "m3_config.json"

# (key, label, wait after operation in ms). Keys are stable identifiers;
# labels are shown in the GUI. Grouped by the five workflow steps plus a few
# inner sub-operations that differ enough to deserve independent tuning.
# Keys in NO_WAIT_KEYS have no configurable delay: their completion is now
# detected by polling, so only the enable checkbox is shown in the GUI.
NO_WAIT_KEYS = frozenset({"close_jianying", "start_jianying"})

OPERATIONS = [
    ("close_jianying", "步骤1·关闭剪映（自动轮询）", 0),
    ("clone_draft", "步骤1·复制草稿", 500),
    ("start_jianying", "步骤1·启动剪映（自动轮询）", 0),
    ("open_first_card", "步骤1·打开第一张草稿卡", 2000),
    ("import_media", "步骤2·导入并等待对话框（超时基数）", 4000),
    ("open_file", "步骤2·选择文件后等待载入（超时基数）", 500),
    ("drag_to_cover", "步骤2·拖入封面轨后等待", 500),
    ("copy_first_clip", "步骤3·选中并复制首段", 400),
    ("paste_clip", "步骤3·每次粘贴后等待", 200),
    ("fill_settle", "步骤3·粘贴完成后等待渲染", 200),
    ("seek_target", "步骤3·标尺定位后等待", 200),
    ("split_clip", "步骤3·Ctrl+B切分后等待", 200),
    ("delete_tail", "步骤3·删除尾段后等待", 200),
    ("open_transition", "步骤4·打开转场面版", 800),
    ("transition_search", "步骤4·输入转场名称", 500),
    ("transition_results", "步骤4·搜索结果检测上限", 800),
    ("drag_transition", "步骤4·拖入转场后弹窗检测", 200),
    ("confirm_dialog", "步骤4·确认弹窗消失检测", 200),
    ("select_seam", "步骤4·选中接缝转场", 200),
    ("apply_all", "步骤4·应用全部后等待", 200),
    ("open_export", "步骤5·打开导出对话框（GUI回退）", 1500),
    ("confirm_export", "步骤5·确认导出（GUI回退）", 1000),
    ("export_poll", "步骤5·导出轮询间隔（GUI回退）", 2000),
    ("close_export", "步骤5·关闭完成对话框（GUI回退）", 1500),
    ("return_home", "步骤5·返回首页（GUI回退）", 1500),
]

STEP_KEYS = {
    "step1": ["close_jianying", "clone_draft", "start_jianying", "open_first_card"],
    "step2": ["import_media", "open_file", "drag_to_cover"],
    "step3": ["copy_first_clip", "paste_clip", "fill_settle", "seek_target",
              "split_clip", "delete_tail"],
    "step4": ["open_transition", "transition_search", "transition_results",
              "drag_transition", "confirm_dialog", "select_seam", "apply_all"],
    "step5": ["open_export", "confirm_export", "export_poll", "close_export",
              "return_home"],
}

DEFAULT_CONFIG = {
    "operations": {
        key: ({"enabled": True} if key in NO_WAIT_KEYS
              else {"enabled": True, "wait_ms": wait_ms})
        for key, _label, wait_ms in OPERATIONS
    },
    "mcp": {
        "enabled": True,
        "open_project": True,
        "export_video": True,
        "host_conversation_id": "oneclick-jianging-m3",
    },
}


def load_config(path: Path | None = None) -> dict:
    path = Path(path) if path else CONFIG_PATH
    if not path.is_file():
        save_config(DEFAULT_CONFIG, path)
        return json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        data = {}
    operations = data.get("operations", {})
    operations.pop("select_tail", None)
    for key, _label, wait_ms in OPERATIONS:
        if key in NO_WAIT_KEYS:
            item = operations.get(key)
            if not isinstance(item, dict):
                operations[key] = {"enabled": True}
            else:
                item.pop("wait_ms", None)
                item["enabled"] = bool(item.get("enabled", True))
            continue
        item = operations.get(key)
        if not isinstance(item, dict):
            operations[key] = {"enabled": True, "wait_ms": wait_ms}
            continue
        item["enabled"] = bool(item.get("enabled", True))
        try:
            item["wait_ms"] = max(0, int(item.get("wait_ms", wait_ms)))
        except (TypeError, ValueError):
            item["wait_ms"] = wait_ms
    data["operations"] = operations
    defaults = DEFAULT_CONFIG.get("mcp", {})
    mcp = data.get("mcp")
    if not isinstance(mcp, dict):
        mcp = {}
    for key, default in defaults.items():
        if key not in mcp:
            mcp[key] = default
    data["mcp"] = mcp
    return data


def save_config(data: dict, path: Path | None = None) -> None:
    path = Path(path) if path else CONFIG_PATH
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


class Timing:
    """Resolve enabled flags and waits with sane defaults."""

    def __init__(self, data: dict | None = None):
        data = data or load_config()
        self.data = data
        self.operations = data.get("operations", {})

    def enabled(self, key: str) -> bool:
        return bool(self.operations.get(key, {}).get("enabled", True))

    def wait(self, key: str) -> float:
        try:
            return max(0, int(self.operations.get(key, {}).get("wait_ms", 0))) / 1000.0
        except (TypeError, ValueError):
            return 0.0

    def mcp(self, key: str, default=None):
        return self.data.get("mcp", {}).get(key, default)

    def mcp_enabled(self, key: str) -> bool:
        if not bool(self.data.get("mcp", {}).get("enabled", True)):
            return False
        return bool(self.data.get("mcp", {}).get(key, True))
