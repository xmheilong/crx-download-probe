# crx-download-probe 详细规划

> 红线见 [根 AGENTS.md](../../AGENTS.md)，契约见 [crx-download-probe 契约](../../shared/crx-download-probe/data_contract.md)。

## 1. 职责与边界

- **做什么**：一次性探针实验，验证 GitHub Actions Runner（海外）能否：
  1. 解析并流式下载 CRX 文件本体（`probe_crx_stream.py`）；
  2. 抓取 Chrome Web Store 插件详情页并提取评分 / 用户数 / 版本 / 更新时间 / 排名信号（`probe_webstore_detail.py`）。
- **唯一性**：全工作区唯一承载「Actions Runner 侧 CRX 本体下载、Google 商店详情页抓取」实验证据的工程。
- **不做什么**：不接入生产分发/下载队列/网盘任务/定时调度；不做全量批量与并发压测。

## 2. 已落地清单

| 项 | 说明 | 状态 |
|---|---|---|
| 探针脚本 A | `probe_crx_stream.py`：resolve 302 + 流式 GET + sha256 + `Cr24` 魔数 + 完整性校验 | 【已落地 2026-12-19】 |
| 本地单测 A | `test_probe_crx_stream.py`：本地 HTTP 假服务 13 用例，全绿 | 【已落地 2026-12-19】 |
| Actions workflow A | `.github/workflows/crx-stream-probe.yml`：`workflow_dispatch` 手触发，上传结果 artifact | 【已落地+已实测 2026-12-19】 |
| Actions 实跑结论 A | 4 条可用样本全部 `status=200`、`Cr24` 正确、字节数一致；最大 17.06MB 耗时 291.4ms（55.83MB/s）；原 49.58MB 样本 `elcadehh...` 返回 204 不可用 | 【已落地 2026-12-19】 |
| 探针脚本 B | `probe_webstore_detail.py`：详情页抓取 + 原始 HTML 落盘 + JSON-LD/meta/内联数据/可见文本候选提取 | 【已落地 2026-12-19】 |
| 本地单测 B | `test_probe_webstore_detail.py`：本地 HTTP 假服务 17 用例，全绿 | 【已落地 2026-12-19】 |
| Actions workflow B | `.github/workflows/webstore-detail-probe.yml`：`workflow_dispatch` 手触发，上传 JSON + 原始页面 artifact | 【已落地 2026-12-19（待实测）】 |

## 3. 实施路线

1. 本地实现 + 13 单测通过（已完成）。
2. 建独立 GitHub 仓库并推送，`workflow_dispatch` 实跑默认两个样本（已完成，run `50494132038`）。
3. 核对探针结果（可达性、字节数、`Cr24`、耗时、速率、失败项），回填实施记录，决定是否将「Actions 回源取 CRX」纳入后续设计（已完成核对，结论成立；生产接入另行立项）。
4. 新增探针 B（Chrome Web Store 详情页）：本地 17 单测通过；推送后在 Actions `workflow_dispatch` 实跑，核对是否可达、页面含哪些字段（评分 / 用户数 / 版本 / 更新时间 / 排名信号），再决定是否做精确解析或榜单/排名探针。

## 4. 验收标准

- 本地 `python3 -m unittest -v test_probe_crx_stream.py test_probe_webstore_detail.py` 退出码 0（30 tests OK，已通过）。
- Actions 实跑探针 A 产出 `probe-out/probe-result.json`，可用样本 `resolve.ok=true`、`download.ok=true`、`complete=true`、`crxMagic=true`，字节数与 `Content-Length` 一致（已通过：1.72MB / 0.70MB / 13.59MB / 17.06MB 四条）。
- Actions 实跑探针 B 产出 `probe-out/webstore-detail-result.json` 与 `probe-out/pages/*.html`，记录 HTTP 状态、最终 URL、耗时、字节数、提取到的候选字段与原文证据；失败项如实记录。
- 实测结果写入对应 `docs/plans/2026-12-19-crx-stream-probe-impl.md` 与 `docs/plans/2026-12-19-webstore-detail-probe-impl.md`。
- 原 49.58MB 样本 `elcadehh...` 当前 204，不作为验收阻塞项，已如实记录。

## 5. 风险与应对

| 风险 | 影响 | 应对 |
|---|---|---|
| Runner 共享 IP 被 Google 限流 / 返回验证页 | 探针失败或非 `Cr24` / 非 200 | 结果如实记录 status/magic/bytes/`challengeSuspect`；小批量样本先验证，不盲目扩量 |
| 大文件下载超时或断流 | 49.58MB 样本不完整 | 记录 `complete`/`error`/已收字节；可调 `timeout_sec` 复跑 |
| 商店详情页为纯前端渲染或字段被混淆编码 | 候选正则可能提取不到字段 | 同时落盘原始 HTML artifact，先证明可达与页面结构，再定精确解析器；不把未提取到当「字段不存在」 |
| Actions 配额消耗 | 公开仓库 Actions 不限量；私有仓库 2000 分钟/月 | 单次探针仅数条样本，job 上限 30 分钟；不设定时 |
| 实验结果被误当生产能力 | 越界承诺 | 本工程只做实验；生产接入须另行立项并经用户确认 |
