# crx-download-probe 详细规划

> 红线见 [根 AGENTS.md](../../AGENTS.md)，契约见 [crx-download-probe 契约](../../shared/crx-download-probe/data_contract.md)。

## 1. 职责与边界

- **做什么**：一次性探针实验，验证 GitHub Actions Runner 能否解析并流式下载 CRX 文件本体。
- **唯一性**：全工作区唯一承载「Actions Runner 侧 CRX 本体下载」实验证据的工程。
- **不做什么**：不接入生产分发/下载队列/网盘任务/定时调度；不做全量批量与并发压测。

## 2. 已落地清单

| 项 | 说明 | 状态 |
|---|---|---|
| 探针脚本 | `probe_crx_stream.py`：resolve 302 + 流式 GET + sha256 + `Cr24` 魔数 + 完整性校验 | 【已落地 2026-12-19】 |
| 本地单测 | `test_probe_crx_stream.py`：本地 HTTP 假服务 13 用例，全绿 | 【已落地 2026-12-19】 |
| Actions workflow | `.github/workflows/crx-stream-probe.yml`：`workflow_dispatch` 手触发，上传结果 artifact | 【已落地 2026-12-19（未实测）】 |

## 3. 实施路线

1. 本地实现 + 13 单测通过（已完成）。
2. 建独立 GitHub 仓库并推送，`workflow_dispatch` 实跑默认两个样本。
3. 核对探针结果（可达性、字节数、`Cr24`、耗时、速率、失败项），回填实施记录，决定是否将「Actions 回源取 CRX」纳入后续设计。

## 4. 验收标准

- 本地 `python3 -m unittest -v test_probe_crx_stream.py` 退出码 0（13 tests OK）。
- Actions 实跑产出 `probe-out/probe-result.json`，两个默认样本（篡改猴 + 49.58MB 最大文件）均 `resolve.ok=true`、`download.ok=true`、`complete=true`、`crxMagic=true`，字节数与已知值一致。
- 实测耗时、速率、字节数写入 `docs/plans/2026-12-19-crx-stream-probe-impl.md`。

## 5. 风险与应对

| 风险 | 影响 | 应对 |
|---|---|---|
| Runner 共享 IP 被 Google 限流 / 返回验证页 | 探针失败或非 `Cr24` | 结果如实记录 status/magic/bytes；小批量样本先验证，不盲目扩量 |
| 大文件下载超时或断流 | 49.58MB 样本不完整 | 记录 `complete`/`error`/已收字节；可调 `timeout_sec` 复跑 |
| Actions 配额消耗 | 私有仓库 2000 分钟/月 | 单次探针 2 条样本，job 上限 30 分钟；不设定时 |
| 实验结果被误当生产能力 | 越界承诺 | 本工程只做实验；生产接入须另行立项并经用户确认 |
