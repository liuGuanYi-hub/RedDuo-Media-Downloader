from __future__ import annotations

from dataclasses import asdict, replace
from pathlib import Path
from typing import Callable

from .platforms import DownloadOptions, DownloadSession, MediaCandidate, find_adapter
from .utils import DEFAULT_DOWNLOADS_DIR, DownloadError, expand_url, extract_urls, write_json


LogFn = Callable[[str], None]


class MediaDownloader:
    def __init__(self, downloads_dir: Path = DEFAULT_DOWNLOADS_DIR, logger: LogFn | None = None):
        self.downloads_dir = Path(downloads_dir)
        self.logger = logger or (lambda message: None)

    def download_text(self, text: str, options: DownloadOptions) -> list[DownloadSession]:
        candidates = self.parse_text(text, options)
        if not candidates:
            raise DownloadError("未发现可下载媒体。")
        return self.download_candidates(candidates)

    def parse_text(self, text: str, options: DownloadOptions) -> list[MediaCandidate]:
        urls = extract_urls(text)
        if not urls:
            raise DownloadError("没有找到有效链接。")
        candidates: list[MediaCandidate] = []
        for url in urls:
            parsed = self.parse_url(url, options)
            candidates.extend(
                replace(candidate, id=f"media-{index:03d}")
                for index, candidate in enumerate(parsed, start=len(candidates) + 1)
            )
        return candidates

    def parse_url(self, url: str, options: DownloadOptions) -> list[MediaCandidate]:
        self.logger(f"处理链接：{url}")
        expanded_url = expand_url(url, logger=self.logger)
        adapter = find_adapter(expanded_url) or find_adapter(url)
        if adapter is None:
            raise DownloadError("暂不支持该链接。请提供小红书或抖音公开链接。")

        self.logger(f"识别平台：{adapter.name}")
        download_url = adapter.resolve_download_url(url, expanded_url)
        if download_url != expanded_url:
            self.logger(f"使用笔记详情页解析：{download_url}")

        media_id = adapter.media_id(download_url) or adapter.media_id(expanded_url) or adapter.media_id(url)
        candidates = adapter.parse_candidates(download_url, options, self.logger)
        return [
            replace(
                candidate,
                original_url=url,
                expanded_url=expanded_url,
                download_url=download_url,
                media_id=media_id or candidate.media_id,
            )
            for candidate in candidates
        ]

    def download_url(self, url: str, options: DownloadOptions) -> DownloadSession:
        candidates = self.parse_url(url, options)
        if not candidates:
            raise DownloadError("未发现可下载媒体。")
        return self.download_candidates(candidates)[0]

    def download_candidates(self, candidates: list[MediaCandidate]) -> list[DownloadSession]:
        if not candidates:
            raise DownloadError("请先选择至少一个媒体。")

        grouped: dict[tuple[str, str, str | None, str], list[MediaCandidate]] = {}
        for candidate in candidates:
            key = (candidate.original_url, candidate.download_url, candidate.media_id, candidate.platform)
            grouped.setdefault(key, []).append(candidate)

        sessions: list[DownloadSession] = []
        for group_candidates in grouped.values():
            first = group_candidates[0]
            adapter = find_adapter(first.download_url)
            if adapter is None:
                raise DownloadError("暂不支持该链接。请提供小红书或抖音公开链接。")

            session = adapter.download_selected(group_candidates, self.downloads_dir, self.logger)
            session.original_url = first.original_url
            session.expanded_url = first.expanded_url
            self._write_metadata(session, group_candidates)

            file_count = len(session.downloaded_files) + len(session.generated_files)
            if file_count == 0:
                self.logger("本链接未保存媒体文件，请查看上方失败原因。")
            else:
                self.logger(f"本链接完成，保存文件 {file_count} 个。")
            sessions.append(session)
        return sessions

    def _write_metadata(self, session: DownloadSession, candidates: list[MediaCandidate] | None = None) -> None:
        payload = {
            "original_url": session.original_url,
            "expanded_url": session.expanded_url,
            "platform": session.platform,
            "media_id": session.media_id,
            "output_dir": str(session.output_dir),
            "selected_candidates": [
                {
                    "id": candidate.id,
                    "url": candidate.url,
                    "media_type": candidate.media_type,
                    "label": candidate.label,
                    "downloader": candidate.downloader,
                }
                for candidate in (candidates or [])
            ],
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
