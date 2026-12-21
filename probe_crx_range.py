#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GitHub Actions 探针：验证 CRX 直链通道的 Range / 多线程 / 断点续传能力。

流程（对单个 chromeId）：
1) 复用 probe_crx_stream 解析 302 直链，并做一次单连接全量流式下载作为 baseline；
2) 发送 HEAD 与多种 Range 请求（单字节 / 中段 / 后缀 / 越界），记录状态码与 Content-Range；
3) 多线程分段：把文件按字节切成 N 段，并发 Range 请求后按序拼接，sha256 与 baseline 比对；
4) 断点续传：先 GET 读取前 K 字节后主动断开连接，再用 Range: bytes=K- 续传剩余字节，
   拼接后 sha256 与 baseline 比对；另外用重新解析得到的新直链再做一次续传。

用法：
    python3 probe_crx_range.py --chrome-id <id> [--chrome-id <id> ...]
"""
import argparse
import hashlib
import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import probe_crx_stream as base

UA = "Mozilla/5.0 (compatible; crx-download-probe/1.0)"
DEFAULT_CHROME_IDS = [
    "dhdgffkkebhmkfjojejmpbldmpobfkfo",  # 篡改猴（小文件 1.72MB）
    "bpoadfkcbjbfhfodiogcnhhhpibjhbnh",  # 17.06MB 样本
]
DEFAULT_THREADS = 4
DEFAULT_RESUME_AT_BYTES = 262144
READ_CHUNK = 65536


def _headers_lower(headers):
    return {k.lower(): v for k, v in (headers.items() if headers else [])}


def _request(url, headers=None, method="GET"):
    hdrs = {"User-Agent": UA, "Accept": "*/*", "Accept-Encoding": "identity"}
    hdrs.update(headers or {})
    return urllib.request.Request(url, headers=hdrs, method=method)


def _open(url, headers=None, method="GET", timeout=30):
    return urllib.request.urlopen(_request(url, headers, method), timeout=timeout)


def head_probe(url, timeout=30):
    """HEAD 请求：记录支持 Range 相关的响应头。"""
    out = {
        "ok": False, "status": None, "acceptRanges": None, "contentLength": None,
        "contentType": None, "etag": None, "lastModified": None, "error": None,
    }
    try:
        with _open(url, method="HEAD", timeout=timeout) as resp:
            hdrs = _headers_lower(resp.headers)
            out.update(
                ok=200 <= resp.status < 300,
                status=resp.status,
                acceptRanges=hdrs.get("accept-ranges"),
                contentType=hdrs.get("content-type"),
                etag=hdrs.get("etag"),
                lastModified=hdrs.get("last-modified"),
            )
            cl = hdrs.get("content-length")
            if cl and cl.strip().isdigit():
                out["contentLength"] = int(cl.strip())
    except urllib.error.HTTPError as exc:
        hdrs = _headers_lower(exc.headers)
        out.update(
            status=exc.code,
            acceptRanges=hdrs.get("accept-ranges"),
            error="HTTP {} {}".format(exc.code, exc.reason),
        )
    except Exception as exc:  # noqa: BLE001
        out["error"] = "{}: {}".format(type(exc).__name__, exc)
    return out


def fetch_range(url, range_header, timeout=30, max_bytes=None):
    """带 Range 头的 GET，返回状态/头/实际读取字节（不落盘）。

    max_bytes 用于截断读取（检测服务器忽略 Range 返回 200 时只读少量前缀）。
    """
    t0 = time.perf_counter()
    out = {
        "ok": False, "status": None, "bytes": 0, "sha256": None, "crxMagic": False,
        "contentRange": None, "contentLength": None, "acceptRanges": None,
        "contentEncoding": None, "ignoredRange": False, "elapsedMs": None,
        "body": None, "error": None, "errorBody": None,
    }
    headers = {"Range": range_header} if range_header else {}
    buf = bytearray()
    try:
        resp = _open(url, headers=headers, timeout=timeout)
    except urllib.error.HTTPError as exc:
        hdrs = _headers_lower(exc.headers)
        try:
            snippet = exc.read(256)
        except Exception:  # noqa: BLE001
            snippet = b""
        out.update(
            status=exc.code,
            contentRange=hdrs.get("content-range"),
            contentLength=hdrs.get("content-length"),
            acceptRanges=hdrs.get("accept-ranges"),
            errorBody=snippet.decode("utf-8", "replace") if snippet else None,
            error="HTTP {} {}".format(exc.code, exc.reason),
            elapsedMs=round((time.perf_counter() - t0) * 1000, 1),
        )
        return out
    except Exception as exc:  # noqa: BLE001
        out["error"] = "{}: {}".format(type(exc).__name__, exc)
        out["elapsedMs"] = round((time.perf_counter() - t0) * 1000, 1)
        return out
    try:
        out["status"] = resp.status
        hdrs = _headers_lower(resp.headers)
        out["contentRange"] = hdrs.get("content-range")
        out["acceptRanges"] = hdrs.get("accept-ranges")
        out["contentEncoding"] = hdrs.get("content-encoding")
        cl = hdrs.get("content-length")
        if cl and cl.strip().isdigit():
            out["contentLength"] = int(cl.strip())
        if range_header and resp.status == 200:
            out["ignoredRange"] = True
        limit = max_bytes
        while True:
            if limit is not None and len(buf) >= limit:
                break
            chunk = resp.read(READ_CHUNK)
            if not chunk:
                break
            buf.extend(chunk)
    except Exception as exc:  # noqa: BLE001
        out["error"] = "{}: {}".format(type(exc).__name__, exc)
    finally:
        try:
            resp.close()
        except Exception:  # noqa: BLE001
            pass
    out["bytes"] = len(buf)
    out["body"] = bytes(buf)
    out["sha256"] = hashlib.sha256(buf).hexdigest() if buf else None
    out["crxMagic"] = bytes(buf[:4]) == b"Cr24"
    if out["error"] is None and range_header:
        if out["ignoredRange"]:
            out["error"] = "服务器忽略 Range，返回 200 全量"
        elif out["status"] != 206:
            out["error"] = "期望 206，实际 {}".format(out["status"])
        else:
            out["ok"] = True
    elif out["error"] is None:
        out["ok"] = out["status"] == 200
    out["elapsedMs"] = round((time.perf_counter() - t0) * 1000, 1)
    return out


def _parse_content_range(value):
    """解析 'bytes start-end/total' → (start, end, total)；无法解析返回 None。"""
    if not value:
        return None
    try:
        unit, rest = value.strip().split(" ", 1)
        if unit.lower() != "bytes":
            return None
        span, total = rest.split("/", 1)
        if span == "*":
            return None
        start_s, end_s = span.split("-", 1)
        return int(start_s), int(end_s), None if total == "*" else int(total)
    except (ValueError, AttributeError):
        return None


def range_capability(url, total, timeout=30, sample=1024):
    """探测单字节 / 中段 / 后缀 / 越界 Range 与 HEAD 的响应。"""
    out = {"head": head_probe(url, timeout=timeout)}
    out["singleByte"] = _strip_body(fetch_range(url, "bytes=0-0", timeout=timeout, max_bytes=2))
    mid = max(0, total // 2 - sample // 2)
    end = min(total - 1, mid + sample - 1)
    out["midRange"] = _strip_body(fetch_range(
        url, "bytes={}-{}".format(mid, end), timeout=timeout, max_bytes=(end - mid + 1) + 1))
    out["midRange"].update(start=mid, end=end, expectedBytes=end - mid + 1)
    suffix = min(64, total)
    out["suffixRange"] = _strip_body(fetch_range(
        url, "bytes=-{}".format(suffix), timeout=timeout, max_bytes=suffix + 1))
    out["suffixRange"].update(expectedBytes=suffix)
    out["unsatisfiable"] = _strip_body(fetch_range(
        url, "bytes={}-{}".format(total + 100, total + 200), timeout=timeout, max_bytes=16))
    open_from = max(0, min(mid, total - 1))
    out["openEndedRange"] = _strip_body(fetch_range(
        url, "bytes={}-".format(open_from), timeout=timeout, max_bytes=2048 + 1))
    out["openEndedRange"].update(
        start=open_from, rangeHeader="bytes={}-".format(open_from))
    out["closedToEnd"] = _strip_body(fetch_range(
        url, "bytes={}-{}".format(open_from, total - 1), timeout=timeout, max_bytes=2048 + 1))
    out["closedToEnd"].update(
        start=open_from, end=total - 1,
        rangeHeader="bytes={}-{}".format(open_from, total - 1))
    return out


def _strip_body(item):
    item = dict(item)
    item.pop("body", None)
    return item


def multi_thread_download(url, total, threads=DEFAULT_THREADS, timeout=30,
                          max_seconds=120):
    """多线程分段 Range 下载并按序拼接校验（内存拼接，样本量级为 MB）。"""
    t0 = time.perf_counter()
    threads = max(1, min(int(threads), 16))
    out = {
        "ok": False, "threads": threads, "total": total, "bytes": 0, "sha256": None,
        "crxMagic": False, "complete": False, "allStatus206": False,
        "rangeHonored": False, "totalMs": None, "speedBps": None,
        "parts": [], "error": None,
    }
    if not total or total <= 0:
        out["error"] = "缺少有效文件大小，无法分段"
        return out
    part_size = int(math.ceil(total / float(threads)))
    parts = []
    for i in range(threads):
        start = i * part_size
        if start >= total:
            break
        end = min(total - 1, start + part_size - 1)
        parts.append((i, start, end))
    out["threads"] = len(parts)

    def worker(index, start, end):
        res = fetch_range(
            url, "bytes={}-{}".format(start, end), timeout=timeout,
            max_bytes=(end - start + 1) + 1,
        )
        return index, start, end, res

    buffers = {}
    part_reports = []
    try:
        with ThreadPoolExecutor(max_workers=len(parts)) as pool:
            futures = [pool.submit(worker, i, s, e) for i, s, e in parts]
            for fut in futures:
                index, start, end, res = fut.result()
                expected = end - start + 1
                cr = _parse_content_range(res.get("contentRange"))
                range_ok = (
                    res.get("status") == 206
                    and not res.get("ignoredRange")
                    and res.get("bytes") == expected
                    and cr is not None
                    and cr[0] == start
                    and cr[1] == end
                    and (cr[2] is None or cr[2] == total)
                )
                report = {
                    "index": index, "start": start, "end": end,
                    "expectedBytes": expected, "status": res.get("status"),
                    "bytes": res.get("bytes"), "contentRange": res.get("contentRange"),
                    "ignoredRange": res.get("ignoredRange"),
                    "elapsedMs": res.get("elapsedMs"), "rangeOk": range_ok,
                    "error": res.get("error"),
                }
                if not range_ok and not report["error"]:
                    report["error"] = "分段响应不符合 Range 预期（status={} bytes={}/{} contentRange={}）".format(
                        res.get("status"), res.get("bytes"), expected, res.get("contentRange"))
                part_reports.append(report)
                if res.get("body"):
                    buffers[index] = res["body"]
    except Exception as exc:  # noqa: BLE001
        out["error"] = "{}: {}".format(type(exc).__name__, exc)

    part_reports.sort(key=lambda p: p["index"])
    out["parts"] = part_reports
    statuses = [p["status"] for p in part_reports]
    out["allStatus206"] = bool(part_reports) and all(s == 206 for s in statuses)
    out["rangeHonored"] = bool(part_reports) and all(not p.get("ignoredRange") for p in part_reports)

    if out["error"] is None:
        bad = [p for p in part_reports if not p["rangeOk"]]
        if bad:
            out["error"] = bad[0]["error"]
        elif len(buffers) != len(parts):
            out["error"] = "分段数据缺失（{}/{}）".format(len(buffers), len(parts))
    assembled = b"".join(buffers[i] for i, _, _ in parts if i in buffers)
    out["bytes"] = len(assembled)
    out["sha256"] = hashlib.sha256(assembled).hexdigest() if assembled else None
    out["crxMagic"] = assembled[:4] == b"Cr24"
    elapsed = max(time.perf_counter() - t0, 1e-9)
    out["totalMs"] = round(elapsed * 1000, 1)
    if assembled:
        out["speedBps"] = round(len(assembled) / elapsed)
    if out["error"] is None:
        if out["bytes"] != total:
            out["error"] = "拼接字节数不符：期望 {}，实际 {}".format(total, out["bytes"])
        elif not out["crxMagic"]:
            out["error"] = "拼接后缺少 Cr24 魔数"
        else:
            out["complete"] = True
            out["ok"] = True
    return out


def _read_prefix(url, nbytes, timeout=30):
    """模拟下载中断：GET 全量流读取 nbytes 后主动断开。"""
    out = {"ok": False, "status": None, "bytes": 0, "body": b"", "error": None}
    try:
        resp = _open(url, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        out["error"] = "{}: {}".format(type(exc).__name__, exc)
        return out
    try:
        out["status"] = resp.status
        buf = bytearray()
        while len(buf) < nbytes:
            chunk = resp.read(min(READ_CHUNK, nbytes - len(buf)))
            if not chunk:
                break
            buf.extend(chunk)
        out["bytes"] = len(buf)
        out["body"] = bytes(buf)
        out["ok"] = out["status"] == 200 and len(buf) == nbytes
    except Exception as exc:  # noqa: BLE001
        out["error"] = "{}: {}".format(type(exc).__name__, exc)
    finally:
        try:
            resp.close()
        except Exception:  # noqa: BLE001
            pass
    if out["error"] is None and not out["ok"]:
        out["error"] = "前缀读取不完整：{}/{}（status={}）".format(
            out["bytes"], nbytes, out["status"])
    return out


def _resume_with_url(url, prefix, resume_at, total, timeout=30, range_header=None):
    """对指定直链发 Range 续传请求，拼回前缀并校验。"""
    t0 = time.perf_counter()
    header = range_header or "bytes={}-".format(resume_at)
    out = {
        "ok": False, "status": None, "rangeHeader": header,
        "contentRange": None, "resumedBytes": 0, "totalBytes": 0, "sha256": None,
        "crxMagic": False, "complete": False, "elapsedMs": None, "error": None,
    }
    expected = total - resume_at
    res = fetch_range(url, header, timeout=timeout, max_bytes=expected + 1)
    out["status"] = res.get("status")
    out["contentRange"] = res.get("contentRange")
    out["elapsedMs"] = round((time.perf_counter() - t0) * 1000, 1)
    out["resumedBytes"] = res.get("bytes") or 0
    if res.get("error"):
        out["error"] = res["error"]
        return out
    cr = _parse_content_range(res.get("contentRange"))
    if (cr is None or cr[0] != resume_at or cr[1] != total - 1
            or (cr[2] is not None and cr[2] != total)):
        out["error"] = "续传 Content-Range 不符：{}".format(res.get("contentRange"))
        return out
    if out["resumedBytes"] != expected:
        out["error"] = "续传字节数不符：期望 {}，实际 {}".format(expected, out["resumedBytes"])
        return out
    body = prefix + (res.get("body") or b"")
    out["totalBytes"] = len(body)
    out["sha256"] = hashlib.sha256(body).hexdigest() if body else None
    out["crxMagic"] = body[:4] == b"Cr24"
    if out["totalBytes"] != total:
        out["error"] = "拼接字节数不符：期望 {}，实际 {}".format(total, out["totalBytes"])
    elif not out["crxMagic"]:
        out["error"] = "拼接后缺少 Cr24 魔数"
    else:
        out["complete"] = True
        out["ok"] = True
    return out


def resume_download(url, total, resume_at=DEFAULT_RESUME_AT_BYTES, timeout=30,
                    chrome_id=None, prodversion=base.DEFAULT_PRODVERSION,
                    update_url=base.UPDATE_URL):
    """断点续传：先读前缀后断开，再分别用开区间/闭区间 Range 续传，并用新解析直链复测。"""
    t0 = time.perf_counter()
    resume_at = max(1, min(int(resume_at), max(1, total - 1)))
    out = {
        "ok": False, "resumeAt": resume_at, "prefixStatus": None, "prefixBytes": 0,
        "resumeMethod": None, "openEnded": None, "closedRange": None,
        "resumedStatus": None, "resumedBytes": 0, "totalBytes": 0, "sha256": None,
        "crxMagic": False, "complete": False, "totalMs": None,
        "freshUrlSame": None, "freshResolveStatus": None, "freshResume": None,
        "error": None,
    }
    prefix = _read_prefix(url, resume_at, timeout=timeout)
    out["prefixStatus"] = prefix["status"]
    out["prefixBytes"] = prefix["bytes"]
    if not prefix["ok"]:
        out["error"] = "前缀下载失败：{}".format(prefix["error"])
        out["totalMs"] = round((time.perf_counter() - t0) * 1000, 1)
        return out
    headers = {
        "openEnded": "bytes={}-".format(resume_at),
        "closedRange": "bytes={}-{}".format(resume_at, total - 1),
    }
    chosen = None
    chosen_key = None
    last = None
    detail_keys = ("ok", "rangeHeader", "status", "contentRange", "resumedBytes",
                   "complete", "sha256", "elapsedMs", "error")
    for key in ("openEnded", "closedRange"):
        res = _resume_with_url(url, prefix["body"], resume_at, total, timeout=timeout,
                               range_header=headers[key])
        out[key] = {k: res.get(k) for k in detail_keys}
        last = res
        if res["ok"] and chosen is None:
            chosen = res
            chosen_key = key
    if chosen is None:
        chosen = last
    out["resumeMethod"] = chosen_key
    out["resumedStatus"] = chosen["status"]
    out["resumedBytes"] = chosen["resumedBytes"]
    out["totalBytes"] = chosen["totalBytes"]
    out["sha256"] = chosen["sha256"]
    out["crxMagic"] = chosen["crxMagic"]
    out["complete"] = chosen["complete"]
    out["ok"] = chosen["ok"]
    out["error"] = chosen["error"]
    out["resumeDetail"] = {
        "rangeHeader": chosen["rangeHeader"], "status": chosen["status"],
        "contentRange": chosen["contentRange"],
        "resumedBytes": chosen["resumedBytes"], "elapsedMs": chosen["elapsedMs"],
    }
    if chrome_id:
        fresh = base.resolve_chrome_id(chrome_id, prodversion, timeout=timeout,
                                       update_url=update_url)
        out["freshResolveStatus"] = fresh.get("status")
        fresh_url = fresh.get("crxUrl")
        out["freshUrlSame"] = bool(fresh_url and fresh_url == url)
        if fresh.get("ok") and fresh_url:
            fresh_header = headers[chosen_key or "closedRange"]
            fresh_res = _resume_with_url(fresh_url, prefix["body"], resume_at, total,
                                         timeout=timeout, range_header=fresh_header)
            out["freshResume"] = {
                "ok": fresh_res["ok"], "rangeHeader": fresh_res["rangeHeader"],
                "status": fresh_res["status"],
                "contentRange": fresh_res["contentRange"],
                "resumedBytes": fresh_res["resumedBytes"],
                "complete": fresh_res["complete"], "sha256": fresh_res["sha256"],
                "error": fresh_res["error"],
            }
        else:
            out["freshResume"] = {"ok": False, "error": fresh.get("error") or "直链解析失败"}
    out["totalMs"] = round((time.perf_counter() - t0) * 1000, 1)
    return out


def probe_one(chrome_id, prodversion=base.DEFAULT_PRODVERSION, timeout=30,
              max_seconds=300, threads=DEFAULT_THREADS,
              resume_at=DEFAULT_RESUME_AT_BYTES, update_url=base.UPDATE_URL):
    resolved = base.resolve_chrome_id(chrome_id, prodversion, timeout=timeout,
                                      update_url=update_url)
    item = {
        "chromeId": chrome_id, "resolve": resolved, "baseline": None,
        "rangeCapability": None, "multiThread": None, "resume": None,
    }
    if not resolved["ok"]:
        item["baseline"] = {"ok": False, "skipped": True, "error": "直链解析失败，跳过"}
        return item
    url = resolved["crxUrl"]
    baseline = base.stream_download(url, timeout=timeout, max_seconds=max_seconds,
                                    keep_body=False)
    item["baseline"] = baseline
    total = baseline.get("contentLength") or baseline.get("bytes") or 0
    if not baseline.get("ok") or not total:
        # baseline 失败时仍继续做 range 能力探测（只读小片段），但不做分段/续传拼接
        item["rangeCapability"] = range_capability(url, max(total, 1), timeout=timeout)
        item["multiThread"] = {"ok": False, "skipped": True,
                               "error": "baseline 下载失败，跳过多线程校验"}
        item["resume"] = {"ok": False, "skipped": True,
                          "error": "baseline 下载失败，跳过续传校验"}
        return item
    item["rangeCapability"] = range_capability(url, total, timeout=timeout)
    mt = multi_thread_download(url, total, threads=threads, timeout=timeout,
                               max_seconds=max_seconds)
    mt["matchesBaseline"] = bool(mt.get("sha256") and mt["sha256"] == baseline.get("sha256"))
    if mt.get("ok") and not mt["matchesBaseline"]:
        mt["ok"] = False
        mt["complete"] = False
        mt["error"] = "多线程 sha256 与 baseline 不一致"
    item["multiThread"] = mt
    rs = resume_download(url, total, resume_at=resume_at, timeout=timeout,
                         chrome_id=chrome_id, prodversion=prodversion,
                         update_url=update_url)
    rs["matchesBaseline"] = bool(rs.get("sha256") and rs["sha256"] == baseline.get("sha256"))
    if rs.get("ok") and not rs["matchesBaseline"]:
        rs["ok"] = False
        rs["complete"] = False
        rs["error"] = "断点续传 sha256 与 baseline 不一致"
    fresh = rs.get("freshResume") or {}
    rs["freshMatchesBaseline"] = bool(
        fresh.get("sha256") and fresh["sha256"] == baseline.get("sha256"))
    item["resume"] = rs
    return item


def summarize(results):
    def ok_flag(item, key):
        block = item.get(key) or {}
        return bool(block.get("ok"))

    return {
        "attempted": len(results),
        "resolved": sum(1 for r in results if (r.get("resolve") or {}).get("ok")),
        "baselineOk": sum(1 for r in results if ok_flag(r, "baseline")),
        "rangeSupported": sum(
            1 for r in results
            if ((r.get("rangeCapability") or {}).get("singleByte") or {}).get("ok")
        ),
        "multiThreadOk": sum(1 for r in results if ok_flag(r, "multiThread")),
        "resumeOk": sum(1 for r in results if ok_flag(r, "resume")),
        "freshUrlResumeOk": sum(
            1 for r in results
            if ((r.get("resume") or {}).get("freshResume") or {}).get("ok")
        ),
    }


def probe(chrome_ids, prodversion=base.DEFAULT_PRODVERSION, timeout=30,
          max_seconds=300, threads=DEFAULT_THREADS,
          resume_at=DEFAULT_RESUME_AT_BYTES, update_url=base.UPDATE_URL):
    results = [
        probe_one(cid, prodversion=prodversion, timeout=timeout,
                  max_seconds=max_seconds, threads=threads, resume_at=resume_at,
                  update_url=update_url)
        for cid in chrome_ids
    ]
    return {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "runner": base.runner_env(),
        "inputs": {
            "prodversion": prodversion,
            "timeoutSec": timeout,
            "maxSeconds": max_seconds,
            "threads": threads,
            "resumeAtBytes": resume_at,
        },
        "results": results,
        "summary": summarize(results),
    }


def summary_markdown(report):
    lines = [
        "## CRX Range / 多线程 / 断点续传探针结果",
        "",
        "| chromeId | baseline | singleByte | midRange | openEnded | closedToEnd | suffix | 416 | multiThread(4) | speed | resume(method) | freshUrl |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in report["results"]:
        b = r.get("baseline") or {}
        rc = r.get("rangeCapability") or {}

        def st(block):
            return "-" if not block or block.get("status") is None else block.get("status")

        mt = r.get("multiThread") or {}
        rs = r.get("resume") or {}
        fresh = rs.get("freshResume") or {}
        speed = mt.get("speedBps")
        lines.append(
            "| {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
                r["chromeId"],
                "ok" if b.get("ok") else "fail",
                st(rc.get("singleByte")), st(rc.get("midRange")),
                st(rc.get("openEndedRange")), st(rc.get("closedToEnd")),
                st(rc.get("suffixRange")), st(rc.get("unsatisfiable")),
                "ok" if mt.get("ok") else "fail",
                "-" if not speed else "{:.2f}MB/s".format(speed / 1048576),
                "{} ({})".format("ok" if rs.get("ok") else "fail", rs.get("resumeMethod") or "-"),
                "ok" if fresh.get("ok") else "fail",
            )
        )
    s = report["summary"]
    lines.extend([
        "",
        "summary: attempted={attempted} resolved={resolved} baselineOk={baselineOk} "
        "rangeSupported={rangeSupported} multiThreadOk={multiThreadOk} resumeOk={resumeOk} "
        "freshUrlResumeOk={freshUrlResumeOk}".format(**s),
    ])
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="GitHub Actions CRX Range/多线程/断点续传探针")
    ap.add_argument("--chrome-id", action="append", default=[], help="可重复；为空时用内置样本")
    ap.add_argument("--prodversion", default=base.DEFAULT_PRODVERSION)
    ap.add_argument("--timeout", type=int, default=30)
    ap.add_argument("--max-seconds", type=int, default=300)
    ap.add_argument("--threads", type=int, default=DEFAULT_THREADS)
    ap.add_argument("--resume-at-bytes", type=int, default=DEFAULT_RESUME_AT_BYTES)
    ap.add_argument("--out", default="probe-out/crx-range-result.json")
    ap.add_argument("--update-url", default=base.UPDATE_URL)
    ap.add_argument("--summary-markdown", default="")
    ap.add_argument("--fail-on-error", action="store_true")
    args = ap.parse_args(argv)

    chrome_ids = [c.strip() for c in args.chrome_id if c.strip()] or list(DEFAULT_CHROME_IDS)
    report = probe(
        chrome_ids, prodversion=args.prodversion, timeout=args.timeout,
        max_seconds=args.max_seconds, threads=args.threads,
        resume_at=args.resume_at_bytes, update_url=args.update_url,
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
    if args.fail_on_error:
        s = report["summary"]
        if not (s["multiThreadOk"] == s["attempted"] and s["resumeOk"] == s["attempted"]):
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
