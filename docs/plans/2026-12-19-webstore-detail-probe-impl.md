# 2026-12-19 Chrome Web Store 详情页探针实施记录

## 本地实现

- 新增 `probe_webstore_detail.py`：抓取详情页 HTML（新旧站模板回退、重定向记录、gzip/deflate 解压、max_bytes 截断）并做多路候选提取：
  - `extract_ds0`：解析页面内联 `AF_initDataCallback(ds:0)` 结构化数组，得到评分原始值/显示值、评分人数、用户数、版本、更新时间/发布时间时间戳与 ISO 日期、大小、语言、分类路径、发布者；
  - 保留 JSON-LD / meta / 可见文本正则候选与证据片段；
  - `probe_category`：按详情页分类抓取分类页，按列表卡片 `data-item-id` 顺序记录样本 ID 的出现位置（排名信号初探）；
  - 原始详情页与分类页 HTML 落盘到 `probe-out/pages/`。
- 新增 `test_probe_webstore_detail.py`：本地 `ThreadingHTTPServer` 假服务 24 用例，不联网。
- 新增 `.github/workflows/webstore-detail-probe.yml`：`workflow_dispatch` 触发，先跑两份单测，再跑探针，上传 `webstore-detail-probe-result` artifact（JSON + 原始页面）。

## 本地闸门

```text
$ cd crx-download-probe && python3 -m unittest -v test_probe_webstore_detail.py test_probe_crx_stream.py
Ran 37 tests in 4.383s
OK
（退出码 0；探针 B 24 用例 + 探针 A 13 用例）
```

## GitHub Actions 实跑

Runner：`ubuntu-26.04` / Python 3.12.16 / Linux；三次 workflow 均成功（每次 job 约 14–17s），无验证页（`challengeSuspect=0`）。

| run | 目的 | 结论 |
|---|---|---|
| `50496903279` | 首版候选提取 | 3/3 详情页 200；篡改猴 / 沉浸式翻译提取到评分、用户数、版本、更新时间；uBlock Origin 返回空标题页 |
| `50497685936` | 加入 `ds:0` 结构化解析 + 分类页探测 | 2 个有效样本全部取到 `structured` 字段；分类页可抓；发现测试自检会写 `probe-out`，同轮修正 |
| `50498499704` | 修正分类页位置按列表卡片计数后复跑 | 3/3 详情页 200；2/2 有效样本 `structured` 字段齐全；分类页 32 条首屏列表可抓 |

### Run 3（`50498499704`）详情页实测

输入默认三样本：`dhdgffkkebhmkfjojejmpbldmpobfkfo,cjpalhdlnbpafiamejdnhcphjbkeiagm,bpoadfkcbjbfhfodiogcnhhhpibjhbnh`，`hl=en&gl=US`。

| chromeId | HTTP | 最终 URL | HTML 大小 | 耗时 | 结构化字段（`ds:0`） |
|---|---|---|---|---:|---|
| `dhdgffkkebhmkfjojejmpbldmpobfkfo`（篡改猴） | 200 | `chromewebstore.google.com/detail/tampermonkey/...` | 894,344 B | 501.1ms | 评分 `4.8`（原始 `4.8066`）、评分人数 `73154`、用户数 `12000000`、版本 `5.5.1`、更新 `2026-10-04`、发布 `2010-05-25`、大小 `1.64MiB`、分类 `productivity/workflow`、发布者 `Jan Biniok` |
| `bpoadfkcbjbfhfodiogcnhhhpibjhbnh`（沉浸式翻译） | 200 | `chromewebstore.google.com/detail/immersive-translate-ai-we/...` | 888,581 B | 377.8ms | 评分 `4.5`（原始 `4.5444`）、评分人数 `3380`、用户数 `3000000`、版本 `1.36.5`、更新 `2026-12-15`、发布 `2022-11-10`、大小 `16.27MiB`、分类 `productivity/tools`、发布者 `Immersive Translate` |
| `cjpalhdlnbpafiamejdnhcphjbkeiagm`（uBlock Origin） | 200 | `/detail/empty-title/...` | 673,022 B | 203.1ms | 空页面（`title=Chrome Web Store`、`meta robots=noindex`、无 `structured`）；该 ID 当前不返回插件详情，建议后续换有效样本 |

### Run 3 分类页探测

| 分类页 | HTTP | HTML 大小 | 首屏卡片 ID 数 | 样本是否出现 | 样本位置 |
|---|---|---:|---:|---|---|
| `productivity/workflow`（篡改猴分类） | 200 | 984,217 B | 32 | 否（`occurrences=0`） | 未出现 |
| `productivity/tools`（沉浸式翻译分类） | 200 | 940,352 B | 32 | 是（`occurrences=4`） | 第 8 / 32 位 |

## 结论

- **成立（详情页）**：GitHub Actions 海外 Runner 可直接抓取 `chromewebstore.google.com` 详情页（3/3 200、无验证页），页面内联 `ds:0` 含确定性的结构化字段：评分、评分人数、用户数、版本、更新时间、发布时间、大小、语言、分类、发布者，样本实测全部取到。
- **评分 / 更新信息可拿**：评分（原始浮点 + 1 位小数显示）、评分人数、用户数、版本、更新时间戳/ISO 日期、发布时间均可解析；「更新信息」可在此基础上对比旧版本号/更新时间判断是否更新。
- **排名（限制）**：详情页没有排名字段（`rankValue` 命中 0）。分类页可抓，但页面带 `Sort by: Most relevant / Highest rated` 等排序切换，首屏仅 32 条；`samplePosition=8/32` 只是默认「Most relevant」排序下的列表位置，**不是 Chrome Web Store 官方排名**。要拿稳定排名口径，需要另行定义（例如按分类 + 排序参数抓多页、或按用户数/评分本地排名）。
- **未覆盖 / 注意**：uBlock Origin 样本当前为 `noindex` 空详情页，需换有效样本；本探针只做实验，未接入 `web-tool` / `margin-broadcast` 生产链路；批量抓取限速、分页、字段口径定义需另行立项。
