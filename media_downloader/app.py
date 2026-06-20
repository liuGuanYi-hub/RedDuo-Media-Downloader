from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from .core import MediaDownloader
from .platforms import DownloadOptions
from .utils import DEFAULT_DOWNLOADS_DIR, DownloadError, YTDLP_EXE, has_ffmpeg


class DownloaderApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("小红书/抖音媒体下载")
        self.geometry("860x620")
        self.minsize(720, 520)

        self.log_queue: queue.Queue[str] = queue.Queue()
        self.worker: threading.Thread | None = None
        self.downloader = MediaDownloader(DEFAULT_DOWNLOADS_DIR, self.enqueue_log)

        self.download_images = tk.BooleanVar(value=True)
        self.download_videos = tk.BooleanVar(value=True)
        self.status_text = tk.StringVar(value="就绪")
        self.output_dir_text = tk.StringVar(value=str(DEFAULT_DOWNLOADS_DIR))

        self._build_ui()
        self._log_environment()
        self.after(100, self._flush_log_queue)

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        top = ttk.Frame(self, padding=(14, 14, 14, 8))
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(0, weight=1)

        ttk.Label(top, text="公开链接").grid(row=0, column=0, sticky="w")
        self.link_text = ScrolledText(top, height=5, wrap=tk.WORD)
        self.link_text.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(6, 10))

        ttk.Checkbutton(top, text="图片", variable=self.download_images).grid(row=2, column=0, sticky="w")
        ttk.Checkbutton(top, text="视频", variable=self.download_videos).grid(row=2, column=0, sticky="w", padx=(72, 0))

        self.download_button = ttk.Button(top, text="开始下载", command=self.start_download)
        self.download_button.grid(row=2, column=1, sticky="e", padx=(8, 0))

        open_button = ttk.Button(top, text="打开下载目录", command=self.open_downloads_dir)
        open_button.grid(row=2, column=2, sticky="e", padx=(8, 0))

        clear_button = ttk.Button(top, text="清空日志", command=self.clear_log)
        clear_button.grid(row=2, column=3, sticky="e", padx=(8, 0))

        body = ttk.Frame(self, padding=(14, 0, 14, 10))
        body.grid(row=1, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)

        status_bar = ttk.Frame(body)
        status_bar.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        status_bar.columnconfigure(1, weight=1)
        ttk.Label(status_bar, textvariable=self.status_text).grid(row=0, column=0, sticky="w")
        self.progress = ttk.Progressbar(status_bar, mode="indeterminate")
        self.progress.grid(row=0, column=1, sticky="ew", padx=(12, 0))

        self.log_text = ScrolledText(body, wrap=tk.WORD, state=tk.DISABLED)
        self.log_text.grid(row=1, column=0, sticky="nsew")

        bottom = ttk.Frame(self, padding=(14, 0, 14, 14))
        bottom.grid(row=2, column=0, sticky="ew")
        bottom.columnconfigure(1, weight=1)
        ttk.Label(bottom, text="保存到").grid(row=0, column=0, sticky="w")
        ttk.Label(bottom, textvariable=self.output_dir_text).grid(row=0, column=1, sticky="ew", padx=(8, 0))

    def _log_environment(self) -> None:
        self.enqueue_log(f"下载目录：{DEFAULT_DOWNLOADS_DIR}")
        if YTDLP_EXE.exists():
            self.enqueue_log(f"已发现 yt-dlp：{YTDLP_EXE}")
        else:
            self.enqueue_log("未发现 tools\\yt-dlp.exe，视频将主要依赖公开页面解析。")
        self.enqueue_log(f"ffmpeg：{'已发现' if has_ffmpeg() else '未发现'}")

    def enqueue_log(self, message: str) -> None:
        self.log_queue.put(message)

    def _flush_log_queue(self) -> None:
        while True:
            try:
                message = self.log_queue.get_nowait()
            except queue.Empty:
                break
            self._append_log(message)
        self.after(100, self._flush_log_queue)

    def _append_log(self, message: str) -> None:
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, message + "\n")
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def clear_log(self) -> None:
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def open_downloads_dir(self) -> None:
        DEFAULT_DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
        os.startfile(str(DEFAULT_DOWNLOADS_DIR))

    def start_download(self) -> None:
        if self.worker and self.worker.is_alive():
            messagebox.showinfo("正在下载", "当前下载还未结束。")
            return

        text = self.link_text.get("1.0", tk.END).strip()
        options = DownloadOptions(
            download_images=self.download_images.get(),
            download_videos=self.download_videos.get(),
        )
        if not text:
            messagebox.showwarning("缺少链接", "请先粘贴小红书或抖音公开链接。")
            return
        if not options.allowed_kinds:
            messagebox.showwarning("缺少选择", "请至少选择图片或视频。")
            return

        self.download_button.configure(state=tk.DISABLED)
        self.status_text.set("下载中")
        self.progress.start(10)
        self.worker = threading.Thread(target=self._download_worker, args=(text, options), daemon=True)
        self.worker.start()

    def _download_worker(self, text: str, options: DownloadOptions) -> None:
        try:
            sessions = self.downloader.download_text(text, options)
            total_files = sum(len(item.downloaded_files) + len(item.generated_files) for item in sessions)
            self.enqueue_log(f"全部任务完成，保存文件 {total_files} 个。")
            self.after(0, lambda: self.status_text.set("完成"))
        except DownloadError as exc:
            self.enqueue_log(f"任务失败：{exc}")
            self.after(0, lambda: self.status_text.set("失败"))
            self.after(0, lambda: messagebox.showerror("下载失败", str(exc)))
        except Exception as exc:  # noqa: BLE001 - keep GUI alive and show actionable error
            self.enqueue_log(f"任务异常：{exc}")
            self.after(0, lambda: self.status_text.set("异常"))
            self.after(0, lambda: messagebox.showerror("任务异常", str(exc)))
        finally:
            self.after(0, self._finish_download)

    def _finish_download(self) -> None:
        self.progress.stop()
        self.download_button.configure(state=tk.NORMAL)


def main() -> None:
    app = DownloaderApp()
    app.mainloop()

