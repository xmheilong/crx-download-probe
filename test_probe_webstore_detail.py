#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_webstore_detail 本地测试：本地 HTTP 假服务，不联网。"""
import gzip
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import probe_webstore_detail as P

SAMPLE_HTML = """<!doctype html>
<html><head>
<title>Tampermonkey - Chrome Web Store</title>
<link rel="canonical" href="https://chromewebstore.google.com/detail/tampermonkey/abcdefghijklmnopabcdefghijklmnop">
<meta name="description" content="The world's most popular userscript manager">
<meta itemprop="ratingValue" content="4.7">
<script type="application/ld+json">
{"@type":"Product","name":"Tampermonkey","aggregateRating":{"@type":"AggregateRating","ratingValue":"4.7","ratingCount":"123456"},"datePublished":"2010-05-25","dateModified":"2024-11-01","softwareVersion":"5.3.3"}
</script>
<script nonce="secret-nonce">AF_initDataCallback({key: 'ds:1', data: [1,2,3]});</script>
</head><body>
<h1>Tampermonkey</h1>
<div>4.7 (123K ratings)</div>
<div>10,000,000 users</div>
<div>Version 5.3.3</div>
<div>Updated November 1, 2024</div>
<p>ranking context should not appear normally</p>
</body></html>
"""

PLAIN_HTML = """<!doctype html>
<html><head><title>Plain Extension</title></head>
<body>
<div>4.2 (2,345 ratings)</div>
<div>123,456 users</div>
<div>Version 1.2.3.4</div>
<div>Updated March 15, 2025</div>
</body></html>
"""

DS0_ID = "abcdefghijklmnopabcdefghijklmnop"
LISTING_OTHER_ID = "ponmlkjihgfedcbaponmlkjihgfedcba"

_ds0_rows = [None] * 17
_ds0_rows[0] = [
    DS0_ID, "icon-url", "Tampermonkey", 4.806588299617277, 73154, None,
    "Change the web at will with userscripts", "http://tampermonkey.net/",
    1, 1, None, ["productivity/workflow", None, 4], 1, 1, 12000000, 1, None,
    [1274803424, 660000000], "{}", "Tampermonkey",
]
_ds0_rows[10] = [
    "support@tampermonkey.net", None, None, None, None, "Jan Biniok",
    None, None, None, None, "ue466e97a9378f3e2afb78b19f4dabfe8",
]
_ds0_rows[13] = "5.5.1"
_ds0_rows[14] = [1791126361, 959127000]
_ds0_rows[15] = "1.64MiB"
_ds0_rows[16] = ["Deutsch", "English"]

DS0_HTML = (
    "<!doctype html><html><head><title>Tampermonkey - Chrome Web Store</title></head>"
    "<body><div>4.8 out of 5</div><div>73.2K ratings</div>"
    "<script>AF_initDataCallback({key: 'ds:0', hash: '2', data:"
    + json.dumps(_ds0_rows, ensure_ascii=False)
    + ", sideChannel: {}});</script></body></html>"
)

LISTING_HTML = (
    "<!doctype html><html><body><script>"
    "AF_initDataCallback({key: 'ds:0', data:[['" + LISTING_OTHER_ID + "'],['"
    + DS0_ID + "']]});</script></body></html>"
)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def _send(self, code, body=b"", content_type="text/html; charset=utf-8",
              headers=None, encoding=None):
        if encoding == "gzip" and body:
            body = gzip.compress(body)
            headers = dict(headers or {})
            headers["Content-Encoding"] = "gzip"
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        base = self.server.base_url
        if path == "/detail/new-id":
            self._send(200, SAMPLE_HTML.encode())
        elif path == "/detail/plain-id":
            self._send(200, PLAIN_HTML.encode())
        elif path == "/detail/gzip-id":
            self._send(200, SAMPLE_HTML.encode(), encoding="gzip")
        elif path == "/detail/redirect-id":
            self._send(302, headers={"Location": base + "/detail/new-id"})
        elif path == "/detail/fallback-id":
            self._send(404, b"not found", content_type="text/plain")
        elif path == "/detail/ok-fallback-id":
            self._send(200, PLAIN_HTML.encode())
        elif path == "/detail/500-id":
            self._send(500, b"server error", content_type="text/plain")
        elif path == "/detail/challenge-id":
            self._send(200, b"<html><body>Please complete the CAPTCHA to continue</body></html>")
        elif path == "/detail/huge-id":
            self._send(200, b"<html><body>" + b"A" * 4096 + b"</body></html>")
        elif path == "/detail/" + DS0_ID:
            self._send(200, DS0_HTML.encode())
        elif path == "/category/productivity/workflow":
            self._send(200, LISTING_HTML.encode())
        else:
            self._send(404, b"not found", content_type="text/plain")


class _ServerMixin:
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.base_url = "http://127.0.0.1:{}".format(cls.server.server_port)
        cls.server.base_url = cls.base_url
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    @property
    def templates(self):
        return [self.base_url + "/detail/{chrome_id}"]


class UrlTest(unittest.TestCase):
    def test_build_detail_urls_default(self):
        urls = P.build_detail_urls("abc")
        self.assertEqual(len(urls), 2)
        self.assertIn("chromewebstore.google.com/detail/abc", urls[0])
        self.assertIn("chrome.google.com/webstore/detail/abc", urls[1])

    def test_build_detail_urls_empty(self):
        with self.assertRaises(ValueError):
            P.build_detail_urls(" ")


class FetchTest(_ServerMixin, unittest.TestCase):
    def test_fetch_ok(self):
        info, body = P.fetch_page(self.base_url + "/detail/new-id", timeout=10)
        self.assertTrue(info["ok"], info)
        self.assertEqual(info["status"], 200)
        self.assertEqual(info["htmlBytes"], len(SAMPLE_HTML))
        self.assertIn(b"Tampermonkey", body)
        self.assertIsNotNone(info["headersMs"])
        self.assertIsNotNone(info["elapsedMs"])

    def test_gzip_decoded(self):
        info, body = P.fetch_page(self.base_url + "/detail/gzip-id", timeout=10)
        self.assertTrue(info["ok"], info)
        self.assertEqual(info["contentEncoding"], "gzip")
        self.assertEqual(info["htmlBytes"], len(SAMPLE_HTML))
        self.assertIn(b"Tampermonkey", body)

    def test_redirect_recorded(self):
        info, _ = P.fetch_page(self.base_url + "/detail/redirect-id", timeout=10)
        self.assertTrue(info["ok"], info)
        self.assertEqual(info["finalUrl"], self.base_url + "/detail/new-id")
        self.assertEqual(len(info["redirects"]), 1)
        self.assertEqual(info["redirects"][0]["status"], 302)

    def test_http_404(self):
        info, body = P.fetch_page(self.base_url + "/detail/fallback-id", timeout=10)
        self.assertFalse(info["ok"])
        self.assertEqual(info["status"], 404)
        self.assertEqual(body, b"")
        self.assertIn("HTTP 404", info["error"])

    def test_max_bytes_truncates(self):
        info, body = P.fetch_page(self.base_url + "/detail/huge-id", timeout=10, max_bytes=100)
        self.assertTrue(info["ok"], info)
        self.assertTrue(info["truncatedByLimit"])
        self.assertEqual(len(body), 100)


class ExtractTest(unittest.TestCase):
    def test_extract_jsonld_and_fields(self):
        f = P.extract_fields(SAMPLE_HTML)
        self.assertEqual(f["title"], "Tampermonkey - Chrome Web Store")
        self.assertTrue(f["canonical"].endswith("/detail/tampermonkey/abcdefghijklmnopabcdefghijklmnop"))
        self.assertEqual(len(f["jsonLd"]), 1)
        self.assertEqual(f["jsonLd"][0]["name"], "Tampermonkey")
        self.assertEqual(f["jsonLdErrors"], [])
        self.assertEqual(f["afInitKeys"], ["ds:1"])
        self.assertFalse(f["challengeSuspect"])
        self.assertTrue(f["meta"].get("name:description"))
        ext = f["extracted"]
        self.assertEqual(ext.get("ratingValue"), "4.7")
        self.assertEqual(ext.get("ratingCount"), "123456")
        self.assertEqual(ext.get("ratingText"), "4.7 (123K ratings)")
        self.assertEqual(ext.get("usersText"), "10,000,000 users")
        self.assertEqual(ext.get("version"), "5.3.3")
        self.assertEqual(ext.get("updatedText"), "November 1, 2024")
        self.assertEqual(ext.get("publishedText"), "2010-05-25")

    def test_extract_plain_text_fields(self):
        f = P.extract_fields(PLAIN_HTML)
        ext = f["extracted"]
        self.assertEqual(ext.get("ratingText"), "4.2 (2,345 ratings)")
        self.assertEqual(ext.get("usersText"), "123,456 users")
        self.assertIn("1.2.3", ext.get("version", ""))
        self.assertEqual(ext.get("updatedText"), "March 15, 2025")

    def test_extract_rank_signal_captured(self):
        f = P.extract_fields("<html><body>#3 in Productivity ranking</body></html>")
        self.assertTrue(f["evidence"]["rank"])
        self.assertIn("ranking", f["evidence"]["rank"][0]["match"].lower())

    def test_challenge_suspect(self):
        f = P.extract_fields("<html><body>Please complete the CAPTCHA</body></html>")
        self.assertTrue(f["challengeSuspect"])

    def test_extract_ds0_structured(self):
        f = P.extract_fields(DS0_HTML)
        st = f["structured"]
        self.assertIsNotNone(st)
        self.assertEqual(st["id"], DS0_ID)
        self.assertEqual(st["name"], "Tampermonkey")
        self.assertEqual(st["ratingRaw"], 4.806588299617277)
        self.assertEqual(st["ratingDisplay"], 4.8)
        self.assertEqual(st["ratingCount"], 73154)
        self.assertEqual(st["users"], 12000000)
        self.assertEqual(st["version"], "5.5.1")
        self.assertEqual(st["updatedIso"], "2026-10-04")
        self.assertEqual(st["size"], "1.64MiB")
        self.assertEqual(st["categoryPath"], "productivity/workflow")
        self.assertEqual(st["publisher"], "Jan Biniok")
        self.assertEqual(st["languages"], ["Deutsch", "English"])
        ext = f["extracted"]
        self.assertEqual(ext["ratingValue"], "4.8")
        self.assertEqual(ext["ratingCount"], "73154")
        self.assertEqual(ext["usersCount"], "12000000")
        self.assertEqual(ext["version"], "5.5.1")
        self.assertEqual(ext["updatedText"], "2026-10-04")
        self.assertEqual(ext["categoryPath"], "productivity/workflow")

    def test_extract_ds0_absent(self):
        f = P.extract_fields(PLAIN_HTML)
        self.assertIsNone(f["structured"])

    def test_extract_listing_ids_order(self):
        ids = P.extract_listing_ids(LISTING_HTML)
        self.assertEqual(ids, [LISTING_OTHER_ID, DS0_ID])

    def test_extract_listing_ids_prefers_data_item_id(self):
        html = (
            "<div>noise " + DS0_ID + "</div>"
            "<div data-item-id='" + LISTING_OTHER_ID + "'></div>"
            "<div data-item-id='" + DS0_ID + "'></div>"
            "<div data-item-id='" + LISTING_OTHER_ID + "'></div>"
        )
        ids = P.extract_listing_ids(html)
        self.assertEqual(ids, [LISTING_OTHER_ID, DS0_ID])


class ProbeTest(_ServerMixin, unittest.TestCase):
    def test_probe_ok_and_pages_saved(self):
        with tempfile.TemporaryDirectory() as td:
            report = P.probe_webstore_details(
                ["new-id"], templates=self.templates, timeout=10, pages_dir=td)
            self.assertEqual(report["summary"]["ok"], 1)
            self.assertEqual(report["summary"]["failed"], 0)
            item = report["results"][0]
            self.assertTrue(item["ok"])
            self.assertEqual(item["fields"]["extracted"]["ratingValue"], "4.7")
            saved = item["page"]["savedPage"]
            self.assertTrue(os.path.isfile(saved))
            with open(saved, "rb") as f:
                self.assertEqual(f.read(), SAMPLE_HTML.encode())
            md = P.summary_markdown(report)
            self.assertIn("new-id", md)
            self.assertIn("ok=1", md)

    def test_fallback_to_second_template(self):
        templates = [
            self.base_url + "/missing/{chrome_id}",
            self.base_url + "/detail/{chrome_id}",
        ]
        report = P.probe_webstore_details(
            ["new-id"], templates=templates, timeout=10, keep_pages=False)
        item = report["results"][0]
        self.assertTrue(item["ok"])
        self.assertEqual(len(item["attempts"]), 2)
        self.assertEqual(item["attempts"][0]["status"], 404)
        self.assertEqual(item["usedUrl"], self.base_url + "/detail/new-id")

    def test_all_failed_honest(self):
        report = P.probe_webstore_details(
            ["500-id"], templates=self.templates, timeout=10, keep_pages=False)
        item = report["results"][0]
        self.assertFalse(item["ok"])
        self.assertEqual(report["summary"]["failed"], 1)
        self.assertIn("全部候选 URL 抓取失败", item["error"])

    def test_challenge_counted(self):
        report = P.probe_webstore_details(
            ["challenge-id"], templates=self.templates, timeout=10, keep_pages=False)
        self.assertEqual(report["summary"]["challengeSuspect"], 1)

    def test_structured_and_category_probe(self):
        with tempfile.TemporaryDirectory() as td:
            report = P.probe_webstore_details(
                [DS0_ID], templates=self.templates, timeout=10,
                category_templates=[self.base_url + "/category/{category_path}"],
                pages_dir=td, probe_categories=True,
            )
            item = report["results"][0]
            self.assertTrue(item["ok"])
            self.assertEqual(item["fields"]["extracted"]["ratingCount"], "73154")
            cat = item["category"]
            self.assertTrue(cat["ok"], cat)
            self.assertEqual(cat["categoryPath"], "productivity/workflow")
            self.assertEqual(cat["samplePosition"], 2)
            self.assertEqual(cat["uniqueIdCount"], 2)
            self.assertEqual(cat["sampleIdOccurrences"], 1)
            self.assertTrue(os.path.isfile(cat["savedPage"]))
            self.assertEqual(report["summary"]["categoryProbed"], 1)
            self.assertEqual(report["summary"]["categoryFoundSample"], 1)
            md = P.summary_markdown(report)
            self.assertIn("2 / 2", md)

    def test_category_probe_disabled(self):
        report = P.probe_webstore_details(
            [DS0_ID], templates=self.templates, timeout=10,
            category_templates=[self.base_url + "/category/{category_path}"],
            probe_categories=False, keep_pages=False,
        )
        self.assertIsNone(report["results"][0]["category"])
        self.assertEqual(report["summary"]["categoryProbed"], 0)

    def test_category_probe_failed_honest(self):
        report = P.probe_webstore_details(
            [DS0_ID], templates=self.templates, timeout=10,
            category_templates=[self.base_url + "/missing-category/{category_path}"],
            keep_pages=False,
        )
        cat = report["results"][0]["category"]
        self.assertFalse(cat["ok"])
        self.assertIn("分类页抓取失败", cat["error"])


class CliTest(_ServerMixin, unittest.TestCase):
    def test_cli_end_to_end(self):
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "probe_webstore_detail.py")
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "webstore-detail-result.json")
            md = os.path.join(td, "summary.md")
            pages = os.path.join(td, "pages")
            r = subprocess.run(
                [sys.executable, script, "--chrome-id", "plain-id",
                 "--url-template", self.base_url + "/detail/{chrome_id}",
                 "--timeout", "10", "--out", out, "--pages-dir", pages,
                 "--summary-markdown", md],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(out, encoding="utf-8") as f:
                report = json.load(f)
            self.assertEqual(report["summary"]["ok"], 1)
            self.assertTrue(os.path.isfile(os.path.join(pages, "plain-id.html")))
            with open(md, encoding="utf-8") as f:
                self.assertIn("Chrome Web Store 详情页探针结果", f.read())

    def test_cli_fail_on_error(self):
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "probe_webstore_detail.py")
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "out.json")
            r = subprocess.run(
                [sys.executable, script, "--chrome-id", "500-id",
                 "--url-template", self.base_url + "/detail/{chrome_id}",
                 "--timeout", "10", "--out", out, "--no-keep-pages", "--fail-on-error"],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(r.returncode, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
