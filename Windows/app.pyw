"""Windows desktop launcher for the dynamic video workflow."""
import os
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import traceback

from engine import JobError, process


MODES = {
    "mp4": ("导出 MP4", "把文案和本地配乐加到成片，可直接使用。"),
    "draft": ("生成剪映草稿（预览）", "生成独立的视频和文字轨。可选填本地配乐，写入时长对齐的音频轨；不填时可在剪映曲库选歌。"),
    "assets": ("生成导入素材", "生成循环视频和 SRT 文案，可分别导入剪映继续编辑。"),
}
VIDEO_TYPES = [("视频", "*.mp4 *.mov *.m4v *.mkv *.webm *.avi"), ("所有文件", "*.*")]
AUDIO_TYPES = [("音频", "*.mp3 *.wav *.m4a *.aac *.flac *.aiff *.aif *.ogg"), ("所有文件", "*.*")]


class Window:
    def __init__(self, root):
        self.root = root
        root.title("剪映一键出片动态版 · Windows")
        root.minsize(670, 530)
        root.geometry("760x600")
        if os.name == "nt":
            import ctypes
            try:
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("OneClickJianying.Windows")
            except OSError:
                pass

        self.mode = tk.StringVar(value="mp4")
        self.video = tk.StringVar()
        self.music = tk.StringVar()
        self.destination = tk.StringVar(value=str(Path.home()))
        self.draft_root = tk.StringVar()
        self.detail = tk.StringVar()
        self.status = tk.StringVar(value="请选择短视频并填写画面文案。")
        self.events = Queue()
        self.busy = False
        self.result = None
        self.input_controls = []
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
        self.caption = tk.Text(layout, height=6, wrap="word", undo=True,
                               font=("Microsoft YaHei UI", 11), padx=9, pady=7)
        self.caption.grid(row=3, column=0, columnspan=3, sticky="nsew", pady=(0, 12))
        ttk.Label(layout, text="生成方式").grid(row=4, column=0, sticky="w", padx=(0, 12))
        modes = ttk.Frame(layout)
        modes.grid(row=4, column=1, columnspan=2, sticky="w")
        for value, (label, _) in MODES.items():
            button = ttk.Radiobutton(modes, text=label, value=value,
                                     variable=self.mode, command=self.sync_mode)
            button.pack(side="left", padx=(0, 10))
            self.input_controls.append(button)
        ttk.Label(layout, textvariable=self.detail, wraplength=520).grid(
            row=5, column=1, columnspan=2, sticky="w", pady=(5, 11)
        )
        self.music_row = self.path_row(layout, 6, "本地配乐", self.music, AUDIO_TYPES)
        self.output_row = self.path_row(layout, 7, "输出文件夹", self.destination)
        self.draft_row = self.path_row(layout, 7, "剪映草稿目录", self.draft_root)

        bar = ttk.Frame(layout)
        bar.grid(row=8, column=0, columnspan=3, sticky="ew", pady=(18, 9))
        self.start = ttk.Button(bar, text="开始处理", command=self.submit)
        self.start.pack(side="left")
        self.open_folder = ttk.Button(bar, text="打开结果文件夹", command=self.show_result,
                                      state="disabled")
        self.open_folder.pack(side="left", padx=(10, 0))
        self.progress = ttk.Progressbar(bar, mode="indeterminate", length=142)
        self.progress.pack(side="right")
        ttk.Label(layout, textvariable=self.status, wraplength=600, justify="left").grid(
            row=9, column=0, columnspan=3, sticky="w"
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

    def sync_mode(self):
        mode = self.mode.get()
        self.detail.set(MODES[mode][1])
        for controls, visible in ((self.music_row, mode != "assets"), (self.output_row, mode != "draft"),
                                  (self.draft_row, mode == "draft")):
            for widget in controls:
                if visible:
                    widget.grid()
                else:
                    widget.grid_remove()

    def submit(self):
        mode = self.mode.get()
        video = self.video.get().strip()
        caption = self.caption.get("1.0", "end-1c")
        music = self.music.get().strip() if mode != "assets" else None
        output = (self.draft_root if mode == "draft" else self.destination).get().strip()
        if not video or not caption.strip() or not output or (mode == "mp4" and not music):
            self.status.set("请填写文案并选齐当前生成方式所需的文件和文件夹。")
            return
        self.busy = True
        self.result = None
        self.open_folder.configure(state="disabled")
        self.start.configure(state="disabled")
        self.caption.configure(state="disabled")
        for widget in self.input_controls:
            widget.configure(state="disabled")
        self.progress.start(12)
        self.status.set("正在准备…")
        Thread(target=self.run_job, args=(video, caption, mode, output, music), daemon=True).start()

    def run_job(self, video, caption, mode, output, music):
        try:
            result = process(video, caption, mode, output, music,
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
