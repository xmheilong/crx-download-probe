# 2026-12-19 CRX 流式下载探针实施记录

## 本地实现

- 新增 `probe_crx_stream.py`：resolve 302 + 流式 GET（64KB 分块、sha256、`Cr24` 魔数、`Content-Length` 完整性、重定向链、TTFB/总耗时/速率），产出 `probe-out/probe-result.json` 与 Markdown 摘要。
- 新增 `test_probe_crx_stream.py`：本地 `ThreadingHTTPServer` 假服务，覆盖正常下载、重定向链、截断检测、HTML 拦截页、HTTP 500、解析失败跳过、CLI 端到端。
- 新增 `.github/workflows/crx-stream-probe.yml`：`workflow_dispatch` 触发，run 本地单测 → 跑探针 → 上传结果 artifact。
- 仓库与推送：GitHub 仓库 `xmheilong/crx-download-probe`（公开）；因本机 `github.com:443` 临时超时，首次提交经 GitHub API 写入并本地对齐 refs（`baaf1ee` seed + `d7422a7` 主提交；`4f71e9d` 树内容与本地提交一致）。

## 本地闸门

```text
$ cd crx-download-probe && python3 -m unittest -v test_probe_crx_stream.py
Ran 13 tests in 2.575s
OK
（退出码 0）
```

## GitHub Actions 实跑

Runner：`ubuntu-26.04` / Python 3.12.16 / westus3；三次 workflow 均成功（每次 job 约 9s）。

### Run 1：默认两样本（`50494132038`）

输入：`prodversion=131.0.0.0`，`maxSeconds=300`，`keepBody=false`，`chrome_ids=dhdgffkkebhmkfjojejmpbldmpobfkfo,elcadehhbookepeigdlebkccehjnfphd`

| chromeId | resolve | download status | bytes | contentLength | Cr24 | complete | totalMs | speed | 结论 |
|---|---|---|---|---|---|---|---|---|---|
| `dhdgffkkebhmkfjojejmpbldmpobfkfo`（篡改猴） | ok（302，66.4ms） | 200 | 1718930 | 1718930 | yes | yes | 61.3 | 26.73MB/s | 成功；sha256 `b5167937817e636adeba462ed9bf9b32ff01c2888f78a9afc6aa4f8e655fe872` |
| `elcadehhbookepeigdlebkccehjnfphd`（原记录 49.58MB） | fail（status=204） | skipped | - | - | - | - | - | - | 未取得 302 Location（status=204） |

### Run 2：大文件样本补测（`50494252087`）

输入：`prodversion=131.0.0.0`，`chrome_ids=bpoadfkcbjbfhfodiogcnhhhpibjhbnh,mdddabjhelpilpnpgondfmehhcplpiin,mbniclmhobmnbdlbpiphghaielnnpgdp,elcadehhbookepeigdlebkccehjnfphd`

| chromeId | resolve | download status | bytes | Cr24 | complete | totalMs | speed | 结论 |
|---|---|---|---|---|---|---|---|---|
| `bpoadfkcbjbfhfodiogcnhhhpibjhbnh` | ok（302） | 200 | 17057097 | yes | yes | 291.4 | 55.83MB/s | 成功（17.06MB） |
| `mdddabjhelpilpnpgondfmehhcplpiin` | ok（302） | 200 | 13591530 | yes | yes | 270.2 | 47.98MB/s | 成功（13.59MB） |
| `mbniclmhobmnbdlbpiphghaielnnpgdp` | ok（302） | 200 | 701950 | yes | yes | 93.1 | 7.19MB/s | 成功（0.70MB） |
| `elcadehhbookepeigdlebkccehjnfphd` | fail（204） | skipped | - | - | - | - | - | 仍为 204 |

### Run 3：原 49.58MB 样本复测（`50494340518`）

输入：`prodversion=140.0.0.0`，`chrome_ids=elcadehhbookepeigdlebkccehjnfphd`

| chromeId | resolve | 结论 |
|---|---|---|
| `elcadehhbookepeigdlebkccehjnfphd` | fail（status=204） | 提高 `prodversion` 后仍为 204，非 131 版本号导致；上游未返回 302 |

## 结论

- **成立**：GitHub Actions Runner（海外托管 runner）可以完成 `chromeId → 302 直链 → 流式 GET 下载 CRX 本体`。4 条可用样本全部 `status=200`、`Content-Type: application/x-chrome-extension`、`Content-Length` 与实际字节数一致、`Cr24` 魔数正确、sha256 可计算；17.06MB 文件耗时 291.4ms（约 55.83MB/s），未见限流或验证页。
- **边界发现**：原记录中的 49.58MB 样本 `elcadehhbookepeigdlebkccehjnfphd` 当前在 `clients2.google.com` 解析返回 HTTP 204（131 / 140 prodversion 均如此），不再返回 302；该 ID 已不可用于流式下载验证，大文件证据改用 17.06MB / 13.59MB 样本。
- **未覆盖**：默认未保留 CRX 本体 artifact（`keep_bodies=false`，写盘路径仅本地单测覆盖）；未做并发/全量规模验证；未接入生产链路。
- 探针结果 JSON 已从两次 artifact 取回本地 `probe-out/`（未入库）；workflow run 页面见 `https://github.com/xmheilong/crx-download-probe/actions/runs/50494132038`、`50494252087`、`50494340518`。
