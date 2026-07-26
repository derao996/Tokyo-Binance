# Tokyo Binance

从 `btc_stock_mirror` 项目升级而来的**独立面板项目**，主题为「BTC 形态镜像股票」的纸面交易面板。
核心升级：可接入**真实 53k 全球股票宇宙**（Python 引擎 + MatrixMatcher + WebSocket），并支持**成交明细 / 权益曲线本地落盘可视化**。

---

## 1. 四种数据源（面板内切换）

统一面板 `BTC_Stock_Mirror_Standalone.html` 顶部「数据源」下拉，**四选一**随时切换：

| 模式 | 数据来源 | 是否需要服务器 | 适用场景 |
|------|----------|----------------|----------|
| **合成 36** | 浏览器 JS 引擎 + 内嵌合成 36 只股票 | 否，直接打开 HTML | 离线演示、快速验证 |
| **真实53k采样 36** | 浏览器 JS 引擎 + 内联真实日K 采样 36 只（REAL_STOCK_DB） | 否 | 真实股票形态、无需服务器 |
| **全量53k·桥接** | `real_universe_bridge.py` 加载的**真实 53k 股票宇宙** | 是，需先启动桥接 | 真实宇宙扫描、纸面模拟 |
| **同频1h·westock** | 经 westock-data 生成的 `stock_db_1h.json`（需选文件） | 否（文件） | 同频 1h 镜像匹配回测 |

- **智能默认**：当面板通过 HTTP 托管（即由桥接服务打开 `http://127.0.0.1:8765/`）时，自动连「全量53k·桥接」并主动连接桥接；若以本地 `file://` 打开，则默认「真实53k采样 36」。
- `BTC_Stock_Mirror_RealUniverse.html` 已改为**重定向入口**，自动跳转到上面的统一面板（旧的「双模式」面板已合并进来）。

---

## 2. 快速开始

### 方式 A：本地模式（零配置）
直接用浏览器打开 `BTC_Stock_Mirror_Standalone.html`，在"数据源"下拉选 **合成 36** 或 **真实53k采样 36** 即可。
- 不勾「强制合成行情」：浏览器端抓取 **Binance 公开 BTC 实时行情**（需能访问 `fapi.binance.com`）。
- 勾选「强制合成行情」：走合成 BTC，可完全离线演示。
- 股票宇宙为内嵌合成 36 只，匹配在浏览器 JS 中完成。

### 方式 B：真实宇宙模式（桥接）
1. 启动桥接服务（加载真实股票宇宙 + MatrixMatcher，推送快照）：
   ```bash
   # 在 btc_stock_mirror 工程目录执行（含 real_universe_bridge.py / global_stock_db.py / matrix_matcher.py）
   python real_universe_bridge.py --limit 400 --http-port 8765 --ws-port 8766
   #   --limit 400    抽样加载前 400 只（提速）；--full 加载全部 53k（较慢）
   #   默认缓存目录：C:/Users/diaoli/WorkBuddy/2026-06-28-13-48-25/btc_match_cache
   #   可用环境变量 BTC_MIRROR_CACHE_DIR 覆盖
   ```
2. 打开面板：`http://127.0.0.1:8765/`（桥接内置 HTTP 服务，直接托管升级后的面板）。
3. 面板自动连接 `ws://127.0.0.1:8766`，"数据源"徽标变绿，开始接收真实宇宙快照。

> 桥接服务本身位于原 `btc_stock_mirror` 工程（`D:\Workbuddy\2026-07-24-11-57-15\btc_stock_mirror\`）。
> 本 `btc准备上线` 目录的交付物为**统一面板** `BTC_Stock_Mirror_Standalone.html`（四数据源 + 已成交合约计数 + 权益曲线可视化），并复用桥接服务；`BTC_Stock_Mirror_RealUniverse.html` 仅作重定向入口。

---

## 3. 本地落盘与可视化（成交明细 / 权益曲线）

桥接服务在运行时将纸面交易过程**本地落盘**到 `runtime/` 目录，面板可实时展示并导出：

| 文件 | 内容 |
|------|------|
| `runtime/fills.csv` | 每笔成交明细（开仓时间、方向、相关度、入场/出场、净收益…） |
| `runtime/fills.json` | 同上，JSON 结构 |
| `runtime/equity.csv` | 权益曲线（时间戳 epoch → 累计净收益） |
| `runtime/session.json` | 当前会话状态（配置、运行参数、累计指标） |

面板对应能力：
- **成交明细卡片**：实时列表（WS 模式由桥接推送；本地模式由 JS 引擎生成）。
- **权益曲线卡片**：Chart.js 绘制 `累计净收益` 随时间的曲线，盈亏以红/绿区分（A 股习惯：涨红跌绿）。
- **导出按钮**：成交明细 CSV / JSON、权益曲线 CSV 一键下载。

> 注：本地模式（file://）下的引擎为浏览器内轻量回放，落盘由桥接服务负责；
> 若仅用本地模式，可视化数据来自内存快照，落盘文件需桥接服务产生。

---

## 4. 调参工作（改善纸面负期望）

纸面测试初期观察到期权/镜像策略呈**负期望**。调参方向（与原 `btc_stock_mirror` 工程 `engine.py` 联动）：

| 参数 | BASELINE | TUNED | 作用 |
|------|----------|-------|------|
| `min_corr`（开仓质量门槛） | 0.93 | **0.95** | 提高匹配质量，过滤低相关噪声 |
| `win`（匹配窗口） | 60 | **30** | 缩短窗口，提升形态时效性与匹配灵敏度 |
| `cost_penalty`（成本惩罚） | 0.0 | **1.5** | 对低质量边际交易额外抬高门槛 |

**有效门槛公式**（engine.py 与 tune_backtest.py 对称）：
```
effective_min_corr = min(0.999, min_corr + cost_penalty * fee_rate * COST_K)
# COST_K = 20.0, fee_rate = 0.0004
# TUNED: 0.95 + 1.5 * 0.0004 * 20 = 0.962  → 仅相关度 |corr|>=0.962 才开仓
# BASELINE: 0.93 + 0            = 0.930
```

### 回测验证（`tune_backtest.py`）
方法：在真实宇宙上沿 BTC 历史滚动，用 `BTC[t-win:t]` 形态匹配股票库，取被匹配股票后续窗口方向作投影，
以 `BTC[t:t+horizon]` 真实收益结算（固定 horizon 保证两配置可比），手续费 = 名义×杠杆×费率×2。
完整诚实披露见脚本顶部注释（含日线/小时轴不一致、固定持仓简化等局限）。

**规模确认结果（--limit 20000 --btc-bars 1000 --horizon 24 --win-step 3，见 `tune_backtest_result_l20k.json`）：**

| 配置 | 开仓笔数 | 成交率 | 胜率 | 方向准确 | 累计净 | 单笔均净 |
|------|----------|--------|------|----------|--------|----------|
| BASELINE (0.93/60/0.0) | 446 | 48.69% | 47.1% | 48.7% | -104.99u | **-0.2354u** |
| TUNED (0.95/30/1.5) | 224 | 23.68% | **54.5%** | **55.4%** | **+17.47u** | **+0.0780u** |

→ **Δ 单笔均净 +0.3134u：负期望被逆转转正**（每笔由亏 0.24u 转为盈 0.078u）；
成交率从 48.7% 降至 23.7%（过滤低质量边际交易），胜率 +7.4pt、方向准确率 +6.7pt，累计净由 −105u 转为 +17u。

> 早期冒烟（--limit 800）方向一致（BASELINE 均净 -0.3802u → TUNED -0.0877u，Δ +0.2925u）；
> 20k 规模进一步确认调参方向稳健，且在更大样本下期望由负转正。
> 注：回测为固定 horizon 简化，绝对数值与实时 PAPER 引擎（含 SBD/跟踪止盈/动态止损）不同，仅作相对对比。

---

## 5. 诚实局限（必读）
- **形态镜像范式本身**即把"股票历史归一化形状"映射到"BTC 未来"，股票库为日线、BTC 为小时线，非同一时间轴——这是设计设定，非数据穿越。
- 回测采用**固定 horizon 一周期持仓**，简化了实盘的 SBD 共识、跟踪止盈、动态跟涨止损等路径依赖规则，故**绝对数值与面板/实盘不同**；本回测仅做 BASELINE↔TUNED 的**相对期望对比**。
- 桥接与回测均使用 Binance 公开 `data-api`（无需 Key）。

---

## 6. 项目文件
- `BTC_Stock_Mirror_Standalone.html` — **统一交付面板**（四数据源 + 已成交合约计数 + 权益曲线可视化），由独立版与 RealUniverse 版合并而来
- `BTC_Stock_Mirror_RealUniverse.html` — 重定向入口，自动跳转到上面的统一面板
- `make_real_stock_db.py` — 从 `btc_match_cache` 真实 npz 采样生成 `stock_db.json`（约 36 只，9–10 市场）
- `bake_panel_real.py` — 幂等脚本：把 `stock_db.json` 烘焙进 `BTC_Stock_Mirror_Standalone.html`（REAL_STOCK_DB + loadStockDB 真实优先/合成回退 + 数据源徽标）
- `make_real_stock_db.py` — 从 `btc_match_cache` 真实 npz 采样生成 `stock_db.json`（约 36 只，9–10 市场）
- `bake_panel_real.py` — 幂等脚本：把 `stock_db.json` 烘焙进 `BTC_Stock_Mirror_Standalone.html`（REAL_STOCK_DB + loadStockDB 真实优先/合成回退 + 数据源徽标）
- `real_universe_bridge.py`、`global_stock_db.py`、`matrix_matcher.py`、`engine.py`、`tune_backtest.py` — 桥接 / 真实宇宙 / 引擎 / 调参回测（位于原 `btc_stock_mirror` 工程）
- `runtime/` — 桥接运行时落盘（fills / equity / session）
- `tune_backtest_result.json`、`tune_backtest_result_l20k.json` — 调参对比结果

---

## 7. 独立面板「合成 36」→ 真实数据升级

独立面板原本内置 `buildStockDB()` 用固定种子造 36 只**合成随机游走**股票（HK/US/JP/UK/SG/DE/FR/BR/CN/TW 标签，但价格纯属伪造）。
现已升级为**真实股票采样**，数据来自本地真实 53k 宇宙（`btc_match_cache` 的日 K 线 npz，即生产桥接同一份真实库）：

1. `python make_real_stock_db.py`
   从真实 npz 按上述 10 个市场各采样数只，取**最近 520 个日收盘价**，生成 `stock_db.json`
   （schema 与 `stock_db.StockDB.load_json` 兼容：`{"stocks":[{"code","name","market","closes"}]}`）。
2. `python bake_panel_real.py`
   幂等注入：定义 `REAL_STOCK_DB` 常量 + `loadStockDB()`（**真实优先**，缺失/失败时回退 `buildStockDB()` 合成库），
   引擎初始化改为 `this.db=loadStockDB()`，头部新增「数据」徽标实时显示 `真实53k采样 / 合成36`。

效果：面板打开即加载真实股票形态（如 `HK_00001`、`US_105_AACBU`、`CN_000001` 等真实代码，非 `HK_1037` 类伪造标签），
仍可 `file://` 直接打开（数据已内联），无需联网。重采样只需重跑两步脚本即可。

> 注：36 只真实股票的「最佳相关系数」仍受限于小样本 + 日线↔小时 BTC 时间尺度错配（约 0.90 上限），
> 故该面板 `min_corr` 默认仍 0.93（0.95 会近乎 0 成交）。若要更高成交频率，应改用 §1–§3 的**全量 53k 真实宇宙桥接**路径。

---

## 8. 独立面板多数据源切换（做成可选内容）

`BTC_Stock_Mirror_Standalone.html` 顶部新增「**数据源**」下拉，四选一，互不影响、随时切换：

| 选项 | 数据来源 | 运行方式 | 说明 |
|------|----------|----------|------|
| **合成 36** | `buildStockDB()` 固定种子随机游走 | 浏览器本地引擎 | 离线、确定性、纯演示（无真实形态） |
| **真实53k采样 36** | 内联 `REAL_STOCK_DB`（真实日 K 采样） | 浏览器本地引擎 | 默认项；真实代码，小样本 |
| **全量53k·桥接** | `real_universe_bridge.py`（MatrixMatcher 全宇宙） | **WebSocket 连 Python 引擎** | 切换后暂停本地引擎，面板成为桥接的实时查看器 |
| **同频1h·westock** | 经 `westock-data` 拉各市场 1h 分时生成的 `stock_db_1h.json` | 浏览器本地引擎（文件加载） | 真正同频匹配；需先生成 JSON 再「选择文件」 |

### 8.1 全量53k·桥接（WebSocket）
- 独立面板在「全量53k·桥接」模式下 `engine.pause()`，并通过 `ws://<host>:<port>` 连接桥接服务
  （默认 `127.0.0.1:8766`，可在面板内改 host/port 点「连接」）。
- 桥接端 `hello` 消息带 `db_size`、之后持续推 `tick` 快照；面板 `update()` 直接复用桥接快照
  （`position` / `match.to_dict()` / `config` / `trades` / `btc_hist` 字段完全对齐，无需额外转换）。
- 启动桥接（**全量 53k** 即不加 `--limit`；演示可 `--limit 20000`）：
  ```bash
  cd btc准备上线
  python real_universe_bridge.py            # 默认加载全部 53,507 只 + 8765 HTTP + 8766 WS
  # 或：python real_universe_bridge.py --limit 20000 --http-port 8765 --ws-port 8766
  ```
- 验证：桥接冒烟 `python ../2026-07-24-11-57-15/btc_stock_mirror/smoke_test_bridge.py` 已 PASS（WS hello+tick / HTTP 面板 / /api/state / /api/equity）。

### 8.2 同频1h·westock（文件加载）
- 浏览器端 `<input type=file>` 读取 `stock_db_1h.json`（与 `stock_db.json` 同 schema：`{"meta":{...},"stocks":[{code,name,market,closes}]}`）。
- 生成脚本 `fetch_westock_1h.py`：
  - **真实 1h（需 westock-data MCP 已连接）**：经 MCP 拉各市场 1h 分时 → 准备好中间 JSON →
    `python fetch_westock_1h.py --from-records records_1h.json --out stock_db_1h.json`（meta.frequency=`1h`）。
  - **离线占位 Demo（当前 westock 未连通时的可测路径）**：从真实 npz 日 K 抽 N 只，标 `1d-placeholder`：
    `python fetch_westock_1h.py --from-cache --out stock_db_1h.json --per-market 4`（已生成 `stock_db_1h.json`，40 只，**日线冒充、仅验证管线**）。
- **诚实说明**：同频是核心——股票序列必须与 BTC 同频（都 1h）。日线冒充 1h 仅验证加载器/匹配管线，
  不代表真实同频优势；真实优势需 westock 接通后用真实 1h 分时重建并覆盖同名文件。

> 切换不丢历史成交：`setDataSource()` 仅清空匹配缓存（`match/last_code`），本地 `trades` 保留。
> 桥接模式与本地模式共享同一套 `update()` 渲染，故权益/成交表/形态镜像图在四种源下一致。

---

## 9. 全量 53k 宇宙：查找速度基准与部署结论

### 9.1 基准方法
`benchmark_full_match.py`：以桥接默认参数（win=30, win_step=3, float32, TUNED 配置）加载**完整宇宙**并构建 MatrixMatcher，
计时一次 `mm.match()` —— 即一个「全库扫描查找」的真实延迟（含 DTW topk 精排）。

### 9.2 实测结果（当前硬件：总内存 33.9 GB / 可用 17.2 GB）
- 完整宇宙实际可加载 **48,576 只**（npz 缓存中符合 `*__*.npz` 命名的总量；53,507 是含非标准命名的全部 npz）。
- 预计算：8.1s（含 P0 微调后），共 **25,136,211** 个滑动窗口，Z 矩阵 **3,016 MB**（float32）。
- 单次匹配（查找）延迟：**均值 205.5 ms**（p50 203.4 / p95 228.3 / p99 254.3）。
  - 成本拆解：Z@bz 矩阵乘 **131.83 ms** · 向量化 argmax **9.52 ms** · dtw_np 精排 **3.52 ms**。
  - **相比 P0 优化前 411.5ms（详见 §10）：整体 2.0×；其中向量化 argmax 118→9.52ms（12.3×）、dtw_np 160→3.52ms（45×）。**
- 常驻内存（库收盘价 + Z）约 **3.6 GB**。

### 9.3 交易支撑性判定
- 策略在每根 BTC 1h K 线收盘时匹配一次（实盘约 3600s/次），sim 每 ~75s 周期一次。
- 单次查找 205.5ms ≪ 一根 K 线周期 → **头程比 17521×（实盘）/ 365×（sim）**。
- **结论：当前硬件足以支撑全量 53k 交易；查找速度不是瓶颈，无需等硬件升级。**
  （若日后追求秒级高频重匹配，可增大 `win_step` 降窗口密度，或上 GPU/多进程分片。）

### 9.4 部署状态
- 桥接代码**默认即完整宇宙**：`--limit` 默认 `None`（全量），新增 `--full` 显式等价；启动日志打印宇宙规模。
- 已起**全量宇宙 live 实例**验证：
  - 端口 **8775 HTTP / 8776 WS**（pid 14484），`/api/state` 返回 `db_size=48576`，冒烟 PASS。
  - 配置 TUNED（min_corr 0.95 / win 30 / cost_penalty 1.5，有效门槛 0.962），paper/sim 运行中。
- 为不破坏「这版」：原**限量实例**（limit 20000，8765/8766，pid 19856）仍保留运行，作对照/备份。
- 独立面板「全量53k·桥接」模式把 WS 端口改为 8776 即可看全量实时匹配；
  若要切换为主，停掉 8765/8766 实例、改连 8776（或重启主桥接**不加 `--limit`**）即可。

### 9.5 westock 真实 1h 重建（「二选一」任务的另一半）
- 当前 `westock-data` MCP **未连接**，无法拉真实 1h；`fetch_westock_1h.py` 已就绪（`--from-records` 路径），
  MCP 接通后一条命令即可重建 `stock_db_1h.json`（meta.frequency=`1h`），独立面板选「同频1h·westock」加载。
- 因桥接全量路径已满足「二选一」，westock 1h 作为**同频增强项**保留，待 MCP 可用时再补真实数据。

> 复现基准：`python benchmark_full_match.py`（输出见 `benchmark_full.log`）。

---

## 10. P0 零依赖快速赢（查找提速落地）

目标：在不引入任何新依赖（纯 numpy 改动、风险极低）的前提下，把单次全库匹配 411.5ms 压到 ~165ms。
实际落地 **411.5ms → 205.5ms（2.0×）**，两个 P0 改动均已合入 `engine_core/matrix_matcher.py` 与 `engine_core/matcher.py`：

### 10.1 P0 #1 — 向量化 argmax（替代逐股 Python 循环）
- 原：第4步对 48,576 只逐股 `np.argmax` 的 Python 循环，~118ms。
- 新：预计算「按股票分块」结构（`_build_blocks()`），`match()` 第4步改为
  `np.maximum.reduceat(abs_c, self.block_lo)` 一次 C 级归约求每只股票最佳 |corr|，
  仅对 |corr| 最高的 topk 只股票做精确 `np.argmax`（每块仅 ~百窗口）→ **9.52ms（12.3×）**。
- 关键取舍：初版尝试「把 25M 窗口散写到 padded 矩阵再 `argmax(axis=1)`」是**负优化**（298ms），
  本版用 `reduceat` + topk 精确 argmax 才真正提速，已用候选集合一致性验证。

### 10.2 P0 #2 — numpy 向量化 band-limited DTW（替代纯 Python dtw）
- 原：纯 Python 双重循环 `dtw()`，~160ms。
- 新：`dtw_np(a, b, band)`（matcher.py）—— 标准递推 `D[i,j]=c+min(D[i-1,j], D[i,j-1], D[i-1,j-1])`，
  行内左依赖用 min-plus 前缀累积 `np.minimum.accumulate` 向量化，仅在 band 窗口 `[lo,hi]` 内计算
  （避免带外 inf 列污染前缀和致 nan）。**数值与 `dtw()` 完全一致**（验证 0.410285），→ **3.52ms（45×）**。
- 注意点：初版「读上一行」向量化会丢失行内左依赖（得 0.41 vs 0.71）；本版 min-plus 写法才正确。

### 10.3 为何未达 ~165ms 目标
- 降幅 205.5ms 中，**Z@bz 矩阵乘固定 131.83ms 按用户要求保留未动**（BLAS 路径、零风险，且非瓶颈）。
- 若日后要再砍：增大 `win_step`（降窗口密度）、或上 GPU/多进程分片可压缩这 132ms。
- 当前 205.5ms 仍有 **17521× 实盘头程比**，远超交易所需，零依赖目标已达成。

---

## 11. 同频 1h 回测（westock 路径）

`backtest_1h.py`：复用 `engine_core`，把日线回测（§4）升级为**同频 1h** 回测——
BTC 1h 拉 Binance data-api，股票宇宙走 `stock_db_1h.json`，walk-forward 投影、固定 horizon 结算，对比 BASELINE(win60) vs TUNED(win30)。

### 11.1 当前结果（占位数据，仅验证管线）
- 当前 `stock_db_1h.json` 为 **`1d-placeholder`**（westock-data MCP 未连通，从 npz 日 K 抽 40 只冒充 1h）。
- 结果（见 `backtest_1h_result.json`，horizon=12）：TUNED 相对 BASELINE
  **单笔均净 +0.0569u、累计净 +24.13u（expectation_improved=true）**，方向改善。
- ⚠️ **绝对数值因占位不可信**，仅证明「同频 1h 回测管线」端到端跑通、且 TUNED 调参方向在同频架构下仍改善。

### 11.2 待办：真实 westock 1h 重建
- MCP 接通后：`python fetch_westock_1h.py --from-records records_1h.json --out stock_db_1h.json`
  （meta.frequency=`1h`）→ 覆盖同名文件 → 重跑 `python backtest_1h.py` 即得真实同频结论。
- 面板侧：独立面板选「同频1h·westock」加载该 JSON，即真正同频匹配（§8.2）。

