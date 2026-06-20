from __future__ import annotations

import html
import json
import re
import shutil
import string
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DOWNLOADS_DIR = PROJECT_ROOT / "downloads"
TOOLS_DIR = PROJECT_ROOT / "tools"
YTDLP_EXE = TOOLS_DIR / "yt-dlp.exe"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/125.0.0.0 Safari/537.36"
)

URL_RE = re.compile(r"https?://[^\s\"'<>，。；、）)\]}]+", re.IGNORECASE)
INVALID_FILENAME_CHARS = set('<>:"/\\|?*')
CONTROL_CHARS = {chr(i) for i in range(32)}


class DownloadError(RuntimeError):
    """Raised when a user-visible download step fails."""


@dataclass(frozen=True)
class DownloadedFile:
    url: str
    path: Path
    media_type: str
    bytes_written: int
    skipped: bool = False


def default_logger(message: str) -> None:
    print(message)


def extract_urls(text: str) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()
    for match in URL_RE.finditer(text or ""):
        url = match.group(0).strip().rstrip(".,;:")
        if url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def sanitize_filename(value: str, fallback: str = "media", max_length: int = 80) -> str:
    value = (value or "").strip()
    cleaned = []
    for char in value:
        if char in INVALID_FILENAME_CHARS or char in CONTROL_CHARS:
            cleaned.append("_")
        elif char in string.whitespace:
            cleaned.append("_")
        else:
            cleaned.append(char)
    name = re.sub(r"_+", "_", "".join(cleaned)).strip("._ ")
    if not name:
        name = fallback
    return name[:max_length].rstrip("._ ") or fallback


def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def make_request(url: str, method: str = "GET", headers: dict[str, str] | None = None) -> urllib.request.Request:
    request_headers = {
        "User-Agent": USER_AGENT,
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Referer": "https://www.baidu.com/",
    }
    if headers:
        request_headers.update(headers)
    return urllib.request.Request(url, headers=request_headers, method=method)


def expand_url(url: str, timeout: int = 15, logger: Callable[[str], None] = default_logger) -> str:
    try:
        request = make_request(url)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            final_url = response.geturl()
            if final_url and final_url != url:
                logger(f"短链已展开：{final_url}")
            return final_url or url
    except Exception as exc:  # noqa: BLE001 - surfaced to GUI as a recoverable warning
        logger(f"短链展开失败，将继续使用原链接：{exc}")
        return url


def fetch_text(url: str, timeout: int = 20) -> str:
    request = make_request(
        url,
        headers={
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
        content_type = response.headers.get("Content-Type", "")
    encoding = "utf-8"
    match = re.search(r"charset=([\w-]+)", content_type, re.IGNORECASE)
    if match:
        encoding = match.group(1)
    return raw.decode(encoding, errors="replace")


def normalize_escaped_url(raw_url: str) -> str:
    value = raw_url.strip().strip("\"'")
    for _ in range(3):
        value = html.unescape(value)
        value = value.replace("\\/", "/")
        value = value.replace("\\u002F", "/").replace("\\u002f", "/")
        value = value.replace("\\u0026", "&").replace("\\u0026amp;", "&")
    return value.rstrip("\\")


def extract_candidate_urls(text: str) -> list[str]:
    if not text:
        return []
    normalized = text
    for _ in range(2):
        normalized = html.unescape(normalized)
        normalized = normalized.replace("\\/", "/")
        normalized = normalized.replace("\\u002F", "/").replace("\\u002f", "/")
        normalized = normalized.replace("\\u0026", "&")

    candidates: list[str] = []
    seen: set[str] = set()
    for match in re.finditer(r"https?://[^\"'<>\\\s]+", normalized, re.IGNORECASE):
        url = normalize_escaped_url(match.group(0))
        url = url.rstrip("),.;")
        if url and url not in seen:
            seen.add(url)
            candidates.append(url)
    return candidates


def content_type_to_extension(content_type: str, fallback: str = ".bin") -> str:
    lower = (content_type or "").split(";", 1)[0].strip().lower()
    mapping = {
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/gif": ".gif",
        "video/mp4": ".mp4",
        "video/webm": ".webm",
        "video/quicktime": ".mov",
    }
    return mapping.get(lower, fallback)


def url_extension(url: str) -> str:
    path = urllib.parse.urlparse(url).path
    suffix = Path(path).suffix.lower()
    if suffix in {".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp4", ".webm", ".mov"}:
        return ".jpg" if suffix == ".jpeg" else suffix
    return ""


def media_kind_from_url(url: str) -> str | None:
    suffix = url_extension(url)
    if suffix in {".jpg", ".png", ".webp", ".gif"}:
        return "image"
    if suffix in {".mp4", ".webm", ".mov"}:
        return "video"
    return None


def media_kind_from_content_type(content_type: str) -> str | None:
    lower = (content_type or "").lower()
    if lower.startswith("image/"):
        return "image"
    if lower.startswith("video/"):
        return "video"
    return None


def safe_output_dir(root: Path, platform: str, media_id: str | None = None) -> Path:
    suffix = sanitize_filename(media_id or platform, fallback=platform, max_length=60)
    return root / platform / f"{now_stamp()}_{suffix}"


def snapshot_files(path: Path) -> set[Path]:
    if not path.exists():
        return set()
    return {p for p in path.rglob("*") if p.is_file()}


def relative_file_list(files: Iterable[Path], base: Path) -> list[str]:
    return [str(path.relative_to(base)) if path.is_relative_to(base) else str(path) for path in files]


def unique_destination(dest_dir: Path, base_name: str, extension: str) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    base = sanitize_filename(base_name, fallback="media", max_length=70)
    extension = extension if extension.startswith(".") else f".{extension}"
    candidate = dest_dir / f"{base}{extension}"
    index = 2
    while candidate.exists():
        candidate = dest_dir / f"{base}_{index}{extension}"
        index += 1
    return candidate


def download_media_url(
    url: str,
    dest_dir: Path,
    base_name: str,
    allowed_kinds: set[str],
    timeout: int = 30,
    logger: Callable[[str], None] = default_logger,
) -> DownloadedFile | None:
    guessed_kind = media_kind_from_url(url)
    request = make_request(url)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            content_type = response.headers.get("Content-Type", "")
            response_kind = media_kind_from_content_type(content_type)
            media_kind = response_kind or guessed_kind
            if media_kind not in allowed_kinds:
                logger(f"跳过非目标媒体：{url}")
                return None
            extension = url_extension(url) or content_type_to_extension(content_type)
            destination = unique_destination(dest_dir, base_name, extension)
            part_path = destination.with_suffix(destination.suffix + ".part")
            bytes_written = 0
            with part_path.open("wb") as file_obj:
                while True:
                    chunk = response.read(1024 * 256)
                    if not chunk:
                        break
                    file_obj.write(chunk)
                    bytes_written += len(chunk)
            part_path.replace(destination)
            logger(f"已保存：{destination.name} ({bytes_written} bytes)")
            return DownloadedFile(url=url, path=destination, media_type=media_kind, bytes_written=bytes_written)
    except urllib.error.HTTPError as exc:
        logger(f"下载失败 HTTP {exc.code}：{url}")
    except urllib.error.URLError as exc:
        logger(f"下载失败：{exc.reason}：{url}")
    except Exception as exc:  # noqa: BLE001 - one bad URL should not stop other media
        logger(f"下载失败：{exc}：{url}")
    return None


def copy_readme_note(dest_dir: Path) -> None:
    note = (
        "本目录由媒体下载工具创建。\n"
        "仅保存公开链接可获取的媒体内容；若下载失败，通常是平台页面变化、权限限制或链接失效。\n"
    )
    (dest_dir / "README.txt").write_text(note, encoding="utf-8")


def has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None

