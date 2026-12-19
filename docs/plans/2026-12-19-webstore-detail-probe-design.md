# 2026-12-19 Chrome Web Store 详情页探针设计

## 背景

- 已知：本机可达 `chajianxw.com`（插件网）但不可达 Google（`clients2.google.com` 超时），因此「Google 商店口径的评分 / 排名 / 更新信息」本机拿不到。
- 刚验证：GitHub Actions 海外 Runner 能直接访问 Google（CRX 流式下载成立）。
- 待验证：Runner 能否抓取 Chrome Web Store 插件详情页，并从中拿到评分、评分人数、用户数、版本、更新时间、排名相关信号；页面结构（JSON-LD / 内联数据 / 可见文本）未知。

## 目标

在既有探针工程 `crx-download-probe/` 内新增一次性探针（不新建工程）：

1. 按 `chromeId` 抓取详情页，默认依次尝试 `https://chromewebstore.google.com/detail/<id>?hl=en&gl=US` 与 `https://chrome.google.com/webstore/detail/<id>?hl=en&gl=US`；
2. 记录 HTTP 状态、最终 URL、重定向链、耗时、字节数、是否疑似验证码/拦截页、是否截断；
3. 把原始 HTML 落盘为 artifact，并从页面做多路候选提取：JSON-LD、meta 标签、`AF_initDataCallback` 键、`AF_initDataCallback(ds:0)` 结构化数组（评分原始值/评分人数/用户数/版本/更新时间与发布时间时间戳/大小/语言/分类/发布者）、内联数据关键字、可见文本正则；
4. 按详情页分类顺带抓取分类页（`/category/extensions/<category_path>`），记录样本 ID 是否出现与出现顺序（排名信号初探），同样落盘 HTML；
5. 失败项如实记录，不把验证页/空页当成功。

## 非目标

- 不接入 `web-tool` / `margin-broadcast` 生产链路，不写生产清单；
- 不做全量抓取、并发压测、定时调度；
- 不在本探针里定稿「排名」口径（先看页面是否含排名信号，再决定是否另做榜单页探针）。

## 方案

- **脚本**：`probe_webstore_detail.py`（Python 标准库）：
  - `fetch_page`：真实 Chrome UA + `Accept-Language: en-US`，跟随重定向并记录链，支持 gzip/deflate 解压，按 `max_bytes`（默认 5MB）截断并标记；
  - `extract_fields`：解析 `<title>` / canonical / meta / JSON-LD / `AF_initDataCallback` 键；`extract_ds0` 解析 `ds:0` 结构化数组；对原始 HTML 与去标签可见文本同时做正则提取，保留 `match` + 上下文 `snippet` 证据；识别 `captcha` / `unusual traffic` 等疑似拦截信号；
  - `probe_category`：抓取分类页并提取页面内 32 位扩展 ID 的出现顺序，记录样本出现次数与位置（非官方排名，仅探明分类页是否含排序信号）；
  - `probe_webstore_details`：逐样本尝试候选 URL 模板，首个 200 且非空 HTML 即采用；落盘 `probe-out/pages/<chromeId>.html`、`probe-out/pages/category-<分类>.html`；产出 `probe-out/webstore-detail-result.json` 与 Markdown 摘要。
- **触发与产出**：`.github/workflows/webstore-detail-probe.yml`，仅 `workflow_dispatch`，`permissions: contents: read`，无 secret；artifact 名 `webstore-detail-probe-result`（JSON + 原始页面，保留 14 天）。
- **默认样本**：篡改猴 `dhdgffkkebhmkfjojejmpbldmpobfkfo`、uBlock Origin `cjpalhdlnbpafiamejdnhcphjbkeiagm`、17MB 样本 `bpoadfkcbjbfhfodiogcnhhhpibjhbnh`。
- **本地验证**：`test_probe_webstore_detail.py` 用本地 `ThreadingHTTPServer` 覆盖 URL 生成、正常抓取、gzip 解压、重定向链、404/500、max_bytes 截断、JSON-LD/可见文本提取、`ds:0` 结构化解析、分类页位置探测、排名信号、验证码识别、模板回退、CLI 端到端与 `--fail-on-error`。

## 边界与红线

- 空结果不得覆盖好数据：本探针只写 `probe-out/`，不写任何生产数据。
- 凭据：不使用、不打印任何 token/secret。
- 真实网络验证只在 GitHub Actions 上执行；本机只用假服务做逻辑测试。
