# 2026-12-21 CRX 通道 Range / 多线程 / 断点续传探针 TODO

- [x] 设计落盘（design）
- [x] 探针脚本 `probe_crx_range.py`（HEAD / Range 6 项 / 4 线程分段 / 断点续传双策略）
- [x] 本地单测 `test_probe_crx_range.py` 11 用例通过（全套 48 用例通过）
- [x] 回填设计与实施文档（`docs/plans/2026-12-21-crx-range-probe-{design,impl,todo}.md`）
- [x] GitHub Actions workflow `crx-range-probe.yml`
- [x] 推送探针仓库并实跑 Run 1（`50703994176`，2 样本）
- [x] 发现 17MB 样本开区间/后缀/越界 500 后补充开/闭区间对比与续传回退并实跑 Run 2（`50704203726`，4 样本）
- [x] 更新探针契约 `shared/crx-download-probe/data_contract.md`（schema + 变更登记）
- [x] 同步 README / AGENTS / docs/plan.md 与 cf-download-bridge 技能文档结论
- [x] 本地 git 与远端 ref 对齐、提交文档
- [ ] （后续）若要在生产/技能脚本中启用多线程或续传，另行立项：必须使用显式闭区间并做 500 重试与完整性校验
