# 2026-12-19 CRX 流式下载探针实施记录

## 本地实现

- 新增 `probe_crx_stream.py`：resolve 302 + 流式 GET（64KB 分块、sha256、`Cr24` 魔数、`Content-Length` 完整性、重定向链、TTFB/总耗时/速率），产出 `probe-out/probe-result.json` 与 Markdown 摘要。
- 新增 `test_probe_crx_stream.py`：本地 `ThreadingHTTPServer` 假服务，覆盖正常下载、重定向链、截断检测、HTML 拦截页、HTTP 500、解析失败跳过、CLI 端到端。
- 新增 `.github/workflows/crx-stream-probe.yml`：`workflow_dispatch` 触发，run 本地单测 → 跑探针 → 上传结果 artifact。

## 本地闸门

```text
$ cd crx-download-probe && python3 -m unittest -v test_probe_crx_stream.py
Ran 13 tests in 2.575s
OK
（退出码 0）
```

## GitHub Actions 实跑

【待回填】创建 GitHub 仓库、推送并触发 workflow 后记录 run id、各样本 resolve/download 结果、字节数、耗时、速率、artifact 核对结论。
