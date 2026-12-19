# 2026-12-19 Chrome Web Store 详情页探针实施记录

## 本地实现

- 新增 `probe_webstore_detail.py`：抓取详情页 HTML（新旧站模板回退、重定向记录、gzip/deflate 解压、max_bytes 截断）并做多路候选提取（`AF_initDataCallback(ds:0)` 结构化数组 / JSON-LD / meta / 可见文本正则），保留证据片段；按详情页分类抓取分类页并记录样本出现位置（排名信号初探）；原始页面落盘。
- 新增 `test_probe_webstore_detail.py`：本地 `ThreadingHTTPServer` 假服务 23 用例，不联网。
- 新增 `.github/workflows/webstore-detail-probe.yml`：`workflow_dispatch` 触发，先跑两份单测，再跑探针，上传 `webstore-detail-probe-result` artifact。

## 本地闸门

```text
$ cd crx-download-probe && python3 -m unittest -v test_probe_webstore_detail.py test_probe_crx_stream.py
Ran 36 tests in 4.866s
OK
（退出码 0；探针 B 23 用例 + 探针 A 13 用例）
```

## GitHub Actions 实跑

（待填入 Actions 结果）
