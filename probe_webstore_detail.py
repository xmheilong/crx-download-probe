#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GitHub Actions 探针：验证海外 Runner 能否抓取 Chrome Web Store 插件详情页，
并从中提取评分、评分人数、用户数、版本、更新时间、排名信号等字段。

流程：
1) chromeId → 详情页 URL（默认依次尝试新站 chromewebstore.google.com 与旧站 chrome.google.com）；
2) 跟随重定向 GET HTML，记录状态、最终 URL、耗时、字节数，并可选落盘原始 HTML；
3) 从 HTML 与可见文本中做多路候选提取（JSON-LD / meta / 内联数据关键字 / 正则），
   把所有命中与原文片段如实落盘，供后续判断字段是否可用。

用法：
    python3 probe_webstore_detail.py --chrome-id <id> [--chrome-id <id> ...]
"""
import argparse
import gzip
import html as html_lib
import json
import os
import platform
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from datetime import datetime, timezone

UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
DEFAULT_URL_TEMPLATES = [
    "https://chromewebstore.google.com/detail/{chrome_id}?hl=en&gl=US",
    "https://chrome.google.com/webstore/detail/{chrome_id}?hl=en&gl=US",
]
DEFAULT_CATEGORY_URL_TEMPLATES = [
    "https://chromewebstore.google.com/category/extensions/{category_path}?hl=en&gl=US",
]
DEFAULT_CHROME_IDS = [
    "dhdgffkkebhmkfjojejmpbldmpobfkfo",  # 篡改猴（Tampermonkey）
    "cjpalhdlnbpafiamejdnhcphjbkeiagm",  # uBlock Origin
    "bpoadfkcbjbfhfodiogcnhhhpibjhbnh",  # 17MB 样本（前次探针可用）
]
DEFAULT_TIMEOUT = 30
DEFAULT_MAX_BYTES = 5 * 1024 * 1024
SNIPPET_LIMIT = 3
SNIPPET_WIDTH = 160


class _RecordingRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self):
        self.chain = []

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.chain.append({"status": code, "from": req.full_url, "to": newurl})
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def build_detail_urls(chrome_id, templates=None):
    """按候选模板生成详情页 URL 列表；chromeId 为空时抛 ValueError。"""
    if not chrome_id or not str(chrome_id).strip():
        raise ValueError("chromeId 不能为空")
    cid = str(chrome_id).strip()
    tpls = templates if templates else DEFAULT_URL_TEMPLATES
    return [t.format(chrome_id=urllib.parse.quote(cid)) for t in tpls]


def _decompress(body, encoding):
    enc = (encoding or "").lower().strip()
    if enc == "gzip":
        return gzip.decompress(body)
    if enc == "deflate":
        try:
            return zlib.decompress(body)
        except zlib.error:
            return zlib.decompress(body, -zlib.MAX_WBITS)
    return body


def fetch_page(url, timeout=DEFAULT_TIMEOUT, max_bytes=DEFAULT_MAX_BYTES):
    """GET 页面并跟随重定向。返回 (info, html_bytes)；不抛异常。"""
    t0 = time.perf_counter()
    redirects = _RecordingRedirectHandler()
    opener = urllib.request.build_opener(redirects)
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate",
        "Cache-Control": "no-cache",
    })
    info = {
        "ok": False, "url": url, "finalUrl": None, "status": None,
        "redirects": [], "headersMs": None, "elapsedMs": None,
        "contentType": None, "contentEncoding": None,
        "networkBytes": 0, "htmlBytes": 0, "truncatedByLimit": False,
        "error": None,
    }
    body = b""
    state = {"bytes": 0, "truncated": False}
    try:
        try:
            resp = opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            info["status"] = exc.code
            info["finalUrl"] = exc.geturl()
            info["headersMs"] = round((time.perf_counter() - t0) * 1000, 1)
            info["contentType"] = exc.headers.get("Content-Type") if exc.headers else None
            info["error"] = "HTTP {} {}".format(exc.code, exc.reason)
            return info, body
        info["status"] = getattr(resp, "status", None) or resp.getcode()
        info["headersMs"] = round((time.perf_counter() - t0) * 1000, 1)
        info["finalUrl"] = resp.geturl()
        hdrs = {k.lower(): v for k, v in resp.headers.items()}
        info["contentType"] = hdrs.get("content-type")
        info["contentEncoding"] = hdrs.get("content-encoding")
        chunks = []
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            state["bytes"] += len(chunk)
            if state["bytes"] > max_bytes:
                chunks.append(chunk[: max(0, max_bytes - (state["bytes"] - len(chunk)))])
                state["truncated"] = True
                break
            chunks.append(chunk)
        try:
            resp.close()
        except Exception:  # noqa: BLE001
            pass
        raw = b"".join(chunks)
        info["networkBytes"] = len(raw)
        try:
            body = _decompress(raw, info["contentEncoding"])
        except Exception as exc:  # noqa: BLE001
            info["error"] = "解压失败 {}: {}".format(type(exc).__name__, exc)
            body = raw
        info["htmlBytes"] = len(body)
        info["truncatedByLimit"] = state["truncated"]
        if info["status"] == 200 and body:
            info["ok"] = True
        elif info["error"] is None:
            info["error"] = "HTTP {}（body {} 字节）".format(info["status"], len(body))
    except Exception as exc:  # noqa: BLE001
        info["error"] = "{}: {}".format(type(exc).__name__, exc)
    finally:
        info["elapsedMs"] = round((time.perf_counter() - t0) * 1000, 1)
        info["redirects"] = list(redirects.chain)
    return info, body


def _norm(text):
    return re.sub(r"\s+", " ", text).strip()


def _snippets_from(text, pattern, flags=re.IGNORECASE, limit=SNIPPET_LIMIT):
    """在 text 中找出正则匹配，返回匹配值与带上下文的片段证据。"""
    out = []
    seen = set()
    for m in re.finditer(pattern, text, flags):
        matched = _norm(m.group(0))
        snippet = _norm(text[max(0, m.start() - 60): m.end() + 80])[:SNIPPET_WIDTH]
        key = (matched, snippet)
        if key in seen:
            continue
        seen.add(key)
        out.append({"match": matched[:120], "snippet": snippet})
        if len(out) >= limit:
            break
    return out


def _visible_text(html_text):
    stripped = re.sub(r"(?is)<script\b[^>]*>.*?</script>", " ", html_text)
    stripped = re.sub(r"(?is)<style\b[^>]*>.*?</style>", " ", stripped)
    stripped = re.sub(r"(?s)<[^>]+>", " ", stripped)
    return _norm(html_lib.unescape(stripped))


def _parse_json_ld(html_text):
    blocks = re.findall(
        r'(?is)<script\b[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html_text,
    )
    parsed, errors = [], []
    for raw in blocks:
        try:
            parsed.append(json.loads(raw.strip()))
        except Exception as exc:  # noqa: BLE001
            errors.append("{}: {}".format(type(exc).__name__, exc))
    return parsed, errors


def _parse_meta(html_text):
    meta = {}
    for tag in re.findall(r"(?is)<meta\b[^>]*>", html_text):
        key = None
        for attr in ("name", "property", "itemprop", "http-equiv"):
            m = re.search(r'(?i)\b{}\s*=\s*["\']([^"\']+)["\']'.format(attr), tag)
            if m:
                key = "{}:{}".format(attr, m.group(1))
                break
        if not key:
            continue
        cm = re.search(r'(?i)\bcontent\s*=\s*["\']([^"\']*)["\']', tag)
        meta[key] = html_lib.unescape(cm.group(1)) if cm else ""
    return meta


def _first_match(text, patterns):
    for pat in patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            return m
    return None


def _iso_utc(ts):
    try:
        return datetime.fromtimestamp(float(ts), timezone.utc).strftime("%Y-%m-%d")
    except Exception:  # noqa: BLE001
        return None


def extract_ds0(html_text):
    """解析页面内联 AF_initDataCallback(ds:0) 的结构化数组；结构不符时返回 None。"""
    m = re.search(r"AF_initDataCallback\(\{\s*key:\s*['\"]ds:0['\"]", html_text or "")
    if not m:
        return None
    dm = re.search(r"data\s*:", html_text[m.end():])
    if not dm:
        return None
    tail = html_text[m.end() + dm.end():].lstrip()
    try:
        data, _ = json.JSONDecoder().raw_decode(tail)
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(data, list) or not data or not isinstance(data[0], list):
        return None
    row0 = data[0]

    def at(seq, idx):
        return seq[idx] if isinstance(seq, list) and len(seq) > idx else None

    def num(x):
        return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None

    out = {
        "id": at(row0, 0) if isinstance(at(row0, 0), str) else None,
        "name": at(row0, 2) if isinstance(at(row0, 2), str) else None,
        "ratingRaw": num(at(row0, 3)),
        "ratingCount": num(at(row0, 4)),
        "description": at(row0, 6) if isinstance(at(row0, 6), str) else None,
        "website": at(row0, 7) if isinstance(at(row0, 7), str) else None,
        "users": num(at(row0, 14)),
        "version": None,
        "updatedTimestamp": None,
        "updatedIso": None,
        "createdTimestamp": None,
        "createdIso": None,
        "size": None,
        "languages": None,
        "categoryPath": None,
        "publisher": None,
    }
    rating = out["ratingRaw"]
    if rating is not None:
        out["ratingDisplay"] = round(float(rating), 1)
    cat = at(row0, 11)
    if isinstance(cat, list) and cat and isinstance(cat[0], str):
        out["categoryPath"] = cat[0]
    created = at(row0, 17)
    if isinstance(created, list) and created and num(created[0]) is not None:
        out["createdTimestamp"] = created[0]
        out["createdIso"] = _iso_utc(created[0])
    if len(data) > 13 and isinstance(data[13], str):
        out["version"] = data[13]
    if len(data) > 14 and isinstance(data[14], list) and data[14] and num(data[14][0]) is not None:
        out["updatedTimestamp"] = data[14][0]
        out["updatedIso"] = _iso_utc(data[14][0])
    if len(data) > 15 and isinstance(data[15], str):
        out["size"] = data[15]
    if len(data) > 16 and isinstance(data[16], list):
        out["languages"] = [x for x in data[16] if isinstance(x, str)]
    publisher_row = data[10] if len(data) > 10 and isinstance(data[10], list) else None
    if publisher_row and len(publisher_row) > 5 and isinstance(publisher_row[5], str):
        out["publisher"] = publisher_row[5]
    return out


def extract_listing_ids(html_text):
    """按出现顺序提取列表卡片上的 Chrome 扩展 ID（优先 data-item-id，去重；兜底扫描 32 位 a-p 串）。"""
    ids = re.findall(r'data-item-id=["\']([a-p]{32})["\']', html_text or "")
    if not ids:
        ids = re.findall(r"\b[a-p]{32}\b", html_text or "")
    seen, ordered = set(), []
    for cid in ids:
        if cid not in seen:
            seen.add(cid)
            ordered.append(cid)
    return ordered


def extract_fields(html_text):
    """从详情页 HTML 做多路候选提取，返回结构化摘要（不保证字段语义正确，只如实记录）。"""
    raw = html_text or ""
    title_m = re.search(r"(?is)<title[^>]*>(.*?)</title>", raw)
    title = _norm(html_lib.unescape(title_m.group(1))) if title_m else None
    canon_m = re.search(
        r'(?is)<link\b[^>]*rel=["\']canonical["\'][^>]*href=["\']([^"\']+)["\']', raw)
    canonical = canon_m.group(1) if canon_m else None

    json_ld, json_ld_errors = _parse_json_ld(raw)
    meta = _parse_meta(raw)

    af_keys = re.findall(r"AF_initDataCallback\(\s*\{\s*key:\s*['\"]([^'\"]+)['\"]", raw)
    script_tags = []
    for tag in re.findall(r"(?is)<script\b([^>]*)>", raw)[:40]:
        attrs = {}
        for attr in ("id", "type", "src", "nonce"):
            m = re.search(r'(?i)\b{}\s*=\s*["\']([^"\']*)["\']'.format(attr), tag)
            if m:
                attrs[attr] = m.group(1) if attr != "nonce" else "<redacted>"
        if attrs:
            script_tags.append(attrs)

    visible = _visible_text(raw)

    patterns = {
        "ratingValue": [
            r'"?ratingValue"?\s*:\s*"?([0-9]+(?:\.[0-9]+)?)',
            r'([0-9]\.[0-9])\s*(?:out of|/)\s*5',
        ],
        "ratingCount": [
            r'"?ratingCount"?\s*:\s*"?([0-9][0-9,]*)',
            r'"?reviewCount"?\s*:\s*"?([0-9][0-9,]*)',
        ],
        "usersText": [
            r"([0-9][0-9,.]*\s*[KMB]?\+?\s*(?:users|Users))",
            r'"?users"?\s*:\s*"?([^",}\s]{1,24})',
        ],
        "version": [
            r'Version\s*[:\s]\s*([0-9]+(?:\.[0-9]+){1,3})',
            r'"?version"?\s*:\s*"([^"]{1,32})"',
        ],
        "updatedText": [
            r'(?:Updated|Last updated)\s*:?\s*([A-Z][a-z]{2,8}\.?\s+\d{1,2},\s+\d{4})',
            r'"(?:lastUpdated|updateTime|updated)"\s*:\s*"?([^",}]{1,64})',
            r'"dateModified"\s*:\s*"([^"]+)"',
        ],
        "publishedText": [
            r'"datePublished"\s*:\s*"([^"]+)"',
            r'(?:Published|Added)\s*:?\s*([A-Z][a-z]{2,8}\.?\s+\d{1,2},\s+\d{4})',
        ],
    }
    extracted = {}
    evidence = {}
    for key, pats in patterns.items():
        m = _first_match(raw, pats)
        if m:
            extracted[key] = _norm(m.group(1) if m.groups() else m.group(0))
        else:
            tmatch = _first_match(visible, pats)
            if tmatch:
                extracted[key] = _norm(tmatch.group(1) if tmatch.groups() else tmatch.group(0))
        ev = []
        for pat in pats:
            ev.extend(_snippets_from(raw, pat))
        evidence[key] = ev[:SNIPPET_LIMIT]

    # 可见文本中的补充提取（评分星数/人数文本）
    rating_visible = _first_match(visible, [
        r"([0-9]\.[0-9])\s*\(?\s*([0-9][0-9,.]*[KMB]?)\s*(?:ratings|reviews)\)?",
    ])
    if rating_visible:
        extracted.setdefault("ratingText", _norm(rating_visible.group(0)))
        evidence.setdefault("ratingText", []).append({
            "match": _norm(rating_visible.group(0)),
            "snippet": _norm(visible[max(0, rating_visible.start() - 40): rating_visible.end() + 40])[:SNIPPET_WIDTH],
        })

    rank_ev = _snippets_from(visible, r"\b(?:rank|ranking|rankings)\b|排行|排名", limit=SNIPPET_LIMIT)
    rank_extracted = _first_match(raw, [
        r'"(?:rank|ranking|position)"\s*:\s*"?([^",}]{1,24})',
    ])
    if rank_extracted:
        extracted["rankValue"] = _norm(rank_extracted.group(1))
    evidence["rank"] = rank_ev

    structured = extract_ds0(raw)
    if structured:
        if structured.get("ratingDisplay") is not None:
            extracted["ratingValue"] = "{:.1f}".format(structured["ratingDisplay"])
        if structured.get("ratingCount") is not None:
            extracted["ratingCount"] = str(int(structured["ratingCount"]))
        if structured.get("users") is not None:
            extracted["usersCount"] = str(int(structured["users"]))
            extracted.setdefault("usersText", "{} users".format(int(structured["users"])))
        if structured.get("version"):
            extracted["version"] = structured["version"]
        if structured.get("updatedIso"):
            extracted["updatedText"] = structured["updatedIso"]
        if structured.get("createdIso"):
            extracted["publishedText"] = structured["createdIso"]
        if structured.get("categoryPath"):
            extracted["categoryPath"] = structured["categoryPath"]

    challenge_suspect = bool(re.search(
        r"unusual traffic|not a robot|captcha|automated queries|verify you are human",
        raw, re.IGNORECASE,
    ))

    return {
        "title": title,
        "canonical": canonical,
        "challengeSuspect": challenge_suspect,
        "meta": meta,
        "jsonLd": json_ld,
        "jsonLdErrors": json_ld_errors,
        "afInitKeys": af_keys,
        "scriptTags": script_tags,
        "structured": structured,
        "extracted": extracted,
        "evidence": evidence,
        "visibleTextSample": visible[:500],
    }


def build_category_urls(category_path, templates=None):
    path = str(category_path or "").strip("/")
    if not path:
        raise ValueError("category_path 不能为空")
    tpls = templates if templates else DEFAULT_CATEGORY_URL_TEMPLATES
    return [t.format(category_path=path) for t in tpls]


def probe_category(category_path, sample_id, templates=None, timeout=DEFAULT_TIMEOUT,
                   max_bytes=DEFAULT_MAX_BYTES, keep_pages=True,
                   pages_dir="probe-out/pages"):
    """抓取分类页，记录样本 ID 是否出现及出现顺序（仅作为排名信号的初步证据）。"""
    out = {
        "categoryPath": category_path, "ok": False, "url": None, "status": None,
        "finalUrl": None, "elapsedMs": None, "htmlBytes": None, "savedPage": None,
        "error": None, "uniqueIdCount": 0, "sampleIdOccurrences": 0,
        "samplePosition": None, "firstIds": [],
    }
    try:
        urls = build_category_urls(category_path, templates)
    except ValueError as exc:
        out["error"] = str(exc)
        return out
    errors = []
    for url in urls:
        out["url"] = url
        info, body = fetch_page(url, timeout=timeout, max_bytes=max_bytes)
        out.update(status=info["status"], finalUrl=info["finalUrl"],
                   elapsedMs=info["elapsedMs"], htmlBytes=info["htmlBytes"])
        if info["ok"]:
            html_text = body.decode("utf-8", errors="replace")
            ids = extract_listing_ids(html_text)
            out.update(
                ok=True, error=None,
                uniqueIdCount=len(ids),
                sampleIdOccurrences=html_text.count(sample_id),
                samplePosition=(ids.index(sample_id) + 1) if sample_id in ids else None,
                firstIds=ids[:10],
            )
            if keep_pages and pages_dir:
                os.makedirs(pages_dir, exist_ok=True)
                safe = re.sub(r"[^A-Za-z0-9._-]+", "-", category_path.strip("/")) or "category"
                saved = os.path.join(pages_dir, "category-{}.html".format(safe))
                with open(saved, "wb") as f:
                    f.write(body)
                out["savedPage"] = saved
            return out
        errors.append("{} -> {}".format(url, info["error"]))
    out["error"] = "分类页抓取失败：{}".format("; ".join(errors))
    return out


def runner_env():
    keys = (
        "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_WORKFLOW", "GITHUB_SHA",
        "GITHUB_REPOSITORY", "RUNNER_NAME", "RUNNER_OS", "RUNNER_ARCH",
    )
    info = {k: os.environ.get(k) for k in keys if os.environ.get(k)}
    info["python"] = platform.python_version()
    return info


def probe_webstore_details(chrome_ids, templates=None, timeout=DEFAULT_TIMEOUT,
                           max_bytes=DEFAULT_MAX_BYTES, keep_pages=True,
                           pages_dir="probe-out/pages", probe_categories=True,
                           category_templates=None):
    results = []
    for cid in chrome_ids:
        item = {
            "chromeId": cid, "ok": False, "usedUrl": None,
            "attempts": [], "page": None, "fields": None, "category": None,
        }
        try:
            urls = build_detail_urls(cid, templates)
        except ValueError as exc:
            item["error"] = str(exc)
            results.append(item)
            continue
        for url in urls:
            info, body = fetch_page(url, timeout=timeout, max_bytes=max_bytes)
            attempt = {
                "url": url, "ok": info["ok"], "status": info["status"],
                "finalUrl": info["finalUrl"], "elapsedMs": info["elapsedMs"],
                "htmlBytes": info["htmlBytes"], "error": info["error"],
            }
            item["attempts"].append(attempt)
            if info["ok"]:
                page = dict(info)
                saved = None
                if keep_pages and pages_dir:
                    os.makedirs(pages_dir, exist_ok=True)
                    saved = os.path.join(pages_dir, "{}.html".format(cid))
                    with open(saved, "wb") as f:
                        f.write(body)
                page["savedPage"] = saved
                item["page"] = page
                item["fields"] = extract_fields(body.decode("utf-8", errors="replace"))
                item["ok"] = True
                item["usedUrl"] = url
                break
        if not item["ok"]:
            item["error"] = "全部候选 URL 抓取失败：{}".format(
                "; ".join("{} -> {}".format(a["url"], a["error"]) for a in item["attempts"]))
        elif probe_categories:
            structured = (item["fields"] or {}).get("structured") or {}
            cat_path = structured.get("categoryPath")
            if cat_path:
                item["category"] = probe_category(
                    cat_path, cid, templates=category_templates, timeout=timeout,
                    max_bytes=max_bytes, keep_pages=keep_pages, pages_dir=pages_dir,
                )
        results.append(item)

    fields_present = {}
    for key in ("ratingValue", "ratingCount", "ratingText", "usersText", "usersCount",
                "version", "updatedText", "publishedText", "categoryPath", "rankValue"):
        fields_present[key] = sum(
            1 for r in results
            if (r.get("fields") or {}).get("extracted", {}).get(key) is not None
        )
    summary = {
        "attempted": len(results),
        "ok": sum(1 for r in results if r["ok"]),
        "failed": sum(1 for r in results if not r["ok"]),
        "jsonLdFound": sum(
            1 for r in results if (r.get("fields") or {}).get("jsonLd")
        ),
        "afInitFound": sum(
            1 for r in results if (r.get("fields") or {}).get("afInitKeys")
        ),
        "structuredFound": sum(
            1 for r in results if (r.get("fields") or {}).get("structured")
        ),
        "challengeSuspect": sum(
            1 for r in results if (r.get("fields") or {}).get("challengeSuspect")
        ),
        "categoryProbed": sum(1 for r in results if r.get("category")),
        "categoryFoundSample": sum(
            1 for r in results if (r.get("category") or {}).get("samplePosition") is not None
        ),
        "fieldsPresent": fields_present,
    }
    return {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "runner": runner_env(),
        "inputs": {
            "urlTemplates": templates or DEFAULT_URL_TEMPLATES,
            "categoryUrlTemplates": category_templates or DEFAULT_CATEGORY_URL_TEMPLATES,
            "timeoutSec": timeout,
            "maxBytes": max_bytes,
            "keepPages": keep_pages,
            "probeCategories": probe_categories,
        },
        "results": results,
        "summary": summary,
    }


def summary_markdown(report):
    lines = [
        "## Chrome Web Store 详情页探针结果",
        "",
        "| chromeId | ok | status | htmlBytes | elapsed | rating | ratingCount | users | version | updated | category | categoryPos |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in report["results"]:
        page = r.get("page") or {}
        fields = r.get("fields") or {}
        ext = fields.get("extracted") or {}
        cat = r.get("category") or {}
        lines.append("| {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
            r["chromeId"],
            "yes" if r.get("ok") else "no",
            page.get("status", "-"),
            page.get("htmlBytes", "-"),
            "-" if page.get("elapsedMs") is None else "{:.0f}ms".format(page["elapsedMs"]),
            ext.get("ratingValue") or ext.get("ratingText") or "-",
            ext.get("ratingCount") or "-",
            ext.get("usersCount") or ext.get("usersText") or "-",
            ext.get("version") or "-",
            ext.get("updatedText") or "-",
            ext.get("categoryPath") or "-",
            "-" if cat.get("samplePosition") is None else "{} / {}".format(
                cat.get("samplePosition"), cat.get("uniqueIdCount")),
        ))
    s = report["summary"]
    lines.extend([
        "",
        "summary: attempted={attempted} ok={ok} failed={failed} jsonLd={jsonLdFound} "
        "afInit={afInitFound} structured={structuredFound} challenge={challengeSuspect} "
        "categoryProbed={categoryProbed} categoryFoundSample={categoryFoundSample}".format(**s),
        "fieldsPresent: {}".format(json.dumps(s["fieldsPresent"], ensure_ascii=False)),
    ])
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="GitHub Actions Chrome Web Store 详情页探针")
    ap.add_argument("--chrome-id", action="append", default=[], help="可重复；为空时用内置样本")
    ap.add_argument("--url-template", action="append", default=[],
                    help="详情页 URL 模板（含 {chrome_id}），可重复；默认内置新旧站两个模板")
    ap.add_argument("--category-template", action="append", default=[],
                    help="分类页 URL 模板（含 {category_path}），可重复；默认内置新站模板")
    ap.add_argument("--no-category", action="store_true", help="不抓取分类页")
    ap.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    ap.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    ap.add_argument("--out", default="probe-out/webstore-detail-result.json")
    ap.add_argument("--pages-dir", default="probe-out/pages")
    ap.add_argument("--no-keep-pages", action="store_true")
    ap.add_argument("--summary-markdown", default="")
    ap.add_argument("--fail-on-error", action="store_true")
    args = ap.parse_args(argv)

    chrome_ids = [c.strip() for c in args.chrome_id if c.strip()] or list(DEFAULT_CHROME_IDS)
    templates = [t.strip() for t in args.url_template if t.strip()] or None
    category_templates = [t.strip() for t in args.category_template if t.strip()] or None
    report = probe_webstore_details(
        chrome_ids, templates=templates, timeout=args.timeout,
        max_bytes=args.max_bytes, keep_pages=not args.no_keep_pages,
        pages_dir=args.pages_dir, probe_categories=not args.no_category,
        category_templates=category_templates,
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
