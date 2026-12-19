# 2026-12-19 Chrome Web Store 详情页探针 TODO

- [x] 设计落盘（design）
- [x] 探针脚本 `probe_webstore_detail.py`
- [x] 本地单测 24 用例通过（合计 37 用例）
- [x] GitHub Actions workflow `webstore-detail-probe.yml`
- [x] 子项目文档（AGENTS / README / docs/plan）与契约登记
- [x] 推送并 `workflow_dispatch` 实跑，取回 artifact 核对（run `50496903279`、`50497685936`、`50498499704`）
- [x] 回填实施记录中的实跑结果
- [ ] （后续）换掉失效的 uBlock Origin 样本并验证分类页排序参数（如 Highest rated）与分页
- [ ] （后续）若接入 `web-tool` 详情更新，另行立项：定排名口径、限速/断点/空结果闸门、精确解析器
