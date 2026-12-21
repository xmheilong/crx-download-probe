#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_crx_range 本地测试：本地 HTTP 服务模拟 302 + Range/206/416，不联网。"""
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

import probe_crx_range as R

SAMPLE_BODY = b"Cr24" + bytes(range(256)) * 8  # 2052 bytes
BODY_SHA = hashlib.sha256(SAMPLE_BODY).hexdigest()


def _parse_range(header, total):
    """解析单一 Range 头 → (start, end) 或 None（不支持/语法错误）。"""
    if not header or not header.lower().startswith("bytes="):
        return None
    spec = header.split("=", 1)[1].strip()
    if "," in spec or "-" not in spec:
        return None
    start_s, end_s = spec.split("-", 1)
    try:
        if start_s == "":
            suffix = int(end_s)
            if suffix <= 0:
                return None
            start = max(0, total - suffix)
            return start, total - 1
        start = int(start_s)
        end = total - 1 if end_s == "" else int(end_s)
    except ValueError:
        return None
    if start < 0 or start >= total or end < start:
        return None
    return start, min(end, total - 1)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _send(self, code, body=b"", content_type="application/x-chrome-extension",
              headers=None, content_length=None):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body) if content_length is None else content_length))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body and self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _serve_range(self, honor_range=True, reject_open=False):
        body = SAMPLE_BODY
        total = len(body)
        range_header = self.headers.get("Range")
        if honor_range and range_header:
            spec = range_header.split("=", 1)[1].strip() if "=" in range_header else ""
            if reject_open and (spec.endswith("-") or spec.startswith("-")):
                self._send(500, b"internal error", content_type="text/plain")
                return
            parsed = _parse_range(range_header, total)
            if parsed is None:
                code = 500 if reject_open else 416
                self._send(code, b"" if code == 416 else b"internal error",
                           content_type="text/plain", headers={
                    "Content-Range": "bytes */{}".format(total),
                    "Accept-Ranges": "bytes",
                })
                return
            start, end = parsed
            chunk = body[start:end + 1]
            self._send(206, chunk, headers={
                "Content-Range": "bytes {}-{}/{}".format(start, end, total),
                "Accept-Ranges": "bytes",
                "ETag": '"sample-etag"',
            })
            return
        self._send(200, body, headers={
            "Accept-Ranges": "bytes" if honor_range else "none",
            "ETag": '"sample-etag"',
        })

    def do_HEAD(self):
        path = urllib.parse.urlparse(self.path).path
        if path in ("/blob/test.crx", "/blob/norange.crx", "/blob/openfail.crx"):
            self._send(200, b"", headers={
                "Accept-Ranges": "bytes" if path != "/blob/norange.crx" else "none",
                "ETag": '"sample-etag"',
            }, content_length=len(SAMPLE_BODY))
        else:
            self._send(404, b"")

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        base = self.server.base_url
        if path == "/update":
            self._send(302, b"", headers={"Location": base + "/blob/test.crx"})
        elif path == "/update-fresh":
            self._send(302, b"", headers={"Location": base + "/blob/test.crx?fresh=1"})
        elif path == "/update-bad":
            self._send(204, b"")
        elif path == "/blob/test.crx":
            self._serve_range(honor_range=True)
        elif path == "/blob/openfail.crx":
            self._serve_range(honor_range=True, reject_open=True)
        elif path == "/blob/norange.crx":
            self._serve_range(honor_range=False)
        elif path == "/update-openfail":
            self._send(302, b"", headers={"Location": base + "/blob/openfail.crx"})
        else:
            self._send(404, b"")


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


class RangeTest(_ServerMixin, unittest.TestCase):
    def test_head_and_range_capability(self):
        url = self.base_url + "/blob/test.crx"
        cap = R.range_capability(url, len(SAMPLE_BODY), timeout=10)
        self.assertTrue(cap["head"]["ok"], cap["head"])
        self.assertEqual(cap["head"]["acceptRanges"], "bytes")
        self.assertEqual(cap["head"]["contentLength"], len(SAMPLE_BODY))
        self.assertEqual(cap["head"]["etag"], '"sample-etag"')
        self.assertEqual(cap["singleByte"]["status"], 206)
        self.assertTrue(cap["singleByte"]["ok"], cap["singleByte"])
        self.assertEqual(cap["singleByte"]["bytes"], 1)
        self.assertEqual(cap["singleByte"]["contentRange"], "bytes 0-0/{}".format(len(SAMPLE_BODY)))
        self.assertEqual(cap["midRange"]["status"], 206)
        self.assertEqual(cap["midRange"]["bytes"], cap["midRange"]["expectedBytes"])
        self.assertEqual(cap["suffixRange"]["status"], 206)
        self.assertEqual(cap["suffixRange"]["bytes"], 64)
        self.assertEqual(cap["unsatisfiable"]["status"], 416)
        self.assertEqual(
            cap["unsatisfiable"]["contentRange"], "bytes */{}".format(len(SAMPLE_BODY)))
        self.assertEqual(cap["openEndedRange"]["status"], 206)
        self.assertTrue(cap["openEndedRange"]["ok"])
        self.assertEqual(cap["closedToEnd"]["status"], 206)
        self.assertTrue(cap["closedToEnd"]["ok"])

    def test_range_ignored_by_server(self):
        url = self.base_url + "/blob/norange.crx"
        res = R.fetch_range(url, "bytes=0-0", timeout=10, max_bytes=2)
        self.assertFalse(res["ok"])
        self.assertTrue(res["ignoredRange"])
        self.assertEqual(res["status"], 200)
        self.assertIn("忽略 Range", res["error"])

    def test_multi_thread_matches_baseline(self):
        url = self.base_url + "/blob/test.crx"
        mt = R.multi_thread_download(url, len(SAMPLE_BODY), threads=4, timeout=10)
        self.assertTrue(mt["ok"], mt)
        self.assertEqual(mt["threads"], 4)
        self.assertEqual(len(mt["parts"]), 4)
        self.assertTrue(mt["allStatus206"])
        self.assertTrue(mt["rangeHonored"])
        self.assertEqual(mt["bytes"], len(SAMPLE_BODY))
        self.assertEqual(mt["sha256"], BODY_SHA)
        self.assertTrue(mt["crxMagic"])
        self.assertTrue(mt["complete"])
        self.assertIsNotNone(mt["speedBps"])
        for p in mt["parts"]:
            self.assertTrue(p["rangeOk"], p)
            self.assertEqual(p["status"], 206)
            self.assertEqual(p["bytes"], p["expectedBytes"])

    def test_multi_thread_fails_when_range_unsupported(self):
        url = self.base_url + "/blob/norange.crx"
        mt = R.multi_thread_download(url, len(SAMPLE_BODY), threads=4, timeout=10)
        self.assertFalse(mt["ok"])
        self.assertFalse(mt["rangeHonored"])
        self.assertFalse(mt["allStatus206"])
        self.assertIsNotNone(mt["error"])

    def test_resume_same_and_fresh_url(self):
        url = self.base_url + "/blob/test.crx"
        rs = R.resume_download(
            url, len(SAMPLE_BODY), resume_at=500, timeout=10,
            chrome_id="cid", update_url=self.base_url + "/update",
        )
        self.assertTrue(rs["ok"], rs)
        self.assertEqual(rs["prefixBytes"], 500)
        self.assertEqual(rs["resumedStatus"], 206)
        self.assertEqual(rs["resumedBytes"], len(SAMPLE_BODY) - 500)
        self.assertEqual(rs["totalBytes"], len(SAMPLE_BODY))
        self.assertEqual(rs["sha256"], BODY_SHA)
        self.assertTrue(rs["crxMagic"])
        self.assertTrue(rs["freshUrlSame"])
        self.assertTrue(rs["freshResume"]["ok"])
        self.assertEqual(rs["freshResume"]["sha256"], BODY_SHA)

    def test_resume_with_different_fresh_url(self):
        url = self.base_url + "/blob/test.crx"
        rs = R.resume_download(
            url, len(SAMPLE_BODY), resume_at=500, timeout=10,
            chrome_id="cid", update_url=self.base_url + "/update-fresh",
        )
        self.assertTrue(rs["ok"], rs)
        self.assertFalse(rs["freshUrlSame"])
        self.assertTrue(rs["freshResume"]["ok"])
        self.assertEqual(rs["freshResume"]["sha256"], BODY_SHA)

    def test_resume_falls_back_to_closed_range(self):
        url = self.base_url + "/blob/openfail.crx"
        rs = R.resume_download(
            url, len(SAMPLE_BODY), resume_at=500, timeout=10,
            chrome_id="cid", update_url=self.base_url + "/update-openfail",
        )
        self.assertTrue(rs["ok"], rs)
        self.assertEqual(rs["resumeMethod"], "closedRange")
        self.assertFalse(rs["openEnded"]["ok"])
        self.assertEqual(rs["openEnded"]["status"], 500)
        self.assertTrue(rs["closedRange"]["ok"])
        self.assertTrue(rs["freshResume"]["ok"])
        self.assertEqual(rs["freshResume"]["sha256"], BODY_SHA)
        self.assertEqual(rs["sha256"], BODY_SHA)

    def test_range_capability_open_fails_closed_ok(self):
        url = self.base_url + "/blob/openfail.crx"
        cap = R.range_capability(url, len(SAMPLE_BODY), timeout=10)
        self.assertEqual(cap["singleByte"]["status"], 206)
        self.assertEqual(cap["openEndedRange"]["status"], 500)
        self.assertEqual(cap["closedToEnd"]["status"], 206)
        self.assertEqual(cap["suffixRange"]["status"], 500)
        self.assertEqual(cap["unsatisfiable"]["status"], 500)
        self.assertIsNotNone(cap["openEndedRange"]["errorBody"])

    def test_probe_and_summary(self):
        report = R.probe(
            ["cid"], timeout=10, threads=4, resume_at=500,
            update_url=self.base_url + "/update",
        )
        s = report["summary"]
        self.assertEqual(s["attempted"], 1)
        self.assertEqual(s["resolved"], 1)
        self.assertEqual(s["baselineOk"], 1)
        self.assertEqual(s["rangeSupported"], 1)
        self.assertEqual(s["multiThreadOk"], 1)
        self.assertEqual(s["resumeOk"], 1)
        self.assertEqual(s["freshUrlResumeOk"], 1)
        item = report["results"][0]
        self.assertTrue(item["multiThread"]["matchesBaseline"])
        self.assertTrue(item["resume"]["matchesBaseline"])
        md = R.summary_markdown(report)
        self.assertIn("cid", md)
        self.assertIn("multiThreadOk=1", md)

    def test_resolve_failure_recorded(self):
        report = R.probe(
            ["cid"], timeout=10, update_url=self.base_url + "/update-bad",
        )
        item = report["results"][0]
        self.assertFalse(item["resolve"]["ok"])
        self.assertTrue(item["baseline"]["skipped"])
        self.assertEqual(report["summary"]["multiThreadOk"], 0)
        self.assertEqual(report["summary"]["resumeOk"], 0)


class CliTest(_ServerMixin, unittest.TestCase):
    def test_cli_end_to_end(self):
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe_crx_range.py")
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "crx-range-result.json")
            md = os.path.join(td, "summary.md")
            r = subprocess.run(
                [sys.executable, script, "--chrome-id", "cid-cli",
                 "--update-url", self.base_url + "/update",
                 "--timeout", "10", "--threads", "4", "--resume-at-bytes", "500",
                 "--out", out, "--summary-markdown", md, "--fail-on-error"],
                cwd=os.path.dirname(script),
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(out, encoding="utf-8") as f:
                report = json.load(f)
            self.assertEqual(report["summary"]["multiThreadOk"], 1)
            self.assertEqual(report["summary"]["resumeOk"], 1)
            with open(md, encoding="utf-8") as f:
                self.assertIn("CRX Range", f.read())


if __name__ == "__main__":
    unittest.main(verbosity=2)
