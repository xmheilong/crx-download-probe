# 2026-12-21 CRX 通道 Range / 多线程 / 断点续传探针实施记录

## 本地实现

- 新增 `probe_crx_range.py`：HEAD + 6 种 Range 探测（单字节 / 中段 / 开区间 `bytes=K-` / 闭区间 `bytes=K-(total-1)` / 后缀 / 越界）；4 线程闭区间分段并发拼接校验；断点续传双策略（开区间优先、失败回退闭区间）与重新解析直链复测；失败响应体摘要（前 256 字节）；产出 `probe-out/crx-range-result.json` 与 Markdown 摘要。
- 新增 `test_probe_crx_range.py`：本地 `ThreadingHTTPServer` 假服务 11 用例（能力探测、忽略 Range、多线程拼接、Range 不支持失败、续传同直链/新直链、开区间 500 回退闭区间、probe 汇总、解析失败记录、CLI 端到端）。
- 新增 `.github/workflows/crx-range-probe.yml`：`workflow_dispatch` 触发，先跑本地单测，再跑探针并上传 `crx-range-probe-result`。
- 仓库推送：因本机 `github.com:443` 间歇不可达，两轮提交均经 GitHub REST API（blob → tree → commit → 更新 `refs/heads/main`）写入 `xmheilong/crx-download-probe`：`9fc87cf`（首版脚本/workflow）→ `b01e10f`（补充开区间/闭区间对比与续传回退）。

## 本地闸门

```text
$ cd crx-download-probe && python3 -m unittest test_probe_crx_stream.py test_probe_webstore_detail.py test_probe_crx_range.py
Ran 48 tests in 6.493s
OK
（退出码 0；其中 test_probe_crx_range.py 11 用例）
```

## GitHub Actions 实跑

Runner：`ubuntu-latest` / Python 3.12；输入均为 `prodversion=131.0.0.0`、`threads=4`、`resume_at_bytes=262144`、`timeout_sec=120`。

### Run 1（`50703994176`）：2 样本首轮探测

`https://github.com/xmheilong/crx-download-probe/actions/runs/50703994176`（首版脚本，只探测开区间续传，无闭区间回退）

| chromeId | 大小 | baseline | single/mid | 后缀 | 越界 | 4 线程 | 开区间续传 | 新直链续传（同 URL） | 结论 |
|---|---|---|---|---|---|---|---|---|---|
| `dhdgffkkebhmkfjojejmpbldmpobfkfo` | 1,718,930 | 200，sha `b5167937…fe872` | 206/206 | 206 | 416 | ok，16.64MB/s，sha 一致 | 206，sha 一致 | 206，sha 一致 | 全通过 |
| `bpoadfkcbjbfhfodiogcnhhhpibjhbnh` | 17,057,097 | 200，sha `a0dae9d0…1d559` | 206/206 | **500** | **500** | ok，58.42MB/s，sha 一致 | **500** | **500** | 开区间/后缀/越界异常 |

首轮发现：17MB 样本闭区间分段全部 206 且拼接正确，但开区间 `bytes=262144-`、后缀 `bytes=-64`、越界请求均 HTTP 500；小样本正常。因此补测开区间/闭区间对比与续传回退。

### Run 2（`50704203726`）：4 样本补测（含开/闭区间对比）

`https://github.com/xmheilong/crx-download-probe/actions/runs/50704203726`

| chromeId | 大小 | baseline sha256（完整） | single/mid | 开区间 | 闭区间→末尾 | 后缀 | 越界 | 4 线程（sha 一致） | 续传成功策略 | 新直链续传 |
|---|---|---|---|---|---|---|---|---|---|---|
| `dhdgffkkebhmkfjojejmpbldmpobfkfo` | 1,718,930 | `b5167937…fe872` | 206/206 | 206 | 206 | 206 | 416 | ok，45.2ms（38.01MB/s） | openEnded（206） | 206（openEnded） |
| `mbniclmhobmnbdlbpiphghaielnnpgdp` | 701,950 | `4b6df74a…ca09f` | 206/206 | **500** | 206 | 206 | 416 | ok，24.6ms（28.56MB/s） | openEnded（同直链 206） | **500**（openEnded，偶发） |
| `mdddabjhelpilpnpgondfmehhcplpiin` | 13,591,530 | `50f8a4ed…67c3b` | 206/206 | **500** | 206 | **500** | **500** | ok，169.5ms（80.18MB/s） | closedRange（206） | 206（closedRange） |
| `bpoadfkcbjbfhfodiogcnhhhpibjhbnh` | 17,057,097 | `a0dae9d0…1d559` | 206/206 | **500** | 206 | **500** | **500** | ok，492.7ms（34.62MB/s） | closedRange（206） | 206（closedRange） |

Run 2 summary：`attempted=4 resolved=4 baselineOk=4 rangeSupported=4 multiThreadOk=4 resumeOk=4 freshUrlResumeOk=3`（`freshUrlResumeOk` 唯一失败项是 0.7MB 样本新直链开区间偶发 500；该样本同直链开区间续传成功）。

各样本响应头（两轮一致）：`HEAD` 200，`Accept-Ranges: bytes`，`Content-Type: application/x-chrome-extension`，`Content-Length` 与文件大小一致，带 `ETag` 与 `Last-Modified`；4 个样本重复解析得到的直链 URL 完全相同（`freshUrlSame=true`）。

## 结论

- **Range 能力成立，但必须用显式闭区间**：
  - `HEAD` 返回 `Accept-Ranges: bytes`、`Content-Length`、`ETag`、`Last-Modified`；显式闭区间 `bytes=start-end`（含 `bytes=0-0` 与 `bytes=K-(total-1)`）4/4 样本返回 206 且 `Content-Range` 正确。
  - 开区间 `bytes=N-` **不可靠**：10 次尝试中 6 次 HTTP 500（1.72MB 样本 3/3 成功；0.7MB 样本 1/3 成功；13.6MB 与 17MB 样本 0/2 成功）；同一 URL 同一区间也会时好时坏（0.7MB 样本同直链续传 206、新直链复测 500）。
  - 后缀区间 `bytes=-N` 与越界区间行为也不可靠：小样本后缀 206、越界 416；13.6MB / 17MB 样本两者均 500（且 500 响应可能带非标准 `Content-Range`）。500 响应体为 `Internal Server Error`。
  - 结论：客户端若要 Range/续传，只能发显式闭区间 `bytes=start-end`，不要依赖开区间、后缀或 416 语义。
- **多线程分段下载成立**：4 线程并发显式闭区间 Range（每样本 4 段，共 16 段）全部 206、每段字节数与 `Content-Range` 匹配；按序拼接后 sha256、字节数、`Cr24` 魔数与单连接 baseline 完全一致（4/4 样本）。
  - 速度观察：Runner 单连接本身已达 16~139MB/s，样本仅 0.7~17MB；4 线程没有稳定加速（Run 2 中 13.6MB / 17MB 样本 4 线程记录 80.18 / 34.62MB/s，低于同轮 baseline 的 113.61 / 138.87MB/s，耗时 169.5 / 492.7ms）。本探针只验证正确性与可行性，不是吞吐基准，也未做并发压测。
- **断点续传成立**：先读取前 262,144 字节后强制断开连接，再用显式闭区间 `bytes=262144-(total-1)` 续传剩余字节，4/4 样本 206 且拼接后 sha256 == baseline；重新解析直链后 URL 完全一致（4/4），用新直链闭区间续传也成功（13.6MB / 17MB 样本 2/2；小样本走开区间 1/1 成功、0.7MB 新直链开区间失败但同直链开区间成功——再次说明闭区间才是可靠写法）。
- **边界**：artifact 取回本地仍是单文件 zip 下载（不走 Range）；本工程不接入生产队列/分发/定时调度；未做全量、更多线程或更长中断时间的验证。

## 证据位置

- 结果 JSON 已从 artifact 取回本地（`probe-out/` 已 gitignore，不入库）：`probe-out/range-run1/crx-range-result.json`、`probe-out/range-run2/crx-range-result.json`。
- Workflow 页面：`https://github.com/xmheilong/crx-download-probe/actions/runs/50703994176`、`https://github.com/xmheilong/crx-download-probe/actions/runs/50704203726`。
