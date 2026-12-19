# 2026-12-19 CRX 流式下载探针设计

## 背景

- 已核实：`margin-broadcast` 的 `crx_resolver.py` 只在 Actions 上验证过 `chromeId → 302 Location` 直链解析（`crx-resolve.yml`），不经手文件本体；`crx-offline-test.yml` 只把直链交给网盘服务端拉取。
- 已核实：Worker 侧（`web-tool/src/worker.ts`）做过流式反代 49.58MB 验证，但那是 Cloudflare Worker，不是 GitHub Actions Runner。
- 未验证：Actions Runner 能否直接 GET 最终直链（`googleusercontent` / `redirector`）并完整拿到 CRX 文件本体；这是「GitHub Actions 回源取 CRX」是否成立的关键缺口。

## 目标

在独立子项目 `crx-download-probe/`（与 `web-tool`、`margin-broadcast` 平级）里做一个一次性探针，用 `workflow_dispatch` 在海外 Runner 上实跑，拿到可核对的证据：

1. `chromeId` 解析是否成功（302 状态、最终直链 host）；
2. 对最终直链流式 GET 是否成功（HTTP 状态、重定向链、TTFB、总耗时、速率）；
3. 文件完整性（字节数与 `Content-Length` 一致、`Cr24` 魔数、sha256）；
4. 失败项如实记录（超时、断流、非 200、非 CRX 内容）。

## 非目标

- 不接入生产分发链路、下载队列、网盘任务或定时调度；
- 不做全量批量、并发压测、断点续传状态机；
- 不改动 `margin-broadcast/`、`web-tool/` 代码与数据。

## 方案

- **样本**：默认两个 chromeId：`dhdgffkkebhmkfjojejmpbldmpobfkfo`（篡改猴，小文件基线）与 `elcadehhbookepeigdlebkccehjnfphd`（已知最大 49.58MB / 51988398 bytes）。
- **脚本**：`probe_crx_stream.py`，仅依赖 Python 标准库：
  - `resolve_crx_url`：NoRedirect 只取 302 `Location`（带 `Range: bytes=0-0`，UA `crx-download-probe/1.0`）；
  - `stream_download`：`urllib` 跟随重定向并记录每一跳；`Accept-Encoding: identity` 避免压缩改变字节流；64KB 分块读取、增量 sha256、记录首字节时间；检查 `Content-Length` 与实际字节数、前 4 字节 `Cr24`；可选写盘到 `probe-out/bodies/<chromeId>.crx`；捕获 `IncompleteRead` / 超时 / 连接错误并保留已读字节。
  - 输出 `probe-out/probe-result.json`（原子替换写入）与 Markdown 摘要（写入 `$GITHUB_STEP_SUMMARY`）。
- **触发与产出**：`.github/workflows/crx-stream-probe.yml` 仅 `workflow_dispatch`，`permissions: contents: read`，无 secret；结果 artifact 保留 14 天；默认不传 CRX 本体（`keep_bodies=false`）。
- **本地验证**：`test_probe_crx_stream.py` 起本地 `ThreadingHTTPServer` 模拟 302、正常 body、重定向、截断、HTML 拦截页、500，覆盖解析、流式下载、probe 汇总与 CLI 端到端。
- **工程形式**：独立目录 + 独立 git 库 + 独立 GitHub 公开仓库 `crx-download-probe`；契约 `shared/crx-download-probe/data_contract.md` 定义结果 schema。

## 边界与红线

- 空结果不得覆盖好数据：本工程只产出探针 JSON，不写任何生产清单。
- 凭据：不使用、不打印任何 token/secret。
- 外部动作：GitHub 仓库创建与推送属实验所需，本轮经用户「先试一下」明确要求后执行；仅推送到探针自己的仓库。
