"""Small stdio client for the local Jianying MCP server.

Scope is intentionally limited to phase 1/2 replacement:
  - list_projects
  - open_project
  - get_jianying_state
  - export_video

No submit_task / open_and_submit_task / any internal editing Agent entry is
used here.
"""
from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any

MCP_CONFIG = Path(os.environ.get("USERPROFILE", str(Path.home()))) / ".cursor" / "mcp.json"


class JianyingMcpError(RuntimeError):
    pass


def _cached_server_bin() -> Path | None:
    """Newest cached jianying-mcp entry point, if present.

    `npx -y ...@latest` can hang for minutes while it checks the registry.
    Launching the already-cached entry point directly avoids that network
    round trip and is fully deterministic.
    """
    root = Path(os.environ.get("LOCALAPPDATA", "")) / "npm-cache" / "_npx"
    candidates: list[Path] = []
    for path in root.glob("*/node_modules/@capcut/jianying-mcp/bin/jianying-mcp.cjs"):
        if path.is_file():
            candidates.append(path)
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


def _server_command() -> tuple[str, list[str]]:
    cached = _cached_server_bin()
    if cached is not None:
        node = shutil.which("node") or str(Path(os.environ.get("ProgramFiles", "")) / "nodejs" / "node.exe")
        return node, [str(cached)]
    try:
        cfg = json.loads(MCP_CONFIG.read_text(encoding="utf-8-sig"))
        entry = cfg["mcpServers"]["jianying"]
        cmd = str(entry["command"])
        args = [str(a) for a in entry.get("args", [])]
        if cmd and args:
            return cmd, args
    except Exception:
        pass
    return "cmd.exe", ["/d", "/c", "npx", "-y", "@capcut/jianying-mcp@0.8.118"]


def _as_content(result: dict[str, Any]) -> Any:
    content = result.get("content")
    if isinstance(content, list):
        texts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                texts.append(str(item.get("text", "")))
        joined = "\n".join(texts).strip()
        if joined:
            try:
                return json.loads(joined)
            except (ValueError, TypeError):
                return joined
    return result.get("structuredContent", result)


class JianyingMcp:
    """One long-lived stdio MCP session. Reuse for a whole M3 run."""

    def __init__(self, status=None, timeout: float = 180.0):
        self.status = status or (lambda _m: None)
        self.timeout = timeout
        self._proc: subprocess.Popen | None = None
        self._q: queue.Queue[dict[str, Any]] = queue.Queue()
        self._lock = threading.Lock()
        self._id = 0
        self._reader: threading.Thread | None = None

    def _log(self, message: str) -> None:
        self.status(message)

    def start(self) -> None:
        if self._proc and self._proc.poll() is None:
            return
        cmd, args = _server_command()
        self._log(f"启动剪映 MCP：{' '.join([cmd] + args)}")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            self._proc = subprocess.Popen(
                [cmd] + args,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creationflags,
            )
        except Exception as exc:
            raise JianyingMcpError(f"剪映 MCP 启动失败：{exc}") from exc
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        try:
            init = self._request(
                "initialize",
                {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "oneclick-jianging-m3", "version": "1.0"},
                },
                timeout=60.0,
            )
        except Exception as exc:
            self.close()
            raise JianyingMcpError(f"剪映 MCP initialize 失败：{exc}") from exc
        version = ""
        if isinstance(init, dict):
            version = str((init.get("serverInfo") or {}).get("version", ""))
        self._notify("notifications/initialized", {})
        self._log(f"剪映 MCP 已连接{(' v' + version) if version else ''}")

    def _read_loop(self) -> None:
        while True:
            proc = self._proc
            if proc is None or proc.stdout is None:
                return
            closed = False
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if isinstance(msg, dict) and ("id" in msg or "method" in msg):
                    self._q.put(msg)
                if self._proc is not proc:
                    return
            closed = True
            stderr = ""
            if proc.stderr is not None:
                try:
                    stderr = proc.stderr.read()
                except Exception:
                    stderr = ""
            if closed and self._proc is proc:
                self._q.put({"__closed__": True, "stderr": stderr})
            if self._proc is not proc:
                return

    def _send(self, payload: dict[str, Any]) -> None:
        if self._proc is None or self._proc.stdin is None:
            raise JianyingMcpError("剪映 MCP 未启动。")
        self._proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self._proc.stdin.flush()

    def _request(self, method: str, params: dict[str, Any], timeout: float | None = None) -> Any:
        with self._lock:
            self._id += 1
            req_id = self._id
            self._send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
        deadline = time.time() + (timeout or self.timeout)
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                raise JianyingMcpError(f"剪映 MCP 请求超时：{method}")
            try:
                msg = self._q.get(timeout=min(remaining, 1.0))
            except queue.Empty:
                continue
            if msg.get("__closed__"):
                detail = str(msg.get("stderr", "")).strip()
                raise JianyingMcpError(
                    f"剪映 MCP 进程退出（{method}）" + (f"：{detail[-800:]}" if detail else "")
                )
            if msg.get("id") != req_id:
                continue
            if "error" in msg:
                err = msg["error"]
                raise JianyingMcpError(f"剪映 MCP 错误（{method}）：{err}")
            return _as_content(msg.get("result") or {})

    def _notify(self, method: str, params: dict[str, Any]) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def call_tool(self, name: str, arguments: dict[str, Any], timeout: float | None = None) -> Any:
        self.start()
        return self._request(
            "tools/call",
            {"name": name, "arguments": arguments},
            timeout=timeout,
        )

    def list_projects(self, query: str | None = None, kind: str = "editor") -> list[dict[str, Any]]:
        args: dict[str, Any] = {"kind": kind, "pageSize": 50}
        if query:
            args["query"] = query
        data = self.call_tool("list_projects", args)
        if not isinstance(data, dict):
            return []
        projects = data.get("projects")
        if not isinstance(projects, list):
            projects = data.get("items") or data.get("results") or []
        return [p for p in projects if isinstance(p, dict)]

    def open_project(self, project_id: str) -> Any:
        return self.call_tool(
            "open_project",
            {"kind": "editor", "projectId": project_id},
            timeout=240.0,
        )

    def state(self) -> Any:
        return self.call_tool("get_jianying_state", {"kind": "editor"})

    def export_video(self, project_id: str, output_dir: Path, title: str,
                      request_id: str | None = None) -> Any:
        return self.call_tool(
            "export_video",
            {
                "projectId": project_id,
                "requestId": request_id or str(uuid.uuid4()),
                "confirmed": True,
                "title": title,
                "directory": str(Path(output_dir).resolve()),
                "format": "MP4",
            },
            timeout=60.0,
        )

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except Exception:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
