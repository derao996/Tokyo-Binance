# -*- coding: utf-8 -*-
"""
MatrixMatcher: numpy 矩阵化全库全量扫描匹配引擎
=================================================
针对 Phase 1「numpy 矩阵化实现全库 33,640 只全量扫描」目标。

背景与瓶颈
----------
原 matcher.match_np() 虽对单只股票做了 numpy 向量化，但仍是「逐股票 Python 循环」，
且在回测中同一个 db 会被匹配数百次（每根 BTC K 线一次），每次都对全库重新
  sliding_window_view + 逐窗口 z-score + matmul，
造成海量重复计算。全库 78M 个窗口若 step=1、float32 需 18.7GB，无法一次入内存。

本引擎的核心优化
----------------
1. **一次预计算，多次复用**：初始化时把全库所有滑动窗口的 z-score 预计算成
   一个大矩阵 Z (总窗口数, N)，并记录每个窗口所属股票 owner[] 与其在原序列的起点 start[]。
   后续每次匹配只需一次 `Z @ bz / N` 即得全部窗口相关系数，O(总窗口数×N) 的 BLAS 矩阵乘，
   比逐窗口 Python 循环快 2 个数量级。
2. **分块 (chunk) 控内存**：全量 step=1 需 18.7GB 不现实，故支持
   - win_step: 窗口起点抽样（step=3 → 内存/3，等价原 ab_global_pilot 的 --step）
   - dtype=float32: 内存减半
   - chunked precompute: 预计算时分批 np.load，避免峰值内存爆炸
3. **防穿越 (end_index)**：回测时用 mask 屏蔽「投影段会越过 end_index」的窗口，
   语义与 matcher.match_np(end_index=...) 完全一致（start + 2N <= end_index）。
4. **接口对齐**：match() 返回与 matcher.MatchResult 完全一致的对象，
   engine.build_cycles / ab_global_pilot 可直接替换，无需改动下游。

用法
----
  from global_stock_db import GlobalStockDB
  from matrix_matcher import MatrixMatcher
  db = GlobalStockDB(limit=3000)
  mm = MatrixMatcher(db, win=60, win_step=3)   # 预计算一次（几秒~几十秒）
  res = mm.match(btc_closes)                    # 每次匹配仅一次大矩阵乘（毫秒级）
"""
import math
import numpy as np

from matcher import (zscore, dtw, dtw_np, zscore_np,
                     find_local_extrema, ret_std, MatchResult)


class MatrixMatcher:
    def __init__(self, db, win=60, win_step=1, dtype=np.float32,
                 max_windows=None, verbose=False):
        """
        db        : GlobalStockDB / StockDB 实例（需 db.stocks 每只含 numpy closes）
        win       : 匹配窗口长度 N（BTC 1h = 60 点）
        win_step  : 窗口起点抽样步长（>1 降内存/提速，牺牲窗口密度）
        dtype     : 窗口矩阵精度（float32 省内存，相关系数精度足够）
        max_windows: 预计算窗口总数上限（超出则自动增大 win_step 保护内存）；None=不限
        """
        self.db = db
        self.N = int(win)
        self.win_step = max(1, int(win_step))
        self.dtype = dtype
        self.verbose = verbose
        self._build(max_windows)

    # ---------------- 预计算全库窗口 z-score 矩阵 ----------------
    def _build(self, max_windows):
        N = self.N
        stocks = self.db.stocks
        # 第一遍：统计每只可用窗口数（前周期窗口，需 start+2N <= L 才有后周期）
        plans = []   # (stock_idx, starts_array)
        total = 0
        for si, s in enumerate(stocks):
            L = len(s["closes"])
            if L < 2 * N + 1:
                continue
            # 前周期窗口起点范围：0 .. L-2N （含），保证 [start, start+2N) 落在序列内
            max_start = L - 2 * N
            starts = np.arange(0, max_start + 1, self.win_step, dtype=np.int64)
            if len(starts) == 0:
                continue
            plans.append((si, starts))
            total += len(starts)

        # 内存保护：若超过 max_windows，按比例增大等效抽样
        if max_windows and total > max_windows:
            factor = math.ceil(total / max_windows)
            self.win_step *= factor
            if self.verbose:
                print(f"[MatrixMatcher] 窗口总数 {total} > {max_windows}，"
                      f"win_step 自动增至 {self.win_step}")
            plans = []
            total = 0
            for si, s in enumerate(stocks):
                L = len(s["closes"])
                if L < 2 * N + 1:
                    continue
                starts = np.arange(0, L - 2 * N + 1, self.win_step, dtype=np.int64)
                if len(starts):
                    plans.append((si, starts))
                    total += len(starts)

        if total == 0:
            raise RuntimeError("全库无可用窗口（所有序列长度 < 2N+1）")

        # 分配大矩阵
        Z = np.empty((total, N), dtype=self.dtype)          # 每行 = 一个窗口的 z-score
        owner = np.empty(total, dtype=np.int32)             # 窗口所属股票在 stocks 的索引
        start = np.empty(total, dtype=np.int64)             # 窗口在原序列的起点
        L_arr = np.array([len(s["closes"]) for s in stocks], dtype=np.int64)

        row = 0
        for si, starts in plans:
            C = np.asarray(stocks[si]["closes"], dtype=np.float64)
            # 该只所有窗口 (n_win, N)
            wins = np.lib.stride_tricks.sliding_window_view(C, N)[starts]
            wm = wins.mean(axis=1, keepdims=True)
            ws = wins.std(axis=1, keepdims=True)
            ws[ws == 0] = 1.0
            wz = (wins - wm) / ws
            k = len(starts)
            Z[row:row + k] = wz.astype(self.dtype)
            owner[row:row + k] = si
            start[row:row + k] = starts
            row += k

        self.Z = Z
        self.owner = owner
        self.start = start
        self.L_arr = L_arr
        self.n_windows = total
        self.n_stocks_used = len(plans)
        # 预计算每只股票在 Z 中的行区间（用于按股票分组取 argmax）
        # owner 是按 stocks 顺序、块状连续写入的，故可用 searchsorted 边界
        self._stock_row_bounds = self._compute_bounds(owner, len(stocks))
        # 预计算按股票分块结构，供向量化 argmax 使用（P0 提速 #1）
        self._build_blocks()
        if self.verbose:
            mb = Z.nbytes / 1e6
            print(f"[MatrixMatcher] 预计算完成: {self.n_stocks_used} 只 / "
                  f"{total} 窗口 / {mb:.0f} MB / win_step={self.win_step}")

    @staticmethod
    def _compute_bounds(owner, n_stocks):
        """owner 为块状递增序列，返回 {stock_idx: (lo, hi)} 行区间。"""
        bounds = {}
        if len(owner) == 0:
            return bounds
        cur = owner[0]
        lo = 0
        for i in range(1, len(owner)):
            if owner[i] != cur:
                bounds[int(cur)] = (lo, i)
                cur = owner[i]
                lo = i
        bounds[int(cur)] = (lo, len(owner))
        return bounds

    def _build_blocks(self):
        """
        预计算「按股票分块」结构，把 match() 里逐股 Python argmax 循环替换为
        纯 numpy 向量化操作（P0 提速 #1）。

        关键优化（正确且快）：
          1) 用 np.maximum.reduceat 一次扫过全窗口，得到每只股票的最佳 |corr|
             （覆盖 25M 窗口的单个 C 级归约，~20-30ms）。
          2) 仅对 |corr| 最高的 topk 只股票（块）做精确 argmax（每块仅 ~百窗口，可忽略）。
        这样避免了「把 25M 窗口散写到 padded 矩阵」这种反而更慢的伪向量化。
        """
        bounds = self._stock_row_bounds
        if not bounds:
            self.n_blocks = 0
            self.block_si = np.empty(0, dtype=np.int64)
            self.block_lo = np.empty(0, dtype=np.int64)
            self.block_hi = np.empty(0, dtype=np.int64)
            return
        items = sorted(bounds.items(), key=lambda kv: kv[1][0])
        sis, los, his = [], [], []
        for si, (lo, hi) in items:
            sis.append(si)
            los.append(lo)
            his.append(hi)
        self.block_si = np.array(sis, dtype=np.int64)
        self.block_lo = np.array(los, dtype=np.int64)
        self.block_hi = np.array(his, dtype=np.int64)
        self.n_blocks = len(sis)

    # ---------------- 主匹配 ----------------
    def match(self, btc_closes, topk=15, dtw_band=18, exclude_code=None,
              end_index=None, require_negative_corr=False):
        """
        返回 matcher.MatchResult（结构与 matcher.match_np 一致）。
        全库相关系数用一次矩阵乘算出，再按股票分组取每只最佳，topk 做 DTW 精排。
        """
        N = self.N
        if len(btc_closes) < N:
            raise ValueError(f"BTC 序列长度 {len(btc_closes)} < 窗口 {N}")
        bz = np.asarray(zscore(list(btc_closes[-N:])), dtype=self.dtype)

        # 1) 全窗口相关系数：Z @ bz / N （Z 每行、bz 均已 z-score 归一 → 点积/N = r）
        corrs = (self.Z @ bz) / N                       # (n_windows,)
        abs_c = np.abs(corrs)

        # 2) 防穿越 mask：投影段须完全结束于 end_index 之前 → start + 2N <= end_index
        if end_index is not None:
            valid = (self.start + 2 * N) <= end_index
            abs_c = np.where(valid, abs_c, -1.0)

        # 3) 排除指定股票（规则7b）
        stocks = self.db.stocks
        if exclude_code is not None:
            for si, s in enumerate(stocks):
                if s["code"] == exclude_code:
                    lo, hi = self._stock_row_bounds.get(si, (0, 0))
                    if hi > lo:
                        abs_c[lo:hi] = -1.0
                    break

        # 4) 向量化 argmax（P0 提速 #1）
        #    4a. 每只股票的最佳 |corr|：一次 reduceat 扫过全窗口（C 级归约）
        block_max = np.maximum.reduceat(abs_c, self.block_lo)        # (n_blocks,)
        #    4b. 仅对 |corr| 最高的 topk 只股票做精确 argmax（每块仅 ~百窗口，可忽略）
        top_blocks = np.argsort(-block_max)[:topk]
        cand = []   # (abs_r, global_row, si, r)
        for b in top_blocks:
            lo = int(self.block_lo[b])
            hi = int(self.block_hi[b])
            seg = abs_c[lo:hi]
            if seg.size == 0:
                continue
            j = int(np.argmax(seg))
            a = float(seg[j])
            if a < 0:                                    # 全被 mask
                continue
            gr = lo + j
            cand.append((a, gr, int(self.block_si[b]), float(corrs[gr])))
        # require_fit_negative：仅保留负相关候选（corr_r < 0）
        if require_negative_corr:
            cand = [c for c in cand if c[3] < 0]
        if not cand:
            raise RuntimeError("无有效匹配（可能 end_index 过小或全被排除）")
        top = cand   # 已按块 |corr| 降序（top_blocks 有序）

        # 5) DTW 精排（仅 topk，numpy 向量化 band-limited DTW，P0 提速 #2）
        bz_f = bz.astype(np.float64)
        best = None
        for _, gr, si, r in top:
            st = int(self.start[gr])
            C = stocks[si]["closes"]
            w = np.asarray(C[st:st + N], dtype=np.float64)
            wz = zscore_np(w)
            d = dtw_np(bz_f, wz, band=dtw_band)
            if best is None or d < best["dtw"]:
                best = {"dtw": d, "st": st, "si": si, "r": r}

        si = best["si"]
        st = best["st"]
        s = stocks[si]
        C = np.asarray(s["closes"], dtype=np.float64)
        pre_raw = C[st:st + N].tolist()
        post_raw = C[st + N:st + 2 * N].tolist()

        # 6) 方向
        if len(post_raw) >= 2:
            side = 1 if post_raw[1] > post_raw[0] else (-1 if post_raw[1] < post_raw[0] else 0)
        else:
            side = 0

        # 7) 拐点短周期
        ext = find_local_extrema(post_raw)
        segments = []
        for k in range(len(ext) - 1):
            a, b = ext[k], ext[k + 1]
            slope = post_raw[b] - post_raw[a]
            seg_ret = (post_raw[b] / post_raw[a] - 1.0) if post_raw[a] else 0.0
            segments.append({"a": a, "b": b,
                             "sign": 1 if slope > 0 else (-1 if slope < 0 else 0),
                             "ret": round(seg_ret, 5)})

        # 8) 波动率投影
        sg_pre = ret_std(pre_raw)
        sg_post = ret_std(post_raw)
        vol_ratio = (sg_post / sg_pre) if sg_pre > 0 else 1.0

        return MatchResult(s, pre_raw, post_raw, best["dtw"], best["r"],
                           side, segments, vol_ratio, sg_post, sg_pre)


# ---------------- 自测 / 基准 ----------------
if __name__ == "__main__":
    import time
    from global_stock_db import GlobalStockDB
    from matcher import match_np

    LIMIT = 2000
    print(f"加载全球库 limit={LIMIT} ...")
    t0 = time.time()
    db = GlobalStockDB(limit=LIMIT)
    print(f"  {db.size} 只，耗时 {time.time()-t0:.1f}s")

    # 构造一段 BTC 走势（用某只股票的真实窗口，保证有形态）
    btc = np.asarray(db.stocks[0]["closes"][100:160], dtype=np.float64).tolist()

    print("\n[1] 预计算矩阵引擎 ...")
    t0 = time.time()
    mm = MatrixMatcher(db, win=60, win_step=2, verbose=True)
    t_build = time.time() - t0
    print(f"  预计算耗时 {t_build:.1f}s")

    print("\n[2] 匹配提速对比（模拟回测 30 次匹配）...")
    # 矩阵引擎
    t0 = time.time()
    for _ in range(30):
        r1 = mm.match(btc)
    t_mm = time.time() - t0
    # 原 match_np
    t0 = time.time()
    for _ in range(30):
        r2 = match_np(btc, db, win=60)
    t_old = time.time() - t0

    print(f"  MatrixMatcher: {t_mm*1000/30:.1f} ms/次  (30次 {t_mm:.2f}s)")
    print(f"  原 match_np : {t_old*1000/30:.1f} ms/次  (30次 {t_old:.2f}s)")
    print(f"  提速: {t_old/t_mm:.1f}×")
    print(f"\n  结果一致性: MatrixMatcher top1={r1.stock['code']} r={r1.corr_r:.4f} | "
          f"match_np top1={r2.stock['code']} r={r2.corr_r:.4f}")
