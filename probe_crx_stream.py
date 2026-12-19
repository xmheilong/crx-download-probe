#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GitHub Actions 探针：验证海外 Runner 能否解析并流式下载 CRX 本体。

两段流程：
1) chromeId → clients2.google.com/service/update2/crx 302 Location → 最终 CRX 直链（只取 Location，不下载 body）
2) 对最终直链发起流式 GET：边读边算 sha256 / 可选写盘，记录重定向链、TTFB、总耗时、
   字节数、速率、Cr24 魔数、Content-Length 完整性。

用法：
    python3 probe_crx_stream.py --chrome-id <id> [--chrome-id <id> ...]
"""
import argparse
import hashlib
import http.client
import json
import os
import platform
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

UPDATE_URL = "https://clients2.google.com/service/update2/crx"
UA = "Mozilla/5.0 (compatible; crx-download-probe/1.0)"
DEFAULT_PRODVERSION = "131.0.0.0"
DEFAULT_CHROME_IDS = [
    "dhdgffkkebhmkfjojejmpbldmpobfkfo",  # 篡改猴（小文件基线）
    "elcadehhbookepeigdlebkccehjnfphd",  # 已知最大 49.58MB（51988398 bytes）
]
CHUNK_SIZE = 65536


class _HandledError(Exception):
    """内部使用：HTTPError 已记录到结果，跳过外层异常分支。"""


def build_crx_url(chrome_id, prodversion=DEFAULT_PRODVERSION, update_url=UPDATE_URL):
    """构造 update2/crx 请求 URL（x=id=<id>&uc 由 urlencode 编码）。"""
    if not chrome_id or not str(chrome_id).strip():
        raise ValueError("chromeId 不能为空")
    return update_url + "?" + urllib.parse.urlencode({
        "response": "redirect",
        "prodversion": prodversion,
        "acceptformat": "crx2,crx3",
        "x": "id={}&uc".format(str(chrome_id).strip()),
    })


def resolve_crx_url(url, timeout=30):
    """只取 302 Location，不下载文件体。返回 (location, status, error)。"""

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def __init__(self):
            self.location = None
            self.status = None

        def redirect_request(self, req, fp, code, msg, headers, newurl):
            self.location = newurl
            self.status = code
            return None

    nr = _NoRedirect()
    opener = urllib.request.build_opener(nr)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Range": "bytes=0-0"})
    status = None
    try:
        with opener.open(req, timeout=timeout) as resp:
            status = getattr(resp, "status", None) or resp.getcode()
    except urllib.error.HTTPError as exc:
        status = exc.code
        if not nr.location and exc.headers:
            nr.location = exc.headers.get("Location")
    except Exception as exc:  # noqa: BLE001
        return "", status, "{}: {}".format(type(exc).__name__, exc)
    if not nr.location:
        return "", status or nr.status, "未取得 302 Location（status={}）".format(status or nr.status)
    return nr.location, status or nr.status, ""


def resolve_chrome_id(chrome_id, prodversion=DEFAULT_PRODVERSION, timeout=30, update_url=UPDATE_URL):
    """chromeId → 最终 CRX 直链。返回结构化 dict（不抛异常）。"""
    t0 = time.perf_counter()
    out = {
        "ok": False, "chromeId": chrome_id, "resolveUrl": None, "crxUrl": None,
        "filename": None, "status": None, "elapsedMs": None, "error": None,
    }
    try:
        url = build_crx_url(chrome_id, prodversion, update_url)
    except ValueError as exc:
        out["error"] = str(exc)
        return out
    out["resolveUrl"] = url
    location, status, err = resolve_crx_url(url, timeout=timeout)
    out["status"] = status
    out["elapsedMs"] = round((time.perf_counter() - t0) * 1000, 1)
    if location:
        out.update(
            ok=True,
            crxUrl=location,
            filename=location.rsplit("/", 1)[-1].split("?")[0],
        )
    else:
        out["error"] = err or "未取得 302 Location"
    return out


class _RecordingRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self):
        self.chain = []

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.chain.append({"status": code, "from": req.full_url, "to": newurl})
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def stream_download(url, timeout=30, max_seconds=300, body_path=None, keep_body=False,
                    chunk_size=CHUNK_SIZE):
    """流式下载单个直链：逐块读取并计算 sha256，可选写盘。返回结构化 dict（不抛异常）。"""
    t0 = time.perf_counter()
    redirects = _RecordingRedirectHandler()
    opener = urllib.request.build_opener(redirects)
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "*/*",
        "Accept-Encoding": "identity",
    })
    result = {
        "ok": False, "url": url, "status": None, "finalUrl": None,
        "redirects": [], "contentLength": None, "contentType": None,
        "contentEncoding": None, "headersMs": None, "ttfbMs": None,
        "totalMs": None, "bytes": 0, "sha256": None, "crxMagic": False,
        "magicHex": "", "complete": False, "speedBps": None,
        "savedBody": None, "error": None,
    }
    hasher = hashlib.sha256()
    state = {"bytes": 0, "magic": b"", "ttfbMs": None}
    fh = None

    def absorb(chunk):
        if not chunk:
            return
        if state["ttfbMs"] is None:
            state["ttfbMs"] = round((time.perf_counter() - t0) * 1000, 1)
        state["bytes"] += len(chunk)
        if len(state["magic"]) < 4:
            state["magic"] += chunk[: 4 - len(state["magic"])]
        hasher.update(chunk)
        if fh is not None:
            fh.write(chunk)

    try:
        try:
            resp = opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            result["status"] = exc.code
            result["finalUrl"] = exc.geturl()
            result["headersMs"] = round((time.perf_counter() - t0) * 1000, 1)
            result["contentType"] = exc.headers.get("Content-Type") if exc.headers else None
            result["error"] = "HTTP {} {}".format(exc.code, exc.reason)
            raise _HandledError()

        result["status"] = getattr(resp, "status", None) or resp.getcode()
        result["headersMs"] = round((time.perf_counter() - t0) * 1000, 1)
        result["finalUrl"] = resp.geturl()
        result["redirects"] = list(redirects.chain)
        hdrs = {k.lower(): v for k, v in resp.headers.items()}
        result["contentType"] = hdrs.get("content-type")
        result["contentEncoding"] = hdrs.get("content-encoding")
        cl = hdrs.get("content-length")
        if cl and cl.strip().isdigit():
            result["contentLength"] = int(cl.strip())

        if result["status"] != 200:
            result["error"] = "HTTP {}".format(result["status"])
        else:
            if keep_body and body_path:
                os.makedirs(os.path.dirname(os.path.abspath(body_path)), exist_ok=True)
                fh = open(body_path, "wb")
                result["savedBody"] = body_path
            deadline = t0 + max_seconds if max_seconds and max_seconds > 0 else None
            while True:
                if deadline is not None and time.perf_counter() > deadline:
                    result["error"] = "总耗时超上限 {}s（已收 {} 字节）".format(
                        max_seconds, state["bytes"])
                    break
                try:
                    chunk = resp.read(chunk_size)
                except http.client.IncompleteRead as exc:
                    absorb(exc.partial or b"")
                    result["error"] = "连接提前结束：期望 {} 字节，实收 {} 字节".format(
                        result["contentLength"], state["bytes"])
                    break
                except socket.timeout:
                    result["error"] = "读取超时（{}s，已收 {} 字节）".format(
                        timeout, state["bytes"])
                    break
                except (ConnectionError, OSError) as exc:
                    result["error"] = "{}: {}（已收 {} 字节）".format(
                        type(exc).__name__, exc, state["bytes"])
                    break
                if not chunk:
                    break
                absorb(chunk)
        try:
            resp.close()
        except Exception:  # noqa: BLE001
            pass
    except _HandledError:
        pass
    except Exception as exc:  # noqa: BLE001
        result["error"] = "{}: {}".format(type(exc).__name__, exc)
    finally:
        if fh is not None:
            try:
                fh.close()
            except Exception:  # noqa: BLE001
                pass
        elapsed = max(time.perf_counter() - t0, 1e-9)
        result["totalMs"] = round(elapsed * 1000, 1)
        result["bytes"] = state["bytes"]
        result["sha256"] = hasher.hexdigest() if state["bytes"] > 0 else None
        result["magicHex"] = state["magic"].hex()
        result["crxMagic"] = state["magic"] == b"Cr24"
        result["ttfbMs"] = state["ttfbMs"]
        result["redirects"] = list(redirects.chain) or result["redirects"]
        if (result["error"] is None and result["contentLength"] is not None
                and state["bytes"] != result["contentLength"]):
            result["error"] = "字节数不符：期望 {} 字节，实收 {} 字节".format(
                result["contentLength"], state["bytes"])
        result["complete"] = (
            result["error"] is None
            and result["status"] == 200
            and (result["contentLength"] is None or state["bytes"] == result["contentLength"])
        )
        result["ok"] = bool(result["complete"] and result["crxMagic"])
        if state["bytes"] > 0:
            result["speedBps"] = round(state["bytes"] / elapsed)
    return result


def runner_env():
    keys = (
        "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_WORKFLOW", "GITHUB_SHA",
        "GITHUB_REPOSITORY", "RUNNER_NAME", "RUNNER_OS", "RUNNER_ARCH",
    )
    info = {k: os.environ.get(k) for k in keys if os.environ.get(k)}
    info["python"] = platform.python_version()
    return info


def probe(chrome_ids, prodversion=DEFAULT_PRODVERSION, timeout=30, max_seconds=300,
          keep_body=False, body_dir="probe-out/bodies", update_url=UPDATE_URL):
    results = []
    for cid in chrome_ids:
        resolved = resolve_chrome_id(cid, prodversion, timeout=timeout, update_url=update_url)
        item = {"chromeId": cid, "resolve": resolved, "download": None}
        if not resolved["ok"]:
            item["download"] = {"ok": False, "skipped": True,
                                "error": "直链解析失败，跳过下载"}
        else:
            body_path = os.path.join(body_dir, "{}.crx".format(cid)) if keep_body else None
            item["download"] = stream_download(
                resolved["crxUrl"], timeout=timeout, max_seconds=max_seconds,
                body_path=body_path, keep_body=keep_body,
            )
        results.append(item)
    summary = {
        "attempted": len(results),
        "resolved": sum(1 for r in results if r["resolve"]["ok"]),
        "ok": sum(1 for r in results if (r["download"] or {}).get("ok")),
        "failed": sum(1 for r in results if not (r["download"] or {}).get("ok")),
    }
    return {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "runner": runner_env(),
        "inputs": {
            "prodversion": prodversion,
            "timeoutSec": timeout,
            "maxSeconds": max_seconds,
            "keepBody": keep_body,
        },
        "results": results,
        "summary": summary,
    }


def summary_markdown(report):
    lines = [
        "## CRX 流式下载探针结果",
        "",
        "| chromeId | resolve | status | bytes | Cr24 | complete | total | speed | error |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in report["results"]:
        res = r["resolve"]
        dl = r["download"] or {}
        total_ms = dl.get("totalMs")
        speed = dl.get("speedBps")
        lines.append("| {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
            r["chromeId"],
            "ok" if res.get("ok") else "fail",
            dl.get("status", "-"),
            dl.get("bytes", "-"),
            "yes" if dl.get("crxMagic") else "no",
            "yes" if dl.get("complete") else "no",
            "-" if total_ms is None else "{:.1f}ms".format(total_ms),
            "-" if speed is None else "{:.2f}MB/s".format(speed / 1048576),
            (dl.get("error") or res.get("error") or "-")[:80],
        ))
    s = report["summary"]
    lines.extend([
        "",
        "summary: attempted={attempted} resolved={resolved} ok={ok} failed={failed}".format(**s),
    ])
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="GitHub Actions CRX 流式下载探针")
    ap.add_argument("--chrome-id", action="append", default=[], help="可重复；为空时用内置样本")
    ap.add_argument("--prodversion", default=DEFAULT_PRODVERSION)
    ap.add_argument("--timeout", type=int, default=30, help="socket/读取超时（秒）")
    ap.add_argument("--max-seconds", type=int, default=300, help="单条下载总耗时上限（秒）")
    ap.add_argument("--out", default="probe-out/probe-result.json")
    ap.add_argument("--body-dir", default="probe-out/bodies")
    ap.add_argument("--keep-body", action="store_true")
    ap.add_argument("--update-url", default=UPDATE_URL)
    ap.add_argument("--summary-markdown", default="", help="Markdown 摘要追加写入该文件")
    ap.add_argument("--fail-on-error", action="store_true", help="任一探针项失败则退出码 1")
    args = ap.parse_args(argv)

    chrome_ids = [c.strip() for c in args.chrome_id if c.strip()] or list(DEFAULT_CHROME_IDS)
    report = probe(
        chrome_ids, prodversion=args.prodversion, timeout=args.timeout,
        max_seconds=args.max_seconds, keep_body=args.keep_body,
        body_dir=args.body_dir, update_url=args.update_url,
    )
    out_path = os.path.abspath(args.out)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    os.replace(tmp, out_path)

    md = summary_markdown(report)
    print(md)
    if args.summary_markdown:
        with open(args.summary_markdown, "a", encoding="utf-8") as f:
            f.write(md)
    print("result_json: {}".format(out_path))
    if args.fail_on_error and report["summary"]["failed"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
