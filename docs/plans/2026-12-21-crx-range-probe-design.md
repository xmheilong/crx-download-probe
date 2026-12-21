# 2026-12-21 CRX 通道 Range / 多线程 / 断点续传探针设计

## 背景

- 已有探针 A（`probe_crx_stream.py`，2026-12-19）证明：Actions Runtime 可完成 `chromeId → 302 → clients2.googleusercontent.com/crx/blobs/...` 单连接全量流式下载，4 条样本 `Cr24` / sha256 / 字节数一致。
- 未验证：该直链是否支持 HTTP Range（`206 Partial Content`）、是否能并发多连接分段下载、是否支持中断后按偏移续传。这决定后续若在 Runner 侧做分段/续传下载是否可行。
- 用户 2026-12-21 明确要求：验证这个通道的多线程下载、断点续传能力。

## 目标

在 GitHub Actions 海外 Runner 上对 CRX 最终直链实测并产出可核对证据：

1. `HEAD` 与 `GET Range` 能力：`Accept-Ranges`、`ETag`、`Last-Modified`、单字节 / 中段 / 开区间 / 闭区间 / 后缀 / 越界区间的状态码与 `Content-Range`；
2. 多线程分段：按字节切 N 段（默认 4）并发 Range 请求，按序拼接后的 sha256、字节数、`Cr24` 魔数与单连接 baseline 一致；
3. 断点续传：先 GET 读取前 K 字节（默认 256KiB）后主动断开连接，再用 Range 从 K 续传并拼接校验；
4. 续传时用重新解析得到的新直链复测，记录新旧直链是否一致；
5. 所有失败项（状态码、响应体摘要、错误）如实写入结果 JSON。

## 非目标

- 不做生产下载队列、重试状态机、网盘分发或定时调度；
- 不做并发压测或全量批量；仅小样本（1.7MB / 0.7MB / 13.6MB / 17MB）与 4 线程；
- 不改动 `margin-broadcast/`、`web-tool/`；不写任何生产清单。

## 方案

- **脚本**：`probe_crx_range.py`（纯标准库，复用 `probe_crx_stream.py` 的解析与 baseline 流式下载）：
  - `head_probe`：HEAD 请求记录 `Accept-Ranges` / `Content-Length` / `Content-Type` / `ETag` / `Last-Modified`；
  - `fetch_range`：带 `Range` 头的 GET，记录状态、`Content-Range`、读取字节数、sha256、`Cr24`，并截取错误响应体前 256 字节；检测服务器忽略 Range 返回 200 的情况；
  - `range_capability`：`bytes=0-0`、中段闭区间、开区间 `bytes=K-`、闭区间 `bytes=K-(total-1)`、后缀 `bytes=-64`、越界 `bytes=(total+100)-(total+200)`；
  - `multi_thread_download`：按字节均分为 N 段（上限 16），`ThreadPoolExecutor` 并发闭区间 Range 请求，逐段校验 206 / `Content-Range` / 字节数，按序拼接后对比 baseline sha256；
  - `resume_download`：双策略续传——先试开区间 `bytes=K-`，失败再试闭区间 `bytes=K-(total-1)`，记录各自结果与 `resumeMethod`；再用重新解析的直链以成功策略复测；
  - 输出 `probe-out/crx-range-result.json`（原子写入）与 Markdown 摘要（写入 `$GITHUB_STEP_SUMMARY`）。
- **触发与产物**：`.github/workflows/crx-range-probe.yml`，仅 `workflow_dispatch`，`permissions: contents: read`，无 secret；输入 `chrome_ids` / `prodversion` / `threads` / `resume_at_bytes` / `timeout_sec`；artifact 名 `crx-range-probe-result`（保留 14 天）。
- **本地验证**：`test_probe_crx_range.py` 起本地 `ThreadingHTTPServer` 支持 Range/206/416、忽略 Range 返回 200、以及「开区间返回 500 但闭区间 206」三种服务端行为，覆盖能力探测、多线程拼接、续传回退、新直链续传、CLI 端到端。
- **契约**：结果 schema 与 artifact 约定登记到 `shared/crx-download-probe/data_contract.md`。

## 边界与红线

- 真实网络验证只在 Actions Runner 上做，本机不直连 Google；本地只跑离线单测。
- 不写 token/secret，不打印凭据。
- 失败项必须如实落盘，不得把失败改写成成功。
- 空结果不得覆盖好数据：探针只写 `probe-out/`（已 gitignore），不入库、不写生产清单。
