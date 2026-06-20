from __future__ import annotations

import unittest

from media_downloader.platforms import DownloadOptions, XiaohongshuAdapter, find_adapter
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


if __name__ == "__main__":
    unittest.main()
