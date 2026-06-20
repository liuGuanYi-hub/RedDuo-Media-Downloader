from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Callable

from .platforms import DownloadOptions, DownloadSession, find_adapter
from .utils import DEFAULT_DOWNLOADS_DIR, DownloadError, expand_url, extract_urls, write_json


LogFn = Callable[[str], None]


class MediaDownloader:
    def __init__(self, downloads_dir: Path = DEFAULT_DOWNLOADS_DIR, logger: LogFn | None = None):
        self.downloads_dir = Path(downloads_dir)
        self.logger = logger or (lambda message: None)

    def download_text(self, text: str, options: DownloadOptions) -> list[DownloadSession]:
        urls = extract_urls(text)
        if not urls:
            raise DownloadError("没有找到有效链接。")
        sessions: list[DownloadSession] = []
        for url in urls:
            sessions.append(self.download_url(url, options))
        return sessions

    def download_url(self, url: str, options: DownloadOptions) -> DownloadSession:
        self.logger(f"处理链接：{url}")
        expanded_url = expand_url(url, logger=self.logger)
        adapter = find_adapter(expanded_url) or find_adapter(url)
        if adapter is None:
            raise DownloadError("暂不支持该链接。请提供小红书或抖音公开链接。")

        self.logger(f"识别平台：{adapter.name}")
        download_url = adapter.resolve_download_url(url, expanded_url)
        if download_url != expanded_url:
            self.logger(f"使用笔记详情页解析：{download_url}")
        session = adapter.download(download_url, self.downloads_dir, options, self.logger)
        session.original_url = url
        session.expanded_url = expanded_url
        self._write_metadata(session)

        file_count = len(session.downloaded_files) + len(session.generated_files)
        if file_count == 0:
            self.logger("本链接未保存媒体文件，请查看上方失败原因。")
        else:
            self.logger(f"本链接完成，保存文件 {file_count} 个。")
        return session

    def _write_metadata(self, session: DownloadSession) -> None:
        payload = {
            "original_url": session.original_url,
            "expanded_url": session.expanded_url,
            "platform": session.platform,
            "media_id": session.media_id,
            "output_dir": str(session.output_dir),
            "downloaded_files": [
                {
                    **asdict(item),
                    "path": str(item.path),
                }
                for item in session.downloaded_files
            ],
            "generated_files": [str(path) for path in session.generated_files],
            "errors": session.errors,
        }
        write_json(session.output_dir / "metadata.json", payload)
