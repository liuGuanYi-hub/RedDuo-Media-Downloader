from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from media_downloader.core import MediaDownloader
from media_downloader.platforms import DownloadOptions, MediaCandidate, XiaohongshuAdapter, find_adapter
from media_downloader.utils import DownloadError, DownloadedFile
from media_downloader.utils import extract_candidate_urls, extract_urls, media_kind_from_url, sanitize_filename


class UtilityTests(unittest.TestCase):
    def test_extract_urls_from_share_text(self) -> None:
        text = "复制这条链接 https://v.douyin.com/abc123/ ，打开看看"
        self.assertEqual(extract_urls(text), ["https://v.douyin.com/abc123/"])

    def test_sanitize_filename_for_windows(self) -> None:
        self.assertEqual(sanitize_filename('a:b*c? "d"'), "a_b_c_d")

    def test_identify_platforms(self) -> None:
        self.assertEqual(find_adapter("https://www.douyin.com/video/123").name, "douyin")
        self.assertEqual(find_adapter("https://www.xiaohongshu.com/explore/abcdef").name, "xiaohongshu")

    def test_media_kind_from_extension(self) -> None:
        self.assertEqual(media_kind_from_url("https://example.com/a.mp4?x=1"), "video")
        self.assertEqual(media_kind_from_url("https://example.com/a.webp"), "image")

    def test_extract_candidate_urls_unescapes_json_style_urls(self) -> None:
        text = r'{"url":"https:\/\/sns-webpic-qc.xhscdn.com\/abc\/image.webp?x=1\u0026y=2"}'
        self.assertEqual(
            extract_candidate_urls(text),
            ["https://sns-webpic-qc.xhscdn.com/abc/image.webp?x=1&y=2"],
        )

    def test_xiaohongshu_prefers_note_image_list(self) -> None:
        page = (
            r'"imageList":[{'
            r'"urlDefault":"http:\u002F\u002Fsns-webpic-qc.xhscdn.com\u002F20260620\u002Freal\u002F1040!nd_dft_wlteh_jpg_3",'
            r'"urlPre":"http:\u002F\u002Fsns-webpic-qc.xhscdn.com\u002F20260620\u002Fpreview\u002F1040!nd_prv_wlteh_jpg_3",'
            r'"infoList":[{"imageScene":"WB_PRV","url":"http:\u002F\u002Fsns-webpic-qc.xhscdn.com\u002F20260620\u002Fpreview\u002F1040!nd_prv_wlteh_jpg_3"}]'
            r"}]"
            r'"avatar":"https:\u002F\u002Fsns-avatar-qc.xhscdn.com\u002Favatar\u002Fabc"'
        )
        urls = XiaohongshuAdapter()._media_candidates(page, DownloadOptions(download_images=True, download_videos=False))

        self.assertEqual(
            urls,
            ["http://sns-webpic-qc.xhscdn.com/20260620/real/1040!nd_dft_wlteh_jpg_3"],
        )

    def test_xiaohongshu_fallback_excludes_page_assets(self) -> None:
        page = (
            "https://fe-platform.xhscdn.com/platform/loading.png "
            "https://fe-static.xhscdn.com/formula-static/app.js "
            "http://sns-webpic-qc.xhscdn.com/20260620/real/1040!nd_dft_wlteh_jpg_3"
        )
        urls = XiaohongshuAdapter()._media_candidates(page, DownloadOptions(download_images=True, download_videos=False))

        self.assertEqual(
            urls,
            ["http://sns-webpic-qc.xhscdn.com/20260620/real/1040!nd_dft_wlteh_jpg_3"],
        )

    def test_xiaohongshu_video_fallback_excludes_cdn_root_hosts(self) -> None:
        page = "https://sns-video-qc.xhscdn.com https://sns-video-hw.xhscdn.net"
        urls = XiaohongshuAdapter()._media_candidates(page, DownloadOptions(download_images=True, download_videos=True))

        self.assertEqual(urls, [])

    def test_xiaohongshu_parse_retries_when_first_response_has_no_candidates(self) -> None:
        page = (
            r'"imageList":[{'
            r'"urlDefault":"http:\u002F\u002Fsns-webpic-qc.xhscdn.com\u002F20260620\u002Fretry\u002F1040!nd_dft_wlteh_jpg_3"'
            r"}]"
        )
        adapter = XiaohongshuAdapter()

        with patch("media_downloader.platforms.fetch_text", side_effect=["", page]) as fetch_text_mock:
            candidates = adapter.parse_candidates(
                "https://www.xiaohongshu.com/explore/6a3695b3000000000f017bf7",
                DownloadOptions(download_images=True, download_videos=False),
                logger=lambda message: None,
            )

        self.assertEqual(fetch_text_mock.call_count, 2)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].media_type, "image")

    def test_xiaohongshu_resolve_download_url_keeps_detail_page(self) -> None:
        adapter = XiaohongshuAdapter()
        original = "https://www.xiaohongshu.com/explore/6a3695b3000000000f017bf7?xsec_token=abc&xsec_source=pc_feed"
        expanded = "https://www.xiaohongshu.com/explore?target_note_id=6a3695b3000000000f017bf7"

        self.assertEqual(adapter.resolve_download_url(original, expanded), original)

    def test_xiaohongshu_resolve_download_url_rebuilds_target_note_page(self) -> None:
        adapter = XiaohongshuAdapter()
        original = "https://xhslink.com/a/b"
        expanded = (
            "https://www.xiaohongshu.com/explore?"
            "target_note_id=6a3695b3000000000f017bf7&xsec_token=abc%3D&xsec_source=pc_feed"
        )

        self.assertEqual(
            adapter.resolve_download_url(original, expanded),
            "https://www.xiaohongshu.com/explore/6a3695b3000000000f017bf7?xsec_token=abc%3D&xsec_source=pc_feed",
        )

    def test_xiaohongshu_resolve_download_url_rebuilds_discovery_item_page(self) -> None:
        adapter = XiaohongshuAdapter()
        original = (
            "https://www.xiaohongshu.com/discovery/item/6a3562b0000000000702d773?"
            "source=webshare&xsec_token=abc%3D&xsec_source=pc_share"
        )
        expanded = "https://www.xiaohongshu.com/404?source=note&noteId=6a3562b0000000000702d773"

        self.assertEqual(
            adapter.resolve_download_url(original, expanded),
            "https://www.xiaohongshu.com/explore/6a3562b0000000000702d773?xsec_token=abc%3D&xsec_source=pc_share",
        )

    def test_xiaohongshu_parse_raises_clear_error_for_unavailable_note(self) -> None:
        adapter = XiaohongshuAdapter()
        page = '<title>小红书 - 你访问的页面不见了</title>"noteDetailMap":{"undefined":{}}'

        with patch("media_downloader.platforms.fetch_text", return_value=page):
            with self.assertRaisesRegex(DownloadError, "页面不见了"):
                adapter.parse_candidates(
                    "https://www.xiaohongshu.com/explore/6a3562b0000000000702d773",
                    DownloadOptions(download_images=True, download_videos=True),
                    logger=lambda message: None,
                )

    def test_parse_candidates_does_not_create_download_directory(self) -> None:
        page = (
            r'"imageList":[{'
            r'"urlDefault":"http:\u002F\u002Fsns-webpic-qc.xhscdn.com\u002F20260620\u002Fone\u002F1040!nd_dft_wlteh_jpg_3"'
            r"}]"
        )
        output_root = Path("__parse_should_not_create__")
        downloader = MediaDownloader(output_root)

        with (
            patch("media_downloader.core.expand_url", side_effect=lambda url, logger: url),
            patch("media_downloader.platforms.fetch_text", return_value=page),
        ):
            candidates = downloader.parse_text(
                "https://www.xiaohongshu.com/explore/6a3695b3000000000f017bf7",
                DownloadOptions(download_images=True, download_videos=False),
            )

        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].media_type, "image")
        self.assertFalse(output_root.exists())

    def test_download_candidates_downloads_only_selected_items(self) -> None:
        def fake_download_media_url(url, dest_dir, base_name, allowed_kinds, logger):
            dest_dir.mkdir(parents=True, exist_ok=True)
            path = dest_dir / f"{base_name}.jpg"
            path.write_bytes(url.encode("utf-8"))
            return DownloadedFile(
                url=url,
                path=path,
                media_type=next(iter(allowed_kinds)),
                bytes_written=path.stat().st_size,
            )

        selected = MediaCandidate(
            id="media-001",
            url="http://sns-webpic-qc.xhscdn.com/one.jpg",
            media_type="image",
            platform="xiaohongshu",
            label="selected",
            download_url="https://www.xiaohongshu.com/explore/6a3695b3000000000f017bf7",
            original_url="https://www.xiaohongshu.com/explore/6a3695b3000000000f017bf7",
            expanded_url="https://www.xiaohongshu.com/explore/6a3695b3000000000f017bf7",
            media_id="6a3695b3000000000f017bf7",
        )
        unselected = MediaCandidate(
            id="media-002",
            url="http://sns-webpic-qc.xhscdn.com/two.jpg",
            media_type="image",
            platform="xiaohongshu",
            label="unselected",
            download_url=selected.download_url,
            original_url=selected.original_url,
            expanded_url=selected.expanded_url,
            media_id=selected.media_id,
        )

        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp_dir:
            downloader = MediaDownloader(Path(tmp_dir))
            with patch("media_downloader.platforms.download_media_url", side_effect=fake_download_media_url):
                sessions = downloader.download_candidates([selected])

            self.assertEqual(len(sessions), 1)
            self.assertEqual(len(sessions[0].downloaded_files), 1)
            self.assertIn("one.jpg", sessions[0].downloaded_files[0].path.read_text(encoding="utf-8"))
            self.assertNotIn("two.jpg", sessions[0].downloaded_files[0].path.read_text(encoding="utf-8"))
            self.assertFalse(any("unselected" in str(path) for path in Path(tmp_dir).rglob("*")))


if __name__ == "__main__":
    unittest.main()
