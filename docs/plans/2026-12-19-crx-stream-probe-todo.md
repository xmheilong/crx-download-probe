# 2026-12-19 CRX 流式下载探针 TODO

- [x] 设计落盘（design）
- [x] 探针脚本 `probe_crx_stream.py`
- [x] 本地单测 13 用例通过
- [x] GitHub Actions workflow `crx-stream-probe.yml`
- [x] 子项目文档（AGENTS / README / docs/plan）
- [x] 根文档与 shared 契约同步
- [x] git init + 本地提交
- [x] 创建 GitHub 仓库 `xmheilong/crx-download-probe` 并推送
- [x] `workflow_dispatch` 实跑默认两样本并下载 artifact（run `50494132038`）
- [x] 大文件样本补测 + 原 49.58MB 样本复测（run `50494252087`、`50494340518`）
- [x] 回填实施记录中的实跑结果
- [ ] （后续）若探针成立，另行立项评估「Actions 回源取 CRX」是否进入生产方案
