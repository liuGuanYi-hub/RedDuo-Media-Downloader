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


@dataclass(frozen=True)
class MediaCandidate:
    id: str
    url: str
    media_type: str
    platform: str
    label: str
    download_url: str
    original_url: str
    expanded_url: str
    media_id: str | None = None
    downloader: str = "direct"


class PlatformAdapter:
    name = "unknown"

    def matches(self, url: str) -> bool:
        raise NotImplementedError

    def resolve_download_url(self, original_url: str, expanded_url: str) -> str:
        return expanded_url

    def media_id(self, url: str) -> str | None:
        return None

    def parse_candidates(self, url: str, options: DownloadOptions, logger: LogFn) -> list[MediaCandidate]:
        raise NotImplementedError

    def download_selected(
        self,
        candidates: list[MediaCandidate],
        root_dir: Path,
        logger: LogFn,
    ) -> DownloadSession:
        raise NotImplementedError

    def download(self, url: str, root_dir: Path, options: DownloadOptions, logger: LogFn) -> DownloadSession:
        candidates = self.parse_candidates(url, options, logger)
        if not candidates:
            output_dir = safe_output_dir(root_dir, self.name, self.media_id(url))
            output_dir.mkdir(parents=True, exist_ok=True)
            copy_readme_note(output_dir)
            message = "未在公开页面中发现可直接下载的媒体地址。"
            logger(message)
            return DownloadSession(
                original_url=url,
                expanded_url=url,
                platform=self.name,
                media_id=self.media_id(url),
                output_dir=output_dir,
                errors=[message],
            )
        return self.download_selected(candidates, root_dir, logger)


class PublicPageAdapter(PlatformAdapter):
    cdn_hosts: tuple[str, ...] = ()
    ytdlp_selectable_fallback = False
    empty_parse_retries = 0

    def parse_candidates(self, url: str, options: DownloadOptions, logger: LogFn) -> list[MediaCandidate]:
        if not options.allowed_kinds:
            raise DownloadError("请至少选择图片或视频中的一种。")

        candidate_urls: list[str] = []
        last_error: Exception | None = None
        last_html_text = ""
        for attempt in range(self.empty_parse_retries + 1):
            if attempt == 0:
                logger("开始公开页面解析。")
            else:
                logger(f"未发现候选，重试公开页面解析 {attempt}/{self.empty_parse_retries}。")
            try:
                html_text = fetch_text(url)
            except Exception as exc:  # noqa: BLE001 - produce actionable GUI error
                last_error = exc
                continue
            last_html_text = html_text
            candidate_urls = self._media_candidates(html_text, options)
            if candidate_urls:
                break
        if not candidate_urls and last_error is not None:
            raise DownloadError(f"公开页面读取失败：{last_error}") from last_error
        if not candidate_urls:
            reason = self._empty_candidate_error(last_html_text)
            if reason:
                raise DownloadError(reason)

        candidates: list[MediaCandidate] = []
        for index, media_url in enumerate(candidate_urls, start=1):
            media_kind = media_kind_from_url(media_url) or self._kind_from_host(media_url) or "media"
            if media_kind not in options.allowed_kinds:
                continue
            candidates.append(
                MediaCandidate(
                    id="",
                    url=media_url,
                    media_type=media_kind,
                    platform=self.name,
                    label=f"{self.name} {media_kind} {index}",
                    download_url=url,
                    original_url=url,
                    expanded_url=url,
                    media_id=self.media_id(url),
                )
            )

        has_video = any(candidate.media_type == "video" for candidate in candidates)
        if (
            options.download_videos
            and self.ytdlp_selectable_fallback
            and YTDLP_EXE.exists()
            and not has_video
        ):
            candidates.append(
                MediaCandidate(
                    id="",
                    url=url,
                    media_type="video",
                    platform=self.name,
                    label=f"{self.name} yt-dlp 视频候选",
                    download_url=url,
                    original_url=url,
                    expanded_url=url,
                    media_id=self.media_id(url),
                    downloader="yt-dlp",
                )
            )

        logger(f"发现候选媒体 {len(candidates)} 个。")
        return candidates

    def _empty_candidate_error(self, page_text: str) -> str | None:
        return None

    def download_selected(
        self,
        candidates: list[MediaCandidate],
        root_dir: Path,
        logger: LogFn,
    ) -> DownloadSession:
        if not candidates:
            raise DownloadError("请先选择至少一个媒体。")

        first = candidates[0]
        output_dir = safe_output_dir(root_dir, first.platform, first.media_id)
        output_dir.mkdir(parents=True, exist_ok=True)
        copy_readme_note(output_dir)

        session = DownloadSession(
            original_url=first.original_url,
            expanded_url=first.expanded_url,
            platform=first.platform,
            media_id=first.media_id,
            output_dir=output_dir,
        )

        for index, candidate in enumerate(candidates, start=1):
            if candidate.downloader == "yt-dlp":
                logger(f"下载选中视频：{candidate.label}")
                ytdlp_files = self._download_with_ytdlp(candidate.download_url, output_dir, logger)
                session.generated_files.extend(ytdlp_files)
                if not ytdlp_files:
                    session.errors.append(f"{candidate.label} 未保存文件。")
                continue

            result = download_media_url(
                candidate.url,
                output_dir,
                f"{candidate.platform}_{index:03d}_{candidate.media_type}",
                {candidate.media_type},
                logger=logger,
            )
            if result:
                session.downloaded_files.append(result)
            else:
                session.errors.append(f"{candidate.label} 下载失败。")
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

    def _kind_from_host(self, url: str) -> str | None:
        host = urllib.parse.urlparse(url).netloc.lower()
        if "webpic" in host or "image" in host or "pic" in host:
            return "image"
        if "video" in host or "vod" in host:
            return "video"
        return None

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
    ytdlp_selectable_fallback = True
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
    empty_parse_retries = 2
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
        original_parsed = urllib.parse.urlparse(original_url)
        if (
            original_id
            and "xiaohongshu.com" in original_parsed.netloc.lower()
            and original_parsed.path.startswith("/explore/")
        ):
            return original_url
        if original_id and "xiaohongshu.com" in original_parsed.netloc.lower():
            return self._build_note_url(original_id, original_url)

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

    def _empty_candidate_error(self, page_text: str) -> str | None:
        unavailable_markers = (
            "你访问的页面不见了",
            "当前笔记暂时无法浏览",
            '"noteDetailMap":{"undefined"',
            '"currentNoteId":undefined',
        )
        if any(marker in page_text for marker in unavailable_markers):
            return (
                "小红书返回“页面不见了/笔记暂时无法浏览”，当前公开网页没有下发媒体数据。"
                "请确认笔记未删除、未设权限，或在浏览器里重新复制最新的公开分享链接。"
            )
        return None

    def _looks_like_platform_media(self, url: str) -> bool:
        parsed = urllib.parse.urlparse(url)
        host = parsed.netloc.lower()
        if not parsed.path or parsed.path == "/":
            return False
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
            if self._is_xhs_media_url(url, "sns-video") and url not in seen:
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
            if url and self._is_xhs_media_url(url, host_prefix):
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

    def _is_xhs_media_url(self, url: str, host_prefix: str) -> bool:
        parsed = urllib.parse.urlparse(url)
        return (
            parsed.netloc.lower().startswith(host_prefix)
            and bool(parsed.path)
            and parsed.path != "/"
        )


ADAPTERS: tuple[PlatformAdapter, ...] = (
    DouyinAdapter(),
    XiaohongshuAdapter(),
)


def find_adapter(url: str) -> PlatformAdapter | None:
    for adapter in ADAPTERS:
        if adapter.matches(url):
            return adapter
    return None
