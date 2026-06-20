from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
import urllib.request
from io import BytesIO
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

try:
    from PIL import Image, ImageTk
except Exception:  # noqa: BLE001 - Pillow is optional at runtime
    Image = None
    ImageTk = None

from .core import MediaDownloader
from .platforms import DownloadOptions, MediaCandidate
from .utils import DEFAULT_DOWNLOADS_DIR, DownloadError, YTDLP_EXE, has_ffmpeg, make_request


class DownloaderApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("RedDuo Media Downloader")
        self.geometry("980x720")
        self.minsize(820, 620)

        self.log_queue: queue.Queue[str] = queue.Queue()
        self.worker: threading.Thread | None = None
        self.downloader = MediaDownloader(DEFAULT_DOWNLOADS_DIR, self.enqueue_log)

        self.download_images = tk.BooleanVar(value=True)
        self.download_videos = tk.BooleanVar(value=True)
        self.status_text = tk.StringVar(value="就绪")
        self.output_dir_text = tk.StringVar(value=str(DEFAULT_DOWNLOADS_DIR))

        self.candidates: list[MediaCandidate] = []
        self.candidate_vars: dict[str, tk.BooleanVar] = {}
        self.thumbnail_images: dict[str, tk.PhotoImage] = {}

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
        self.link_text = ScrolledText(top, height=4, wrap=tk.WORD)
        self.link_text.grid(row=1, column=0, columnspan=5, sticky="ew", pady=(6, 10))

        ttk.Checkbutton(top, text="图片", variable=self.download_images).grid(row=2, column=0, sticky="w")
        ttk.Checkbutton(top, text="视频", variable=self.download_videos).grid(row=2, column=0, sticky="w", padx=(72, 0))

        self.parse_button = ttk.Button(top, text="解析媒体", command=self.parse_media)
        self.parse_button.grid(row=2, column=1, sticky="e", padx=(8, 0))

        self.download_button = ttk.Button(top, text="下载选中", command=self.download_selected, state=tk.DISABLED)
        self.download_button.grid(row=2, column=2, sticky="e", padx=(8, 0))

        open_button = ttk.Button(top, text="打开下载目录", command=self.open_downloads_dir)
        open_button.grid(row=2, column=3, sticky="e", padx=(8, 0))

        clear_button = ttk.Button(top, text="清空日志", command=self.clear_log)
        clear_button.grid(row=2, column=4, sticky="e", padx=(8, 0))

        body = ttk.Frame(self, padding=(14, 0, 14, 10))
        body.grid(row=1, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=3)
        body.rowconfigure(3, weight=2)

        status_bar = ttk.Frame(body)
        status_bar.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        status_bar.columnconfigure(1, weight=1)
        ttk.Label(status_bar, textvariable=self.status_text).grid(row=0, column=0, sticky="w")
        self.progress = ttk.Progressbar(status_bar, mode="indeterminate")
        self.progress.grid(row=0, column=1, sticky="ew", padx=(12, 0))

        candidate_outer = ttk.LabelFrame(body, text="媒体候选")
        candidate_outer.grid(row=1, column=0, sticky="nsew", pady=(0, 10))
        candidate_outer.columnconfigure(0, weight=1)
        candidate_outer.rowconfigure(0, weight=1)

        self.candidate_canvas = tk.Canvas(candidate_outer, highlightthickness=0)
        self.candidate_canvas.grid(row=0, column=0, sticky="nsew")
        candidate_scrollbar = ttk.Scrollbar(candidate_outer, orient=tk.VERTICAL, command=self.candidate_canvas.yview)
        candidate_scrollbar.grid(row=0, column=1, sticky="ns")
        self.candidate_canvas.configure(yscrollcommand=candidate_scrollbar.set)

        self.candidate_frame = ttk.Frame(self.candidate_canvas)
        self.candidate_window = self.candidate_canvas.create_window(
            (0, 0),
            window=self.candidate_frame,
            anchor="nw",
        )
        self.candidate_frame.bind("<Configure>", self._update_candidate_scrollregion)
        self.candidate_canvas.bind("<Configure>", self._resize_candidate_window)
        self._set_candidate_message("先粘贴链接并点击“解析媒体”。")

        ttk.Label(body, text="日志").grid(row=2, column=0, sticky="w", pady=(0, 4))
        self.log_text = ScrolledText(body, wrap=tk.WORD, state=tk.DISABLED)
        self.log_text.grid(row=3, column=0, sticky="nsew")

        bottom = ttk.Frame(self, padding=(14, 0, 14, 14))
        bottom.grid(row=2, column=0, sticky="ew")
        bottom.columnconfigure(1, weight=1)
        ttk.Label(bottom, text="保存到").grid(row=0, column=0, sticky="w")
        ttk.Label(bottom, textvariable=self.output_dir_text).grid(row=0, column=1, sticky="ew", padx=(8, 0))

    def _update_candidate_scrollregion(self, _event: tk.Event) -> None:
        self.candidate_canvas.configure(scrollregion=self.candidate_canvas.bbox("all"))

    def _resize_candidate_window(self, event: tk.Event) -> None:
        self.candidate_canvas.itemconfigure(self.candidate_window, width=event.width)

    def _log_environment(self) -> None:
        self.enqueue_log(f"下载目录：{DEFAULT_DOWNLOADS_DIR}")
        if YTDLP_EXE.exists():
            self.enqueue_log(f"已发现 yt-dlp：{YTDLP_EXE}")
        else:
            self.enqueue_log("未发现 tools\\yt-dlp.exe，视频候选会依赖公开页面解析。")
        self.enqueue_log(f"ffmpeg：{'已发现' if has_ffmpeg() else '未发现'}")
        if Image is None or ImageTk is None:
            self.enqueue_log("未发现 Pillow，图片候选将以文本方式显示。")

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

    def parse_media(self) -> None:
        if self._is_busy():
            messagebox.showinfo("正在处理", "当前任务还未结束。")
            return

        text = self.link_text.get("1.0", tk.END).strip()
        options = self._current_options()
        if not text:
            messagebox.showwarning("缺少链接", "请先粘贴小红书或抖音公开链接。")
            return
        if not options.allowed_kinds:
            messagebox.showwarning("缺少选择", "请至少选择图片或视频。")
            return

        self._clear_candidates()
        self._set_candidate_message("正在解析媒体候选...")
        self._set_busy(True, "解析中")
        self.worker = threading.Thread(target=self._parse_worker, args=(text, options), daemon=True)
        self.worker.start()

    def download_selected(self) -> None:
        if self._is_busy():
            messagebox.showinfo("正在处理", "当前任务还未结束。")
            return

        selected = [candidate for candidate in self.candidates if self.candidate_vars[candidate.id].get()]
        if not selected:
            messagebox.showwarning("未选择媒体", "请至少勾选一个图片或视频。")
            return

        self._set_busy(True, "下载中")
        self.worker = threading.Thread(target=self._download_worker, args=(selected,), daemon=True)
        self.worker.start()

    def start_download(self) -> None:
        self.download_selected()

    def _parse_worker(self, text: str, options: DownloadOptions) -> None:
        try:
            candidates = self.downloader.parse_text(text, options)
            thumbnails = self._prepare_thumbnails(candidates)
            self.after(0, lambda: self._show_parse_result(candidates, thumbnails))
        except DownloadError as exc:
            self.enqueue_log(f"解析失败：{exc}")
            self.after(0, lambda: self.status_text.set("解析失败"))
            self.after(0, lambda: messagebox.showerror("解析失败", str(exc)))
        except Exception as exc:  # noqa: BLE001 - keep GUI alive and show actionable error
            self.enqueue_log(f"解析异常：{exc}")
            self.after(0, lambda: self.status_text.set("解析异常"))
            self.after(0, lambda: messagebox.showerror("解析异常", str(exc)))
        finally:
            self.after(0, self._finish_work)

    def _download_worker(self, candidates: list[MediaCandidate]) -> None:
        try:
            sessions = self.downloader.download_candidates(candidates)
            total_files = sum(len(item.downloaded_files) + len(item.generated_files) for item in sessions)
            self.enqueue_log(f"选中任务完成，保存文件 {total_files} 个。")
            self.after(0, lambda: self.status_text.set("完成"))
        except DownloadError as exc:
            self.enqueue_log(f"下载失败：{exc}")
            self.after(0, lambda: self.status_text.set("下载失败"))
            self.after(0, lambda: messagebox.showerror("下载失败", str(exc)))
        except Exception as exc:  # noqa: BLE001 - keep GUI alive and show actionable error
            self.enqueue_log(f"下载异常：{exc}")
            self.after(0, lambda: self.status_text.set("下载异常"))
            self.after(0, lambda: messagebox.showerror("下载异常", str(exc)))
        finally:
            self.after(0, self._finish_work)

    def _show_parse_result(self, candidates: list[MediaCandidate], thumbnails: dict[str, object]) -> None:
        self.candidates = candidates
        self._render_candidates(candidates, thumbnails)
        self.status_text.set(f"已解析 {len(candidates)} 个候选")
        if not candidates:
            self.enqueue_log("没有发现可选择的媒体候选。")

    def _render_candidates(self, candidates: list[MediaCandidate], thumbnails: dict[str, object]) -> None:
        self._clear_candidate_frame()
        self.candidate_vars.clear()
        self.thumbnail_images.clear()

        if not candidates:
            self._set_candidate_message("没有发现可选择的媒体候选。")
            return

        for row_index, candidate in enumerate(candidates):
            row = ttk.Frame(self.candidate_frame, padding=(8, 8, 8, 8))
            row.grid(row=row_index, column=0, sticky="ew")
            row.columnconfigure(2, weight=1)

            var = tk.BooleanVar(value=True)
            self.candidate_vars[candidate.id] = var
            ttk.Checkbutton(row, variable=var).grid(row=0, column=0, sticky="n", padx=(0, 8))

            preview = self._create_preview_widget(row, candidate, thumbnails.get(candidate.id))
            preview.grid(row=0, column=1, sticky="w", padx=(0, 10))

            label_text = (
                f"{row_index + 1}. {candidate.media_type.upper()} | {candidate.label}\n"
                f"{candidate.url}"
            )
            ttk.Label(row, text=label_text, wraplength=650, justify=tk.LEFT).grid(row=0, column=2, sticky="ew")

    def _create_preview_widget(self, parent: tk.Widget, candidate: MediaCandidate, thumbnail: object | None) -> tk.Widget:
        if thumbnail is not None and ImageTk is not None:
            photo = ImageTk.PhotoImage(thumbnail)
            self.thumbnail_images[candidate.id] = photo
            return ttk.Label(parent, image=photo)

        text = "VIDEO" if candidate.media_type == "video" else "IMAGE"
        background = "#1f2937" if candidate.media_type == "video" else "#f3f4f6"
        foreground = "#ffffff" if candidate.media_type == "video" else "#111827"
        return tk.Label(
            parent,
            text=text,
            width=16,
            height=7,
            bg=background,
            fg=foreground,
            relief=tk.SOLID,
            borderwidth=1,
        )

    def _prepare_thumbnails(self, candidates: list[MediaCandidate]) -> dict[str, object]:
        if Image is None:
            return {}

        thumbnails: dict[str, object] = {}
        for candidate in candidates:
            if candidate.media_type != "image":
                continue
            try:
                request = make_request(candidate.url)
                with urllib.request.urlopen(request, timeout=15) as response:
                    raw = response.read(5 * 1024 * 1024 + 1)
                if len(raw) > 5 * 1024 * 1024:
                    self.enqueue_log(f"缩略图过大，跳过预览：{candidate.label}")
                    continue
                image = Image.open(BytesIO(raw))
                image.thumbnail((150, 150))
                thumbnails[candidate.id] = image.copy()
            except Exception as exc:  # noqa: BLE001 - preview failure should not block download
                self.enqueue_log(f"缩略图加载失败：{candidate.label}：{exc}")
        return thumbnails

    def _set_candidate_message(self, message: str) -> None:
        self._clear_candidate_frame()
        ttk.Label(self.candidate_frame, text=message, padding=12).grid(row=0, column=0, sticky="w")

    def _clear_candidates(self) -> None:
        self.candidates = []
        self.candidate_vars.clear()
        self.thumbnail_images.clear()
        self.download_button.configure(state=tk.DISABLED)

    def _clear_candidate_frame(self) -> None:
        for child in self.candidate_frame.winfo_children():
            child.destroy()

    def _current_options(self) -> DownloadOptions:
        return DownloadOptions(
            download_images=self.download_images.get(),
            download_videos=self.download_videos.get(),
        )

    def _is_busy(self) -> bool:
        return bool(self.worker and self.worker.is_alive())

    def _set_busy(self, busy: bool, status: str) -> None:
        if busy:
            self.parse_button.configure(state=tk.DISABLED)
            self.download_button.configure(state=tk.DISABLED)
            self.status_text.set(status)
            self.progress.start(10)
            return
        self._finish_work()

    def _finish_work(self) -> None:
        self.progress.stop()
        self.parse_button.configure(state=tk.NORMAL)
        self.download_button.configure(state=tk.NORMAL if self.candidates else tk.DISABLED)


def main() -> None:
    app = DownloaderApp()
    app.mainloop()
