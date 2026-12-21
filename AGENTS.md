# AGENTS.md · crx-download-probe（GitHub Actions 探针工程）

> 工程级约定，从根 [AGENTS.md](../AGENTS.md) 派生，与 `margin-broadcast`、`web-tool` 平级且互不依赖。
> 事实见 [README.md](README.md)，契约见 [../shared/crx-download-probe/data_contract.md](../shared/crx-download-probe/data_contract.md)，公共契约见 [../shared/common_contract.md](../shared/common_contract.md)。

## 本工程强制约定

1. **只允许**做一次性探针实验，当前包含三项：验证 GitHub Actions Runner 能否解析并流式下载 CRX 本体（`probe_crx_stream.py`）；验证 Runner 能否抓取 Chrome Web Store 详情页并提取评分 / 用户数 / 版本 / 更新时间 / 排名信号（`probe_webstore_detail.py`）；验证 CRX 直链的 Range / 多线程分段 / 断点续传能力（`probe_crx_range.py`）。**禁止**接入生产下载队列、网盘分发或定时调度。
2. **必须**把每次探针结果（含失败项）如实写入 `probe-out/probe-result.json`（CRX 流式下载）、`probe-out/webstore-detail-result.json`（商店详情页）或 `probe-out/crx-range-result.json`（Range / 多线程 / 断点续传），schema 以 `shared/crx-download-probe/data_contract.md` 为准。
3. **禁止**在脚本或 workflow 中写入任何 token / secret；workflow 仅使用内置 `GITHUB_*` 环境变量与 `permissions: contents: read`。
4. **只允许**写本工程目录 `crx-download-probe/` 与 `shared/crx-download-probe/`；其他工程目录只读、禁写。
5. **必须**遵守 `shared/common_contract.md` §2 的共用运行约定，本文件不复写细则、不得自行另定。
6. **冲突时以根为准**：与根 `AGENTS.md` 冲突时，根的红线不得弱化；红线之外就近以本文件为准。

## 验证命令

- `python3 -m unittest -v test_probe_crx_stream.py test_probe_webstore_detail.py test_probe_crx_range.py`，退出码必须 0（本地 HTTP 假服务，共 48 用例，不联网）。
- 真实网络验证**只允许**在 GitHub Actions 上经 `workflow_dispatch` 触发 `.github/workflows/crx-stream-probe.yml`、`.github/workflows/webstore-detail-probe.yml` 或 `.github/workflows/crx-range-probe.yml`；**禁止**在本机绕过 Runner 直接访问 Google。
- 实测结果**必须**回填到 `docs/plans/2026-12-19-crx-stream-probe-impl.md`、`docs/plans/2026-12-19-webstore-detail-probe-impl.md` 或 `docs/plans/2026-12-21-crx-range-probe-impl.md`。

## 事实源与文档

- 本工程契约：[../shared/crx-download-probe/data_contract.md](../shared/crx-download-probe/data_contract.md)。
- 公共契约：[../shared/common_contract.md](../shared/common_contract.md)（共用运行约定见 §2）。
- 详设：[README.md](README.md)、[docs/plan.md](docs/plan.md)、`docs/plans/2026-12-19-crx-stream-probe-*`、`docs/plans/2026-12-19-webstore-detail-probe-*`、`docs/plans/2026-12-21-crx-range-probe-*`。
- 本工程 `docs/` 下文档由本 `AGENTS.md` + `README.md` 派生，不是独立事实源。

## 开发方式

- **规划落盘**：设计与实施记录写入 `docs/plans/YYYY-MM-DD-<主题>-{design,impl,todo}.md`（硬规则：根 `.codebuddy/rules/docs.mdc`）。
- **用 superpowers + gitnexus 两个技能辅助开发**：改代码前查影响/爆炸半径。
- **不猜测、直接答**：不擅自扩展探针范围。

## 边界

- 不做生产 CRX 分发、不做网盘下发、不做监控告警与失败补偿状态机。
- 不做全量批量下载或并发压测；探针只覆盖小批量样本。
- 不修改 `margin-broadcast/`、`web-tool/`、`shared/` 根公共文件；确需登记交根代写。
