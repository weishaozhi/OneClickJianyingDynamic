"""Windows desktop launcher for the dynamic video workflow."""
import os
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import traceback

from engine import JobError, default_draft_root, process, template_names
from m3_config import OPERATIONS, STEP_KEYS, NO_WAIT_KEYS, load_config, save_config
from hotkey import HotkeyManager


MODES = {
    "mp4": ("导出 MP4", "把文案和本地配乐加到成片，可直接使用。"),
    "draft": ("生成剪映草稿（预览）", "生成独立的视频和文字轨。可选填本地配乐，写入时长对齐的音频轨；不填时可在剪映曲库选歌。"),
    "assets": ("生成导入素材", "生成循环视频和 SRT 文案，可分别导入剪映继续编辑。"),
    "template": ("模板替换视频（自动操作剪映）", "复制加密模板草稿，自动操作剪映框选删除封面轨、磁吸粘贴铺满并切齐、加柔雅衔接转场后导出，保留音乐/特效/文字（FX/文案轨模板默认已锁定）。仅支持当前机器：剪映最大化、2560×1600；操作期间勿动鼠标键盘。"),
}
SAVE_MODES = {
    "draft": ("保存为草稿", "生成新草稿，之后在剪映中打开。"),
    "video": ("保存为视频", "操作剪映逐段替换视频后自动导出 MP4。需要剪映专业版在前台且窗口最大化，请勿操作鼠标键盘。"),
}
VIDEO_TYPES = [("视频", "*.mp4 *.mov *.m4v *.mkv *.webm *.avi"), ("所有文件", "*.*")]
AUDIO_TYPES = [("音频", "*.mp3 *.wav *.m4a *.aac *.flac *.aiff *.aif *.ogg"), ("所有文件", "*.*")]

class Window:
    def __init__(self, root):
        self.root = root
        root.title("剪映一键出片动态版 · Windows")
        root.minsize(670, 560)
        root.geometry("760x1000")
        if os.name == "nt":
            import ctypes
            try:
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("OneClickJianying.Windows")
            except OSError:
                pass

        # Default to the verified M3 template workflow so the app opens in
        # the same state used for production runs.
        self.mode = tk.StringVar(value="template")
        self.save_mode = tk.StringVar(value="video")
        self.video = tk.StringVar()
        self.music = tk.StringVar()
        self.destination = tk.StringVar(value=str(Path.home() / "Videos"))
        self.draft_root = tk.StringVar(value=default_draft_root() or r"D:\JianyingPro Drafts")
        self.template = tk.StringVar(value="12.14模版")
        self.detail = tk.StringVar()
        self.status = tk.StringVar(value="请选择短视频，然后点击开始处理。")
        self.events = Queue()
        self.busy = False
        self.result = None
        self.input_controls = []
        self.config_data = load_config()
        self.config_vars = {}
        self.config_canvas = None
        self.config_parent = None
        self.step_expanded = {}
        self.hotkey = HotkeyManager()
        self.abort_event = None
        self.style = ttk.Style(root)
        if "vista" in self.style.theme_names():
            self.style.theme_use("vista")

        layout = ttk.Frame(root, padding=(25, 21))
        layout.pack(fill="both", expand=True)
        layout.columnconfigure(1, weight=1)
        layout.rowconfigure(3, weight=1)
        ttk.Label(layout, text="剪映一键出片动态版", font=("Microsoft YaHei UI", 19, "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 14)
        )
        self.path_row(layout, 1, "短视频", self.video, VIDEO_TYPES)
        ttk.Label(layout, text="画面文案").grid(row=2, column=0, sticky="w", pady=(12, 3))
        self.caption = tk.Text(layout, height=5, wrap="word", undo=True,
                               font=("Microsoft YaHei UI", 11), padx=9, pady=7)
        self.caption.grid(row=3, column=0, columnspan=3, sticky="nsew", pady=(0, 12))
        ttk.Label(layout, text="生成方式").grid(row=4, column=0, sticky="w", padx=(0, 12))
        modes = ttk.Frame(layout)
        modes.grid(row=4, column=1, columnspan=2, sticky="w")
        self.mode_buttons = []
        self.save_buttons = []
        for value, (label, _) in MODES.items():
            button = ttk.Radiobutton(modes, text=label, value=value,
                                     variable=self.mode, command=self.sync_mode)
            button.pack(side="left", padx=(0, 8))
            self.input_controls.append(button)
            self.mode_buttons.append(button)
        ttk.Label(layout, textvariable=self.detail, wraplength=520).grid(
            row=5, column=1, columnspan=2, sticky="w", pady=(5, 11)
        )
        self.music_row = self.path_row(layout, 6, "本地配乐", self.music, AUDIO_TYPES)
        self.output_row = self.path_row(layout, 7, "输出文件夹", self.destination)

        template_bar = ttk.Frame(layout)
        template_bar.grid(row=8, column=0, columnspan=3, sticky="ew", pady=4)
        self.template_label = ttk.Label(template_bar, text="模板草稿")
        self.template_combo = ttk.Combobox(template_bar, textvariable=self.template, state="readonly")
        self.template_refresh = ttk.Button(template_bar, text="刷新", command=self.refresh_templates, width=6)
        self.template_label.grid(row=0, column=0, sticky="w", padx=(0, 12))
        self.template_combo.grid(row=0, column=1, sticky="ew")
        self.template_refresh.grid(row=0, column=2, padx=(8, 0))
        template_bar.columnconfigure(1, weight=1)
        self.input_controls.extend((self.template_combo, self.template_refresh))

        self.draft_row = self.path_row(layout, 9, "剪映草稿目录", self.draft_root)
        save_bar = ttk.Frame(layout)
        save_bar.grid(row=10, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self.save_label = ttk.Label(save_bar, text="保存方式")
        self.save_label.grid(row=0, column=0, sticky="w", padx=(0, 12))
        for value, (label, _) in SAVE_MODES.items():
            button = ttk.Radiobutton(save_bar, text=label, value=value,
                                     variable=self.save_mode, command=self.sync_mode)
            button.grid(row=0, column=1 if value == "draft" else 2, sticky="w", padx=(0, 10))
            self.input_controls.append(button)
            self.save_buttons.append(button)
        self.template_output = self.path_row(layout, 11, "导出文件夹", self.destination)

        run_bar = ttk.Frame(layout)
        run_bar.grid(row=12, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Label(run_bar, text="从步骤开始").pack(side="left", padx=(0, 8))
        self.start_step = tk.StringVar(value="1")
        self.start_combo = ttk.Combobox(
            run_bar, textvariable=self.start_step, state="readonly", width=28,
            values=["1 克隆并打开草稿", "2 导入素材", "3 铺满并截取",
                    "4 转场应用全部", "5 导出与返回首页"],
        )
        self.start_combo.pack(side="left")
        ttk.Label(run_bar, text="全局中断：F12", foreground="#a00").pack(side="left", padx=(12, 0))
        self.input_controls.append(self.start_combo)

        config_box = ttk.LabelFrame(layout, text="自动化操作配置（勾选=执行，等待=操作后毫秒）")
        config_box.grid(row=13, column=0, columnspan=3, sticky="nsew", pady=(8, 0))
        layout.rowconfigure(13, weight=1)
        config_box.columnconfigure(0, weight=1)
        config_box.rowconfigure(0, weight=1)
        self.build_config_panel(config_box)

        bar = ttk.Frame(layout)
        bar.grid(row=14, column=0, columnspan=3, sticky="ew", pady=(18, 9))
        self.start = ttk.Button(bar, text="开始处理", command=self.submit)
        self.start.pack(side="left")
        self.open_folder = ttk.Button(bar, text="打开结果文件夹", command=self.show_result,
                                      state="disabled")
        self.open_folder.pack(side="left", padx=(10, 0))
        self.progress = ttk.Progressbar(bar, mode="indeterminate", length=142)
        self.progress.pack(side="right")
        ttk.Label(layout, textvariable=self.status, wraplength=600, justify="left").grid(
            row=15, column=0, columnspan=3, sticky="w"
        )

        self.sync_mode()
        root.after(120, self.poll)
        root.protocol("WM_DELETE_WINDOW", self.close)

    def path_row(self, layout, row, label, variable, filetypes=None):
        def browse():
            if filetypes:
                selected = filedialog.askopenfilename(parent=self.root, title=label, filetypes=filetypes)
            else:
                initial = variable.get()
                selected = filedialog.askdirectory(parent=self.root, title=label,
                                                    initialdir=initial if Path(initial).is_dir() else None)
            if selected:
                variable.set(selected)

        text = ttk.Label(layout, text=label)
        entry = ttk.Entry(layout, textvariable=variable)
        button = ttk.Button(layout, text="选择…", command=browse)
        text.grid(row=row, column=0, sticky="w", padx=(0, 12), pady=4)
        entry.grid(row=row, column=1, sticky="ew", pady=4)
        button.grid(row=row, column=2, padx=(8, 0), pady=4)
        self.input_controls.extend((entry, button))
        return text, entry, button

    def build_config_panel(self, parent):
        labels = {key: label for key, label, _ in OPERATIONS}
        canvas = tk.Canvas(parent, highlightthickness=0)
        canvas.grid(row=0, column=0, sticky="nsew")
        self.config_canvas = canvas
        self.config_parent = parent
        scrollbar = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        canvas.configure(yscrollcommand=scrollbar.set)
        content = ttk.Frame(canvas)
        canvas.create_window((0, 0), window=content, anchor="nw")
        content.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<MouseWheel>", lambda event: canvas.yview_scroll(
            -int(event.delta / 120), "units"))

        self.step_expanded = {}
        for step in STEP_KEYS:
            stored = self.config_data.get("ui", {}).get("expanded", {}).get(step, True)
            self.step_expanded[step] = tk.BooleanVar(value=bool(stored))

        row = 0
        for step, keys in STEP_KEYS.items():
            state = self.step_expanded[step]
            header = ttk.Checkbutton(
                content, text=f"{'▾' if state.get() else '▸'} {step}",
                variable=state, command=lambda s=step: self.toggle_step(s),
            )
            header.grid(row=row, column=0, columnspan=3, sticky="w", padx=(8, 6), pady=(6, 2))
            row += 1
            if not state.get():
                continue
            for key in keys:
                item = self.config_data["operations"][key]
                enabled = tk.BooleanVar(value=bool(item.get("enabled", True)))
                if key in NO_WAIT_KEYS:
                    self.config_vars[key] = (enabled, None)
                    ttk.Checkbutton(content, text=labels[key], variable=enabled).grid(
                        row=row, column=0, columnspan=3, sticky="w", padx=(16, 6), pady=1)
                else:
                    wait = tk.StringVar(value=str(int(item.get("wait_ms", 0))))
                    self.config_vars[key] = (enabled, wait)
                    ttk.Checkbutton(content, text=labels[key], variable=enabled).grid(
                        row=row, column=0, sticky="w", padx=(16, 6), pady=1)
                    ttk.Entry(content, textvariable=wait, width=8).grid(
                        row=row, column=1, sticky="w", pady=1)
                    ttk.Label(content, text="ms").grid(row=row, column=2, sticky="w")
                row += 1

        buttons = ttk.Frame(content)
        buttons.grid(row=row, column=0, columnspan=3, sticky="w", padx=16, pady=(8, 6))
        ttk.Button(buttons, text="保存配置", command=self.save_config).pack(side="left")
        ttk.Button(buttons, text="恢复默认", command=self.reset_config).pack(side="left", padx=(8, 0))

    def toggle_step(self, step):
        # Persist immediately, then rebuild the scrollable panel to
        # show/hide this step's operations.
        self.collect_config()
        save_config(self.config_data)
        self.config_vars.clear()
        for widget in self.config_canvas.winfo_children():
            widget.destroy()
        self.build_config_panel(self.config_parent)

    def collect_config(self):
        self.config_data.setdefault("ui", {}).setdefault("expanded", {})
        for step, var in self.step_expanded.items():
            self.config_data["ui"]["expanded"][step] = bool(var.get())
        for key, (enabled, wait) in self.config_vars.items():
            item = self.config_data["operations"][key]
            item["enabled"] = bool(enabled.get())
            if wait is None:
                item.pop("wait_ms", None)
                continue
            try:
                item["wait_ms"] = max(0, int(wait.get()))
            except (TypeError, ValueError):
                item["wait_ms"] = 0
                wait.set("0")
        return self.config_data

    def save_config(self):
        save_config(self.collect_config())
        self.status.set("自动化操作配置已保存。")

    def reset_config(self):
        from m3_config import DEFAULT_CONFIG
        import copy
        self.config_data = copy.deepcopy(DEFAULT_CONFIG)
        self.step_expanded = {step: tk.BooleanVar(value=True) for step in STEP_KEYS}
        self.config_vars.clear()
        for widget in self.config_canvas.winfo_children():
            widget.destroy()
        self.build_config_panel(self.config_parent)
        save_config(self.config_data)
        self.status.set("自动化操作配置已恢复默认。")

    def refresh_templates(self):
        names = template_names(self.draft_root.get().strip())
        self.template_combo.configure(values=names)
        # Keep the production default whenever it exists in the draft list.
        preferred = self.template.get().strip() or "12.14模版"
        if names and preferred in names:
            self.template.set(preferred)
        elif names and self.template.get() not in names:
            self.template.set(names[0])
        elif not names:
            self.template.set("")

    def sync_mode(self):
        mode = self.mode.get()
        template_mode = mode == "template"
        self.detail.set(MODES[mode][1])
        for controls, visible in ((self.music_row, mode in ("mp4", "draft")),
                                  (self.output_row, mode != "draft" and not template_mode),
                                  (self.draft_row, mode == "draft" or template_mode),
                                  (self.template_output, template_mode and self.save_mode.get() == "video")):
            for widget in controls:
                if visible:
                    widget.grid()
                else:
                    widget.grid_remove()
        for widget in (self.template_label, self.template_combo, self.template_refresh):
            if template_mode:
                widget.grid()
            else:
                widget.grid_remove()
        for widget in self.save_buttons:
            if template_mode:
                widget.grid()
            else:
                widget.grid_remove()
        if self.save_label.winfo_manager():
            if template_mode:
                self.save_label.grid()
            else:
                self.save_label.grid_remove()
        if template_mode and not self.template_combo.cget("values"):
            self.refresh_templates()

    def submit(self):
        mode = self.mode.get()
        video = self.video.get().strip()
        caption = self.caption.get("1.0", "end-1c")
        draft_root = self.draft_root.get().strip()
        if mode == "template":
            output = draft_root if self.save_mode.get() == "draft" else self.destination.get().strip()
            if not (video and draft_root and self.template.get()):
                self.status.set("请选择短视频、剪映草稿目录和模板草稿。")
                return
            if self.save_mode.get() == "video" and not output:
                self.status.set("请选择视频导出文件夹。")
                return
        else:
            output = (draft_root if mode == "draft" else self.destination.get().strip())
            if not video or not caption.strip() or not output or (mode == "mp4" and not self.music.get().strip()):
                self.status.set("请填写文案并选齐当前生成方式所需的文件和文件夹。")
                return
        music = self.music.get().strip() if mode in ("mp4", "draft") else None
        template = self.template.get() if mode == "template" else None
        save_mode = self.save_mode.get() if mode == "template" else None
        self.busy = True
        self.result = None
        self.open_folder.configure(state="disabled")
        self.start.configure(state="disabled")
        self.caption.configure(state="disabled")
        for widget in self.input_controls:
            widget.configure(state="disabled")
        self.progress.start(12)
        self.status.set("正在准备…")
        timing_data = self.collect_config() if mode == "template" else None
        self.abort_event = None
        if mode == "template":
            self.hotkey.start()
            self.abort_event = self.hotkey.event
        start_step = int(self.start_step.get().split()[0]) if mode == "template" else 1
        Thread(target=self.run_job,
               args=(video, caption, mode, output, music, template, save_mode, draft_root,
                     timing_data, start_step, self.abort_event),
               daemon=True).start()

    def run_job(self, video, caption, mode, output, music, template, save_mode, draft_root,
                timing_data, start_step, abort_event):
        try:
            result = process(video, caption, mode, output, music, template, save_mode,
                             draft_root=draft_root, timing_data=timing_data,
                             start_step=start_step, abort_event=abort_event,
                             status=lambda value: self.events.put(("progress", value)))
        except JobError as exc:
            self.events.put(("error", str(exc)))
        except Exception as exc:
            traceback.print_exc()
            self.events.put(("error", f"处理失败。\n{exc}"))
        else:
            self.events.put(("done", (mode, result)))

    def poll(self):
        try:
            while True:
                kind, data = self.events.get_nowait()
                if kind == "progress":
                    self.status.set(data)
                    continue
                self.progress.stop()
                if kind != "progress":
                    self.hotkey.stop()
                self.start.configure(state="normal")
                self.caption.configure(state="normal")
                for widget in self.input_controls:
                    widget.configure(state="normal")
                self.busy = False
                if kind == "error":
                    self.status.set(data.splitlines()[0])
                    messagebox.showerror("处理失败", data, parent=self.root)
                    continue
                mode, self.result = data
                messages = {
                    "mp4": "成片已导出。",
                    "draft": "草稿文件已生成。请重启剪映并在本地草稿中打开。",
                    "assets": "素材已生成。请在剪映分别导入循环视频和 SRT。",
                    "template": "模板替换完成。",
                }
                self.status.set(messages[mode] + "\n" + self.result.name)
                self.open_folder.configure(state="normal")
        except Empty:
            pass
        self.root.after(120, self.poll)

    def show_result(self):
        if self.result:
            try:
                os.startfile(self.result if self.result.is_dir() else self.result.parent)
            except (AttributeError, OSError) as exc:
                messagebox.showerror("无法打开文件夹", str(exc), parent=self.root)

    def close(self):
        if self.busy:
            messagebox.showinfo("正在处理", "文件正在生成。处理结束后可以关闭软件。", parent=self.root)
        else:
            self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    Window(root)
    root.mainloop()
