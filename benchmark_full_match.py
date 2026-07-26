# -*- coding: utf-8 -*-
"""
全量 53,507 宇宙 查找速度基准
================================
目标：验证「桥接默认加载完整 53,507 只全量宇宙」在当前硬件上
1) 能否成功加载（不 OOM）
2) 单次匹配（查找）延迟多少 —— 决定能否支撑交易

结论口径：
- 策略在每根 BTC 1h K 线收盘时匹配一次（实盘约每 3600s 一次），
  sim 模式每 ~75s 一个周期匹配一次。故「查找速度」指单次 mm.match() 延迟。
- 若单次匹配 << 一根 K 线周期（3600s / 75s），即认为可支撑交易。
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "engine_core"))

from global_stock_db import GlobalStockDB
from matrix_matcher import MatrixMatcher
from matcher import zscore
import numpy as np

WIN = 30          # TUNED 默认窗口
STEP = 3          # 桥接默认 win_step
DTYPE = np.float32

print("=" * 64)
print("阶段1: 加载完整宇宙 limit=None (min_points=121)")
print("=" * 64)
t0 = time.time()
db = GlobalStockDB(limit=None, min_points=121)
load_t = time.time() - t0
print("  加载 %d 只, 耗时 %.1fs" % (db.size, load_t))

mem_closes_mb = sum(len(s.get("closes", [])) for s in db.stocks) * 8 / 1e6
print("  收盘价原始内存(估, float64): %.0f MB" % mem_closes_mb)

print()
print("=" * 64)
print("阶段2: 预计算 MatrixMatcher (win=%d, win_step=%d, float32)" % (WIN, STEP))
print("=" * 64)
t0 = time.time()
mm = MatrixMatcher(db, win=WIN, win_step=STEP, dtype=DTYPE, verbose=True)
build_t = time.time() - t0
z_mb = mm.Z.nbytes / 1e6
print("  预计算耗时 %.1fs" % build_t)
print("  窗口总数 n_windows = %d" % mm.n_windows)
print("  有效股票 n_stocks  = %d" % mm.n_stocks_used)
print("  Z 矩阵内存         = %.0f MB (float32)" % z_mb)
print("  估算常驻内存(库+Z) = %.0f MB" % (mem_closes_mb + z_mb))

print()
print("=" * 64)
print("阶段3: 单次匹配(查找)延迟 —— 全量 53,507 扫描")
print("=" * 64)
# 预热
q0 = list(db.stocks[0]["closes"][100:100 + WIN])
_ = mm.match(q0)
print("  预热 OK, 样例匹配=%s corr=%.3f" % (_.stock["code"], _.corr_r))

K = 30
ts = []
for i in range(K):
    q = list(db.stocks[i % db.size]["closes"][50:50 + WIN])
    t1 = time.time()
    r = mm.match(q)
    ts.append(time.time() - t1)
ts = np.array(ts) * 1000.0
print("  %d 次匹配: mean=%.1fms  p50=%.1fms  p95=%.1fms  p99=%.1fms  max=%.1fms"
      % (K, ts.mean(), np.percentile(ts, 50), np.percentile(ts, 95),
         np.percentile(ts, 99), ts.max()))

print()
print("=" * 64)
print("阶段4: 成本拆解 (矩阵乘 / 向量化 argmax / dtw_np 精排)")
print("=" * 64)
bz = np.asarray(zscore(list(db.stocks[0]["closes"][:WIN])), dtype=DTYPE)
# 矩阵乘
tm = []
for _ in range(30):
    t1 = time.time()
    c = mm.Z @ bz
    tm.append(time.time() - t1)
tm = np.array(tm) * 1000
print("  Z@bz 矩阵乘: mean=%.2fms" % tm.mean())

# 向量化 argmax（复刻 match 内部第4步，P0 提速 #1：reduceat 求每块最大 + topk 块精确 argmax）
abs_c = np.abs(c) / WIN
ta = []
for _ in range(30):
    t1 = time.time()
    bm = np.maximum.reduceat(abs_c, mm.block_lo)
    tb = np.argsort(-bm)[:15]
    for b in tb:
        lo = int(mm.block_lo[b])
        hi = int(mm.block_hi[b])
        int(np.argmax(abs_c[lo:hi]))
    ta.append(time.time() - t1)
ta = np.array(ta) * 1000
print("  向量化 argmax (%d 股): mean=%.2fms" % (mm.n_blocks, ta.mean()))

# dtw_np 精排（取一次真实 match 的 topk 候选计时，P0 提速 #2）
from matcher import dtw_np, zscore_np
stocks = db.stocks
corrs_s = (mm.Z @ bz) / WIN
abs_s = np.abs(corrs_s)
# 用与 match 一致的向量化 argmax（reduceat + topk 块精确 argmax）取候选
block_max = np.maximum.reduceat(abs_s, mm.block_lo)
top_blocks = np.argsort(-block_max)[:15]
cand = []
for b in top_blocks:
    lo = int(mm.block_lo[b]); hi = int(mm.block_hi[b])
    seg = abs_s[lo:hi]
    j = int(np.argmax(seg))
    if float(seg[j]) < 0:
        continue
    cand.append((lo + j, int(mm.block_si[b])))
bz_f = bz.astype(np.float64)
td = []
for _ in range(50):
    t1 = time.time()
    for gr, si in cand:
        st = int(mm.start[gr])
        w = np.asarray(stocks[si]["closes"][st:st + WIN], dtype=np.float64)
        dtw_np(bz_f, zscore_np(w), band=18)
    td.append(time.time() - t1)
td = np.array(td) * 1000
print("  dtw_np 精排 (topk=15): mean=%.2fms (单次 %.3fms)" % (td.mean(), td.mean() / 15))

print()
print("=" * 64)
print("阶段5: 交易支撑性结论")
print("=" * 64)
matches_per_sec = 1000.0 / ts.mean()
print("  单次匹配 %.1fms → 约 %.0f 次/秒" % (ts.mean(), matches_per_sec))
print("  实盘每根 1h K 线(3600s)匹配一次 → 单根 K 线内可完成 %.0f 次匹配 (头程比 %.0fx)"
      % (3600 * 1000 / ts.mean(), 3600 * 1000 / ts.mean()))
print("  sim 每 ~75s 周期匹配一次    → 周期内可完成 %.0f 次匹配"
      % (75 * 1000 / ts.mean()))

# 判定
if ts.mean() < 1000:
    verdict = "可支撑交易（单次查找远小于一根 K 线周期，头程比 >1000x）"
elif ts.mean() < 10000:
    verdict = "可支撑低频交易（如 1h 级别；不适合秒级高频）"
else:
    verdict = "无法支撑交易（单次查找过长，须降采样/硬件升级）"
print("  判定:", verdict)

print()
print("BUILD_SEC=%.1f  MATCH_MS=%.1f  Z_MB=%.0f  N_WIN=%d  N_STOCK=%d"
      % (build_t, ts.mean(), z_mb, mm.n_windows, mm.n_stocks_used))
