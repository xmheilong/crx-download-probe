#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_crx_stream 本地测试：本地 HTTP 服务模拟 302 + 流式 body，不联网。"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import probe_crx_stream as P

SAMPLE_BODY = b"Cr24" + bytes(range(256)) * 8


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def _send(self, code, body=b"", content_type="application/octet-stream",
              content_length=None, headers=None):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body) if content_length is None else content_length))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        base = self.server.base_url
        if path == "/update":
            self._send(302, headers={"Location": base + "/blob/test.crx"})
        elif path == "/update-bad":
            self._send(404, content_type="text/plain")
        elif path == "/blob/test.crx":
            self._send(200, SAMPLE_BODY, content_type="application/x-chrome-extension")
        elif path == "/blob/redirect.crx":
            self._send(302, headers={"Location": base + "/blob/test.crx"})
        elif path == "/blob/truncated.crx":
            self.send_response(200)
            self.send_header("Content-Type", "application/x-chrome-extension")
            self.send_header("Content-Length", str(len(SAMPLE_BODY) + 500))
            self.end_headers()
            self.wfile.write(SAMPLE_BODY[:100])
        elif path == "/blob/html.crx":
            self._send(200, b"<html>captcha</html>", content_type="text/html")
        elif path == "/blob/500.crx":
            self._send(500, b"error", content_type="text/plain")
        else:
            self._send(404)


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


class ResolveTest(_ServerMixin, unittest.TestCase):
    def test_build_crx_url(self):
        url = P.build_crx_url("abcdefghijklmnopabcdefghijklmnop", "131.0.0.0", self.base_url + "/update")
        self.assertIn("id%3Dabcdefghijklmnopabcdefghijklmnop%26uc", url)

    def test_build_crx_url_empty(self):
        with self.assertRaises(ValueError):
            P.build_crx_url(" ")

    def test_resolve_ok(self):
        out = P.resolve_chrome_id("cid", update_url=self.base_url + "/update")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["status"], 302)
        self.assertEqual(out["crxUrl"], self.base_url + "/blob/test.crx")
        self.assertEqual(out["filename"], "test.crx")
        self.assertIsNotNone(out["elapsedMs"])

    def test_resolve_404(self):
        out = P.resolve_chrome_id("cid", update_url=self.base_url + "/update-bad")
        self.assertFalse(out["ok"])
        self.assertEqual(out["status"], 404)
        self.assertIn("Location", out["error"])


class StreamTest(_ServerMixin, unittest.TestCase):
    def test_download_ok_and_saved(self):
        with tempfile.TemporaryDirectory() as td:
            body_path = os.path.join(td, "bodies", "x.crx")
            dl = P.stream_download(
                self.base_url + "/blob/test.crx", timeout=10,
                keep_body=True, body_path=body_path,
            )
            self.assertTrue(dl["ok"], dl)
            self.assertEqual(dl["status"], 200)
            self.assertEqual(dl["bytes"], len(SAMPLE_BODY))
            self.assertEqual(dl["contentLength"], len(SAMPLE_BODY))
            self.assertEqual(dl["sha256"], hashlib.sha256(SAMPLE_BODY).hexdigest())
            self.assertTrue(dl["crxMagic"])
            self.assertEqual(dl["magicHex"], "43723234")
            self.assertTrue(dl["complete"])
            self.assertIsNotNone(dl["ttfbMs"])
            self.assertGreater(dl["speedBps"], 0)
            with open(body_path, "rb") as f:
                self.assertEqual(f.read(), SAMPLE_BODY)

    def test_download_without_body(self):
        dl = P.stream_download(self.base_url + "/blob/test.crx", timeout=10, keep_body=False)
        self.assertTrue(dl["ok"])
        self.assertIsNone(dl["savedBody"])

    def test_follows_redirect_chain(self):
        dl = P.stream_download(self.base_url + "/blob/redirect.crx", timeout=10)
        self.assertTrue(dl["ok"], dl)
        self.assertEqual(dl["finalUrl"], self.base_url + "/blob/test.crx")
        self.assertEqual(len(dl["redirects"]), 1)
        self.assertEqual(dl["redirects"][0]["status"], 302)

    def test_truncated_detected(self):
        dl = P.stream_download(self.base_url + "/blob/truncated.crx", timeout=10)
        self.assertFalse(dl["ok"])
        self.assertFalse(dl["complete"])
        self.assertIsNotNone(dl["error"])
        self.assertLess(dl["bytes"], len(SAMPLE_BODY))

    def test_html_not_crx(self):
        dl = P.stream_download(self.base_url + "/blob/html.crx", timeout=10)
        self.assertFalse(dl["ok"])
        self.assertFalse(dl["crxMagic"])
        self.assertTrue(dl["complete"])
        self.assertEqual(dl["sha256"], hashlib.sha256(b"<html>captcha</html>").hexdigest())

    def test_http_500(self):
        dl = P.stream_download(self.base_url + "/blob/500.crx", timeout=10)
        self.assertFalse(dl["ok"])
        self.assertEqual(dl["status"], 500)
        self.assertIn("HTTP 500", dl["error"])


class ProbeTest(_ServerMixin, unittest.TestCase):
    def test_probe_ok(self):
        report = P.probe(["cid-a"], timeout=10, update_url=self.base_url + "/update")
        self.assertEqual(report["summary"], {"attempted": 1, "resolved": 1, "ok": 1, "failed": 0})
        item = report["results"][0]
        self.assertEqual(item["chromeId"], "cid-a")
        self.assertTrue(item["resolve"]["ok"])
        self.assertTrue(item["download"]["ok"])
        md = P.summary_markdown(report)
        self.assertIn("cid-a", md)
        self.assertIn("ok=1", md)

    def test_probe_skips_on_resolve_failure(self):
        report = P.probe(["cid-b"], timeout=10, update_url=self.base_url + "/update-bad")
        item = report["results"][0]
        self.assertFalse(item["resolve"]["ok"])
        self.assertTrue(item["download"]["skipped"])
        self.assertEqual(report["summary"]["resolved"], 0)
        self.assertEqual(report["summary"]["failed"], 1)


class CliTest(_ServerMixin, unittest.TestCase):
    def test_cli_end_to_end(self):
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe_crx_stream.py")
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "probe-result.json")
            md = os.path.join(td, "summary.md")
            bodies = os.path.join(td, "bodies")
            r = subprocess.run(
                [sys.executable, script, "--chrome-id", "cid-cli",
                 "--update-url", self.base_url + "/update",
                 "--timeout", "10", "--out", out, "--body-dir", bodies,
                 "--keep-body", "--summary-markdown", md],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(out, encoding="utf-8") as f:
                report = json.load(f)
            self.assertEqual(report["summary"]["ok"], 1)
            self.assertTrue(os.path.isfile(os.path.join(bodies, "cid-cli.crx")))
            with open(md, encoding="utf-8") as f:
                self.assertIn("CRX 流式下载探针结果", f.read())


if __name__ == "__main__":
    unittest.main(verbosity=2)
