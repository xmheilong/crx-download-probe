# crx-download-probe（GitHub Actions 探针工程）

## 这是什么

一个与 `web-tool`、`margin-broadcast` 平级的一次性探针工程（不接入生产链路），包含三项海外 GitHub Actions Runner 实验：

**探针 A · CRX 流式下载**（2026-12-19）

1. `chromeId` → `clients2.google.com/service/update2/crx` 的 302 跳转解析，取得最终 CRX 直链；
2. 对最终直链发起真正的流式 GET（逐块读取、边读边算 sha256、可选写盘），拿到字节数、`Cr24` 魔数、耗时与速率。

此前仓库只验证过 Actions Runner 上的「302 直链解析」和「把直链交给网盘离线服务端拉取」，没有验证 Runner 亲自下载 CRX 文件本体；本工程补齐这一实验证据。

**探针 B · Chrome Web Store 详情页**（2026-12-19 新增）

1. 按 `chromeId` 抓取 Chrome Web Store 详情页 HTML（`chromewebstore.google.com/detail/<id>`，失败时回退 `chrome.google.com/webstore/detail/<id>`）；
2. 记录状态、最终 URL、重定向链、耗时、字节数、疑似验证码页，落盘原始 HTML；
3. 解析页面内联 `AF_initDataCallback(ds:0)` 结构化数组（评分原始值、评分人数、用户数、版本、更新时间/发布时间时间戳、大小、语言、分类、发布者），并保留 JSON-LD / meta / 可见文本正则候选与证据片段；
4. 按详情页分类顺带抓取分类页，记录样本 ID 是否出现及出现位置（排名信号初探），同样落盘 HTML。

**探针 C · CRX 通道 Range / 多线程 / 断点续传**（2026-12-21 新增）

1. 对 CRX 最终直链发送 `HEAD` 与多种 `Range` 请求（单字节 / 中段 / 开区间 / 闭区间 / 后缀 / 越界），记录状态码、`Content-Range` 与错误响应体摘要；
2. 4 线程并发显式闭区间分段下载，按序拼接后与单连接 baseline 比对 sha256 / 字节数 / `Cr24`；
3. 读取前缀后主动断连，再用 Range 续传（开区间优先、失败回退闭区间），并用重新解析的直链复测。

## 目录结构

```
crx-download-probe/
├── AGENTS.md                          # 工程级约定
├── README.md                          # 本文件
├── probe_crx_stream.py                # 探针 A：CRX 流式下载（Python 标准库，无第三方依赖）
├── test_probe_crx_stream.py           # 探针 A 本地单测（13 用例）
├── probe_webstore_detail.py           # 探针 B：Chrome Web Store 详情页抓取与候选提取
├── test_probe_webstore_detail.py      # 探针 B 本地单测（24 用例）
├── probe_crx_range.py                 # 探针 C：CRX 通道 Range / 多线程 / 断点续传
├── test_probe_crx_range.py            # 探针 C 本地单测（11 用例）
├── .github/workflows/
│   ├── crx-stream-probe.yml           # 探针 A：GitHub Actions 手触发
│   ├── webstore-detail-probe.yml      # 探针 B：GitHub Actions 手触发
│   └── crx-range-probe.yml            # 探针 C：GitHub Actions 手触发
└── docs/
    ├── plan.md                        # 本工程规划
    └── plans/
        ├── 2026-12-19-crx-stream-probe-{design,impl,todo}.md
        ├── 2026-12-19-webstore-detail-probe-{design,impl,todo}.md
        └── 2026-12-21-crx-range-probe-{design,impl,todo}.md
```

## 输入

**探针 A**（`.github/workflows/crx-stream-probe.yml`）：

- `chrome_ids`：逗号分隔的 Chrome 扩展 ID，默认 `dhdgffkkebhmkfjojejmpbldmpobfkfo`（篡改猴，小文件基线）与 `elcadehhbookepeigdlebkccehjnfphd`（已知最大 49.58MB / 51988398 bytes）。
- `prodversion`：Chrome 版本号，默认 `131.0.0.0`。
- `timeout_sec`：单条下载总耗时上限（秒），默认 `300`。
- `keep_bodies`：是否把 CRX 文件本体一并上传为 artifact，默认 `false`。

**探针 C**（`.github/workflows/crx-range-probe.yml`）：

- `chrome_ids`：逗号分隔的 Chrome 扩展 ID，默认 `dhdgffkkebhmkfjojejmpbldmpobfkfo`（1.72MB）与 `bpoadfkcbjbfhfodiogcnhhhpibjhbnh`（17.06MB）。
- `prodversion`：Chrome 版本号，默认 `131.0.0.0`。
- `threads`：多线程分段数，默认 `4`（脚本上限 16）。
- `resume_at_bytes`：模拟中断的前缀字节数，默认 `262144`。
- `timeout_sec`：单次请求/下载超时（秒），默认 `120`。

**探针 B**（`.github/workflows/webstore-detail-probe.yml`）：

- `chrome_ids`：逗号分隔的 Chrome 扩展 ID，默认 `dhdgffkkebhmkfjojejmpbldmpobfkfo`（篡改猴）、`cjpalhdlnbpafiamejdnhcphjbkeiagm`（uBlock Origin）、`bpoadfkcbjbfhfodiogcnhhhpibjhbnh`。
- `timeout_sec`：单页抓取超时（秒），默认 `30`。
- `keep_pages`：是否把原始详情页 / 分类页 HTML 一并上传为 artifact，默认 `true`。
- `probe_category`：是否按详情页分类抓取分类页并记录样本出现位置（排名信号初探），默认 `true`。

## 产物

**探针 A**：

- `probe-out/probe-result.json`：每次探针的结构化结果（schema 见 `shared/crx-download-probe/data_contract.md`）。
- 若开启 `keep_bodies`：`probe-out/bodies/<chromeId>.crx`。
- Actions 运行时同步写入 `$GITHUB_STEP_SUMMARY` 的 Markdown 摘要表。

**探针 B**：

- `probe-out/webstore-detail-result.json`：每次探针的结构化结果（schema 见 `shared/crx-download-probe/data_contract.md`）。
- 若开启 `keep_pages`：`probe-out/pages/<chromeId>.html` 原始详情页 HTML 与 `probe-out/pages/category-<分类>.html` 分类页 HTML。
- Actions 运行时同步写入 `$GITHUB_STEP_SUMMARY` 的 Markdown 摘要表。

**探针 C**：

- `probe-out/crx-range-result.json`：Range / 多线程 / 断点续传能力与逐样本结果（schema 见 `shared/crx-download-probe/data_contract.md`）。
- Actions 运行时同步写入 `$GITHUB_STEP_SUMMARY` 的 Markdown 摘要表。

## 实测结论（2026-12-19）

**探针 A · CRX 流式下载**：

- Run `50494132038`：篡改猴（1,718,930 bytes）流式下载成功：`61.3ms`、`26.73MB/s`、`Cr24` 正确、字节数一致；原 49.58MB 样本 `elcadehh...` 解析返回 204。
- Run `50494252087`：17.06MB 样本成功（`291.4ms`、`55.83MB/s`）、13.59MB 成功（`270.2ms`、`47.98MB/s`）、0.70MB 成功；`elcadehh...` 仍为 204。
- Run `50494340518`：`elcadehh...` 在 `prodversion=140.0.0.0` 下仍返回 204。
- 结论：GitHub Actions Runner 直接流式下载 CRX 本体成立；详录见 `docs/plans/2026-12-19-crx-stream-probe-impl.md`。

**探针 B · Chrome Web Store 详情页**：

- Run `50498499704`：3/3 详情页 HTTP 200、无验证页；篡改猴与沉浸式翻译从内联 `ds:0` 取到评分、评分人数、用户数、版本、更新时间、发布时间、大小、语言、分类、发布者；uBlock Origin 样本当前为空页面（`noindex`）。
- 详情页没有排名字段；分类页首屏 32 条、默认「Most relevant」排序，沉浸式翻译位于第 8 位，篡改猴未出现在首屏；该位置不是官方排名。
- 结论：Runner 抓取详情页并提取评分/更新信息成立；排名需另定口径；详录见 `docs/plans/2026-12-19-webstore-detail-probe-impl.md`。

**探针 C · CRX 通道 Range / 多线程 / 断点续传**（2026-12-21）：

- Run `50703994176`（2 样本首轮）：小样本（1.72MB）开区间续传 206 成功；17MB 样本闭区间分段 206 且拼接一致，但开区间/后缀/越界返回 500。
- Run `50704203726`（4 样本补测，含开/闭区间对比）：显式闭区间 `bytes=start-end` 4/4 样本 206；4 线程分段 16/16 段 206 且拼接 sha256 与 baseline 一致；4/4 样本前缀断连后闭区间续传 sha256 一致；重复解析直链 URL 不变；开区间 `bytes=N-` 10 次尝试 6 次 500、后缀/越界在大样本 500。
- 结论：**多线程下载与断点续传可行，但必须使用显式闭区间**（`bytes=start-end`），不要依赖开区间、后缀或 416 语义；详录见 `docs/plans/2026-12-21-crx-range-probe-impl.md`。

## 怎么跑

本地逻辑自检（不联网）：

```bash
cd crx-download-probe
python3 -m unittest -v test_probe_crx_stream.py test_probe_webstore_detail.py test_probe_crx_range.py
```

真实网络验证（只在 GitHub Actions Runner 上执行）：

```bash
gh workflow run crx-stream-probe.yml -R xmheilong/crx-download-probe \
  -f chrome_ids="dhdgffkkebhmkfjojejmpbldmpobfkfo,elcadehhbookepeigdlebkccehjnfphd"
gh run watch -R xmheilong/crx-download-probe

gh workflow run webstore-detail-probe.yml -R xmheilong/crx-download-probe \
  -f chrome_ids="dhdgffkkebhmkfjojejmpbldmpobfkfo,cjpalhdlnbpafiamejdnhcphjbkeiagm,bpoadfkcbjbfhfodiogcnhhhpibjhbnh"

gh workflow run crx-range-probe.yml -R xmheilong/crx-download-probe \
  -f chrome_ids="dhdgffkkebhmkfjojejmpbldmpobfkfo,bpoadfkcbjbfhfodiogcnhhhpibjhbnh" \
  -f threads="4" -f resume_at_bytes="262144"
```

下载结果 artifact：

```bash
gh run download -R xmheilong/crx-download-probe -n crx-stream-probe-result -D probe-out
gh run download -R xmheilong/crx-download-probe -n webstore-detail-probe-result -D probe-out
gh run download -R xmheilong/crx-download-probe -n crx-range-probe-result -D probe-out
```

本地直接跑脚本仅用于假服务测试（`--update-url` / `--url-template` 指向本地模拟服务），真实 Google 访问在 Actions 上完成。
