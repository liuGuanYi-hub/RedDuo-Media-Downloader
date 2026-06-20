from __future__ import annotations

import json
import re
import subprocess
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .utils import (
    DownloadedFile,
    DownloadError,
    YTDLP_EXE,
    copy_readme_note,
    download_media_url,
    extract_candidate_urls,
    fetch_text,
    media_kind_from_url,
    normalize_escaped_url,
    safe_output_dir,
    snapshot_files,
)


LogFn = Callable[[str], None]


@dataclass(frozen=True)
class DownloadOptions:
    download_images: bool = True
    download_videos: bool = True

    @property
    def allowed_kinds(self) -> set[str]:
        kinds: set[str] = set()
        if self.download_images:
            kinds.add("image")
        if self.download_videos:
            kinds.add("video")
        return kinds


@dataclass
class DownloadSession:
    original_url: str
    expanded_url: str
    platform: str
    output_dir: Path
    media_id: str | None = None
    downloaded_files: list[DownloadedFile] = field(default_factory=list)
    generated_files: list[Path] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


class PlatformAdapter:
    name = "unknown"

    def matches(self, url: str) -> bool:
        raise NotImplementedError

    def resolve_download_url(self, original_url: str, expanded_url: str) -> str:
        return expanded_url

    def media_id(self, url: str) -> str | None:
        return None

    def download(self, url: str, root_dir: Path, options: DownloadOptions, logger: LogFn) -> DownloadSession:
        raise NotImplementedError


class PublicPageAdapter(PlatformAdapter):
    cdn_hosts: tuple[str, ...] = ()

    def download(self, url: str, root_dir: Path, options: DownloadOptions, logger: LogFn) -> DownloadSession:
        output_dir = safe_output_dir(root_dir, self.name, self.media_id(url))
        output_dir.mkdir(parents=True, exist_ok=True)
        copy_readme_note(output_dir)

        session = DownloadSession(
            original_url=url,
            expanded_url=url,
            platform=self.name,
            media_id=self.media_id(url),
            output_dir=output_dir,
        )

        if not options.allowed_kinds:
            raise DownloadError("请至少选择图片或视频中的一种。")

        if options.download_videos:
            ytdlp_files = self._download_with_ytdlp(url, output_dir, logger)
            session.generated_files.extend(ytdlp_files)
            if ytdlp_files:
                logger("yt-dlp 下载完成。")

        logger("开始公开页面解析。")
        try:
            html_text = fetch_text(url)
        except Exception as exc:  # noqa: BLE001 - produce actionable GUI error
            message = f"公开页面读取失败：{exc}"
            logger(message)
            session.errors.append(message)
            return session

        candidate_urls = self._media_candidates(html_text, options)
        if not candidate_urls:
            message = "未在公开页面中发现可直接下载的媒体地址。"
            logger(message)
            session.errors.append(message)
            return session

        logger(f"发现候选媒体地址 {len(candidate_urls)} 个。")
        for index, media_url in enumerate(candidate_urls, start=1):
            media_kind = media_kind_from_url(media_url) or "media"
            result = download_media_url(
                media_url,
                output_dir,
                f"{self.name}_{index:03d}_{media_kind}",
                options.allowed_kinds,
                logger=logger,
            )
            if result:
                session.downloaded_files.append(result)
        return session

    def _media_candidates(self, page_text: str, options: DownloadOptions) -> list[str]:
        allowed = options.allowed_kinds
        candidates: list[str] = []
        seen: set[str] = set()
        for url in extract_candidate_urls(page_text):
            if url in seen:
                continue
            if not self._looks_like_platform_media(url):
                continue
            kind = media_kind_from_url(url)
            if kind and kind not in allowed:
                continue
            seen.add(url)
            candidates.append(url)
        return candidates

    def _looks_like_platform_media(self, url: str) -> bool:
        parsed = urllib.parse.urlparse(url)
        host = parsed.netloc.lower()
        if any(cdn_host in host for cdn_host in self.cdn_hosts):
            return True
        return media_kind_from_url(url) is not None

    def _download_with_ytdlp(self, url: str, output_dir: Path, logger: LogFn) -> list[Path]:
        if not YTDLP_EXE.exists():
            logger("未找到 tools\\yt-dlp.exe，跳过 yt-dlp，使用公开页面解析。")
            return []

        before = snapshot_files(output_dir)
        command = [
            str(YTDLP_EXE),
            "--ignore-config",
            "--no-cache-dir",
            "--no-playlist",
            "--no-mtime",
            "--write-info-json",
            "-P",
            str(output_dir),
            "-o",
            "%(title).80B_%(id)s.%(ext)s",
            url,
        ]
        logger("调用 yt-dlp 下载视频/可识别媒体。")
        process = subprocess.Popen(
            command,
            cwd=str(output_dir),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert process.stdout is not None
        for line in process.stdout:
            logger(line.rstrip())
        return_code = process.wait()
        after = snapshot_files(output_dir)
        new_files = sorted(after - before)
        if return_code != 0:
            logger(f"yt-dlp 返回非零退出码：{return_code}")
        return [path for path in new_files if not path.name.endswith(".part")]


class DouyinAdapter(PublicPageAdapter):
    name = "douyin"
    cdn_hosts = (
        "douyinpic.com",
        "douyinvod.com",
        "douyinstatic.com",
        "pstatp.com",
        "byteimg.com",
        "byteoversea.com",
        "snssdk.com",
    )

    def matches(self, url: str) -> bool:
        host = urllib.parse.urlparse(url).netloc.lower()
        return any(part in host for part in ("douyin.com", "iesdouyin.com", "amemv.com"))

    def media_id(self, url: str) -> str | None:
        patterns = [
            r"/video/(\d+)",
            r"/note/(\d+)",
            r"/share/video/(\d+)",
            r"modal_id=(\d+)",
            r"aweme_id=(\d+)",
        ]
        for pattern in patterns:
            match = re.search(pattern, url)
            if match:
                return match.group(1)
        return None


class XiaohongshuAdapter(PublicPageAdapter):
    name = "xiaohongshu"
    cdn_hosts = (
        "xhscdn.com",
        "xhscdn.net",
        "sns-webpic",
        "sns-video",
    )

    def matches(self, url: str) -> bool:
        host = urllib.parse.urlparse(url).netloc.lower()
        return any(part in host for part in ("xiaohongshu.com", "xhslink.com", "xhscdn.com"))

    def resolve_download_url(self, original_url: str, expanded_url: str) -> str:
        original_id = self.media_id(original_url)
        if original_id and "xiaohongshu.com" in urllib.parse.urlparse(original_url).netloc.lower():
            return original_url

        expanded_id = self.media_id(expanded_url)
        if expanded_id:
            return self._build_note_url(expanded_id, expanded_url)
        return expanded_url

    def media_id(self, url: str) -> str | None:
        patterns = [
            r"/explore/([0-9a-fA-F]+)",
            r"/discovery/item/([0-9a-fA-F]+)",
            r"note_id=([0-9a-fA-F]+)",
            r"target_note_id=([0-9a-fA-F]+)",
            r"item/([0-9a-fA-F]+)",
        ]
        for pattern in patterns:
            match = re.search(pattern, url)
            if match:
                return match.group(1)
        return None

    def _build_note_url(self, note_id: str, source_url: str) -> str:
        parsed = urllib.parse.urlparse(source_url)
        query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        next_query: dict[str, str] = {}
        for key in ("xsec_token", "xsec_source"):
            values = query.get(key)
            if values:
                next_query[key] = values[0]
        query_string = urllib.parse.urlencode(next_query)
        base = f"https://www.xiaohongshu.com/explore/{note_id}"
        return f"{base}?{query_string}" if query_string else base

    def _media_candidates(self, page_text: str, options: DownloadOptions) -> list[str]:
        candidates: list[str] = []
        seen: set[str] = set()

        if options.download_images:
            for url in self._extract_note_image_urls(page_text):
                if url not in seen:
                    seen.add(url)
                    candidates.append(url)

        if options.download_videos:
            for url in self._extract_note_video_urls(page_text):
                if url not in seen:
                    seen.add(url)
                    candidates.append(url)

        if candidates:
            return candidates

        # Fallback for page variants where the structured note state is missing.
        # Keep this narrow so UI assets from fe-static/fe-platform are not saved.
        for url in extract_candidate_urls(page_text):
            if url in seen:
                continue
            if not self._looks_like_platform_media(url):
                continue
            kind = media_kind_from_url(url)
            if kind and kind not in options.allowed_kinds:
                continue
            seen.add(url)
            candidates.append(url)
        return candidates

    def _looks_like_platform_media(self, url: str) -> bool:
        parsed = urllib.parse.urlparse(url)
        host = parsed.netloc.lower()
        return host.startswith("sns-webpic") or host.startswith("sns-video")

    def _extract_note_image_urls(self, page_text: str) -> list[str]:
        urls: list[str] = []
        seen: set[str] = set()
        for image_list in self._extract_json_arrays(page_text, "imageList"):
            for image_item in image_list:
                if not isinstance(image_item, dict):
                    continue
                url = self._best_xhs_image_url(image_item)
                if url and url not in seen:
                    seen.add(url)
                    urls.append(url)
        return urls

    def _best_xhs_image_url(self, image_item: dict) -> str | None:
        for key in ("urlDefault", "url", "urlPre"):
            url = self._clean_media_url(image_item.get(key))
            if url and "sns-webpic" in urllib.parse.urlparse(url).netloc.lower():
                return url

        info_list = image_item.get("infoList")
        if isinstance(info_list, list):
            preferred_scenes = ("WB_DFT", "CRD_WM_WEBP", "WB_PRV")
            for scene in preferred_scenes:
                for item in info_list:
                    if not isinstance(item, dict) or item.get("imageScene") != scene:
                        continue
                    url = self._clean_media_url(item.get("url"))
                    if url and "sns-webpic" in urllib.parse.urlparse(url).netloc.lower():
                        return url
            for item in info_list:
                if not isinstance(item, dict):
                    continue
                url = self._clean_media_url(item.get("url"))
                if url and "sns-webpic" in urllib.parse.urlparse(url).netloc.lower():
                    return url
        return None

    def _extract_note_video_urls(self, page_text: str) -> list[str]:
        urls: list[str] = []
        seen: set[str] = set()
        for video_list in self._extract_json_arrays(page_text, "videoList"):
            for video_item in video_list:
                for url in self._walk_media_urls(video_item, host_prefix="sns-video"):
                    if url not in seen:
                        seen.add(url)
                        urls.append(url)
        for url in extract_candidate_urls(page_text):
            parsed = urllib.parse.urlparse(url)
            if parsed.netloc.lower().startswith("sns-video") and url not in seen:
                seen.add(url)
                urls.append(url)
        return urls

    def _extract_json_arrays(self, page_text: str, key: str) -> list[list]:
        arrays: list[list] = []
        pattern = re.compile(rf'"{re.escape(key)}"\s*:\s*\[', re.IGNORECASE)
        for match in pattern.finditer(page_text):
            start = page_text.find("[", match.start())
            array_text = self._balanced_json_value(page_text, start, "[", "]")
            if not array_text:
                continue
            try:
                parsed = json.loads(array_text)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, list):
                arrays.append(parsed)
        return arrays

    def _balanced_json_value(self, text: str, start: int, open_char: str, close_char: str) -> str | None:
        if start < 0 or start >= len(text) or text[start] != open_char:
            return None
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(text)):
            char = text[index]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == open_char:
                depth += 1
            elif char == close_char:
                depth -= 1
                if depth == 0:
                    return text[start : index + 1]
        return None

    def _walk_media_urls(self, value: object, host_prefix: str) -> list[str]:
        urls: list[str] = []
        if isinstance(value, dict):
            for nested in value.values():
                urls.extend(self._walk_media_urls(nested, host_prefix))
        elif isinstance(value, list):
            for nested in value:
                urls.extend(self._walk_media_urls(nested, host_prefix))
        elif isinstance(value, str):
            url = self._clean_media_url(value)
            if url and urllib.parse.urlparse(url).netloc.lower().startswith(host_prefix):
                urls.append(url)
        return urls

    def _clean_media_url(self, value: object) -> str | None:
        if not isinstance(value, str) or not value:
            return None
        url = normalize_escaped_url(value)
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return None
        return url


ADAPTERS: tuple[PlatformAdapter, ...] = (
    DouyinAdapter(),
    XiaohongshuAdapter(),
)


def find_adapter(url: str) -> PlatformAdapter | None:
    for adapter in ADAPTERS:
        if adapter.matches(url):
            return adapter
    return None
