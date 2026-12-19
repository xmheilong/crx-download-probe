# crx-download-probe（GitHub Actions CRX 流式下载探针）

## 这是什么

一个与 `web-tool`、`margin-broadcast` 平级的一次性探针工程。用于实测海外 GitHub Actions Runner 能否完成：

1. `chromeId` → `clients2.google.com/service/update2/crx` 的 302 跳转解析，取得最终 CRX 直链；
2. 对最终直链发起真正的流式 GET（逐块读取、边读边算 sha256、可选写盘），拿到字节数、`Cr24` 魔数、耗时与速率。

此前仓库只验证过 Actions Runner 上的「302 直链解析」和「把直链交给网盘离线服务端拉取」，没有验证 Runner 亲自下载 CRX 文件本体；本工程补齐这一实验证据。

## 目录结构

```
crx-download-probe/
├── AGENTS.md                          # 工程级约定
├── README.md                          # 本文件
├── probe_crx_stream.py                # 探针脚本（Python 标准库，无第三方依赖）
├── test_probe_crx_stream.py           # 本地单测（本地 HTTP 假服务，不联网）
├── .github/workflows/crx-stream-probe.yml  # GitHub Actions 手触发探针
└── docs/
    ├── plan.md                        # 本工程规划
    └── plans/
        ├── 2026-12-19-crx-stream-probe-design.md
        ├── 2026-12-19-crx-stream-probe-impl.md
        └── 2026-12-19-crx-stream-probe-todo.md
```

## 输入

- `.github/workflows/crx-stream-probe.yml` 的 `workflow_dispatch` 输入：
  - `chrome_ids`：逗号分隔的 Chrome 扩展 ID，默认 `dhdgffkkebhmkfjojejmpbldmpobfkfo`（篡改猴，小文件基线）与 `elcadehhbookepeigdlebkccehjnfphd`（已知最大 49.58MB / 51988398 bytes）。
  - `prodversion`：Chrome 版本号，默认 `131.0.0.0`。
  - `timeout_sec`：单条下载总耗时上限（秒），默认 `300`。
  - `keep_bodies`：是否把 CRX 文件本体一并上传为 artifact，默认 `false`。
- 本地脚本 `probe_crx_stream.py` 通过 `--chrome-id`（可重复）接收同样的 chromeId；为空时使用内置两个样本。

## 产物

- `probe-out/probe-result.json`：每次探针的结构化结果（schema 见 `shared/crx-download-probe/data_contract.md`）。
- 若开启 `keep_bodies`：`probe-out/bodies/<chromeId>.crx`，一并上传 artifact。
- Actions 运行时同步写入 `$GITHUB_STEP_SUMMARY` 的 Markdown 摘要表。

## 实测结论（2026-12-19）

- Run `50494132038`：篡改猴（1,718,930 bytes）流式下载成功：`61.3ms`、`26.73MB/s`、`Cr24` 正确、字节数一致；原 49.58MB 样本 `elcadehh...` 解析返回 204。
- Run `50494252087`：17.06MB 样本成功（`291.4ms`、`55.83MB/s`）、13.59MB 成功（`270.2ms`、`47.98MB/s`）、0.70MB 成功；`elcadehh...` 仍为 204。
- Run `50494340518`：`elcadehh...` 在 `prodversion=140.0.0.0` 下仍返回 204。
- 结论：GitHub Actions Runner 直接流式下载 CRX 本体成立；详录见 `docs/plans/2026-12-19-crx-stream-probe-impl.md`。

## 怎么跑

本地逻辑自检（不联网）：

```bash
cd crx-download-probe
python3 -m unittest -v test_probe_crx_stream.py
```

真实网络验证（只在 GitHub Actions Runner 上执行）：

```bash
gh workflow run crx-stream-probe.yml -R xmheilong/crx-download-probe \
  -f chrome_ids="dhdgffkkebhmkfjojejmpbldmpobfkfo,elcadehhbookepeigdlebkccehjnfphd"
gh run watch -R xmheilong/crx-download-probe
```

下载结果 artifact：

```bash
gh run download -R xmheilong/crx-download-probe -n crx-stream-probe-result -D probe-out
```

本地直接跑脚本仅用于假服务测试（`--update-url` 指向本地模拟服务），真实 Google 解析与下载在 Actions 上完成。
