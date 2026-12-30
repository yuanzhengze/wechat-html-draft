#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import wechat_html_draft as whd  # noqa: E402


SAMPLE_HTML = """<!DOCTYPE html>
<html>
<body>
  <h1 class="article-title-preview">测试标题</h1>
  <section id="wechat-content" style="font-size:15px;">
    <p>第一段</p>
    <section style="text-align:center;">
      <img src="images/demo.png" alt="示意图" />
      <p>图注</p>
    </section>
    <p>第二段</p>
  </section>
</body>
</html>
"""


class LocalPipelineTest(unittest.TestCase):
    def test_extract_content_and_title(self) -> None:
        content = whd.extract_wechat_content(SAMPLE_HTML)
        self.assertIn('id="wechat-content"', content)
        self.assertIn("第一段", content)
        self.assertIn("第二段", content)
        self.assertNotIn("测试标题", content)
        self.assertEqual(whd.extract_title(SAMPLE_HTML), "测试标题")

    def test_replace_keeps_order(self) -> None:
        html = '<img src="images/a.png" /><img src="images/b.png" />'
        replaced = whd.replace_image_srcs(
            html,
            {
                "images/a.png": "https://mmbiz.qpic.cn/a",
                "images/b.png": "https://mmbiz.qpic.cn/b",
            },
        )
        self.assertEqual(
            whd.extract_image_srcs(replaced),
            ["https://mmbiz.qpic.cn/a", "https://mmbiz.qpic.cn/b"],
        )

    def test_wechat_url_detection(self) -> None:
        self.assertTrue(whd.is_wechat_image_url("https://mmbiz.qpic.cn/xxx"))
        self.assertFalse(whd.is_wechat_image_url("https://example.com/a.png"))
        self.assertFalse(whd.is_wechat_image_url("http://example.com/a.png"))

    def test_display_article_name(self) -> None:
        path = Path("01_第一篇_生态与差异化_公众号排版.html")
        self.assertEqual(whd.display_article_name(path), "第一篇 · 生态与差异化")

    def test_save_credentials_keeps_existing_secret(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            old_id = os.environ.get("WECHAT_APP_ID")
            old_secret = os.environ.get("WECHAT_APP_SECRET")
            try:
                os.environ["WECHAT_APP_ID"] = "wx_old"
                os.environ["WECHAT_APP_SECRET"] = "secret_old"
                saved = whd.save_credentials("wx_new", "", path=env_path)
                text = saved.read_text(encoding="utf-8")
                self.assertIn("WECHAT_APP_ID=wx_new", text)
                self.assertIn("WECHAT_APP_SECRET=secret_old", text)
            finally:
                if old_id is None:
                    os.environ.pop("WECHAT_APP_ID", None)
                else:
                    os.environ["WECHAT_APP_ID"] = old_id
                if old_secret is None:
                    os.environ.pop("WECHAT_APP_SECRET", None)
                else:
                    os.environ["WECHAT_APP_SECRET"] = old_secret

    def test_cover_matches_article(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = root / "images"
            images.mkdir()
            (images / "cover_第一篇_900x383.png").write_bytes(b"a")
            (images / "cover_第二篇_900x383.png").write_bytes(b"b")
            html = root / "02_第二篇_体验诊断与重构_公众号排版.html"
            html.write_text("<html></html>", encoding="utf-8")
            cover = whd.find_cover(html, None)
            self.assertEqual(cover.name, "cover_第二篇_900x383.png")

    def test_generic_cover_for_single_article(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = root / "images"
            images.mkdir()
            (images / "cover.png").write_bytes(b"a")
            html = root / "article.html"
            html.write_text("<html></html>", encoding="utf-8")
            self.assertEqual(whd.find_cover(html, None).name, "cover.png")

    def test_gui_rejects_cross_site_requests(self) -> None:
        import http.client
        import threading
        from http.server import ThreadingHTTPServer

        import gui_server

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), gui_server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        port = httpd.server_address[1]

        def status(method: str, path: str, headers: dict) -> int:
            conn = http.client.HTTPConnection("127.0.0.1", port)
            conn.request(method, path, body="{}" if method == "POST" else None, headers=headers)
            code = conn.getresponse().status
            conn.close()
            return code

        json_type = {"Content-Type": "application/json"}
        try:
            self.assertEqual(status("GET", "/", {}), 200)
            self.assertEqual(status("GET", "/api/bootstrap", {"Host": "evil.example"}), 403)
            self.assertEqual(status("POST", "/api/draft", {"Content-Type": "text/plain"}), 403)
            self.assertEqual(
                status("POST", "/api/draft", {**json_type, "Origin": "https://evil.example"}), 403
            )
            self.assertEqual(
                status("POST", "/api/open", {**json_type, "Origin": f"http://127.0.0.1:{port}"}), 200
            )
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_compress_oversized_png(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "big.png"
            image = Image.frombytes("RGB", (900, 900), __import__("os").urandom(900 * 900 * 3))
            image.save(src, format="PNG")
            self.assertGreaterEqual(src.stat().st_size, whd.BODY_IMAGE_LIMIT)
            out = whd.prepare_body_image(src, Path(tmp) / "out")
            self.assertLess(out.stat().st_size, whd.BODY_IMAGE_LIMIT)
            self.assertIn(whd.sniff_format(out), {"jpeg", "png"})


if __name__ == "__main__":
    unittest.main()
