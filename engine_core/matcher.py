# -*- coding: utf-8 -*-
"""
形态匹配引擎：BTC 最近 1h 走势 → 全库股票前周期 → 后续周期镜像
============================================================
核心映射假设（用户 2026-07-23 规则）：
  BTC 最近 1h（首周期）  ↔  全库股票某一前周期窗口
  该股票后续周期（与窗口等长）  ↔  BTC 未来 1h

步骤：
  1. BTC 1h 收盘价 z-score 归一化（去量纲、去趋势，只比形状）。
  2. 全库滑动窗口相关性预筛（快），取 top-k 窗口。
  3. 对 top-k 做 DTW 精排（形状距离最小者胜）。
  4. 胜出股票：前周期 = 匹配窗口；后续周期 = 紧接其后的等长段。
  5. 方向 = 后续周期首步涨跌（规则1）。
  6. 后续周期按局部极值切成短周期段（规则4），每段带方向偏置。
  7. 波动率投影 σ_proj = BTC 自身 1h 波动率 × (股票后周期波动 / 前周期波动)（规则6）。
"""
import math
import numpy as np


# ---------------- 基础数学 ----------------
def zscore(seq):
    n = len(seq)
    if n < 2:
        return [0.0] * n
    m = sum(seq) / n
    var = sum((x - m) ** 2 for x in seq) / n
    sd = math.sqrt(var) or 1e-9
    return [(x - m) / sd for x in seq]


def pearson(a, b):
    za = zscore(a)
    zb = zscore(b)
    n = min(len(za), len(zb))
    za, zb = za[:n], zb[:n]
    if n < 2:
        return 0.0
    dot = sum(x * y for x, y in zip(za, zb))
    return dot / n  # 已归一化 -> 即相关系数 r


def dtw(a, b, band=None):
    """归一化 DTW 距离（越小越相似）。band 限制搜索宽度，保证局部对齐。"""
    n, m = len(a), len(b)
    if band is None:
        band = max(n, m)
    INF = float("inf")
    prev = [INF] * (m + 1)
    prev[0] = 0.0
    for i in range(1, n + 1):
        cur = [INF] * (m + 1)
        lo = max(1, i - band)
        hi = min(m, i + band)
        ai = a[i - 1]
        for j in range(lo, hi + 1):
            c = (ai - b[j - 1]) ** 2
            cur[j] = c + min(prev[j], cur[j - 1], prev[j - 1])
        prev = cur
    return math.sqrt(prev[m] / (n + m))


def zscore_np(seq):
    """numpy 向量化 z-score（与 zscore 语义一致，ddof=0）。"""
    a = np.asarray(seq, dtype=np.float64)
    n = a.shape[0]
    if n < 2:
        return a
    m = a.mean()
    sd = a.std()
    if sd == 0.0:
        sd = 1e-9
    return (a - m) / sd


def dtw_np(a, b, band=None):
    """
    numpy 向量化（C 速度）Sakoe-Chiba band-limited DTW 距离（越小越相似）。
    与 dtw() 数学完全一致（标准递推 D[i,j] = c + min(D[i-1,j], D[i,j-1], D[i-1,j-1])），
    但逐行用向量化运算 + 行内前缀最小（min-plus 累积）实现，避免 Python 双重循环。

    关键点：标准 DTW 行内存在左依赖（D[i,j] 依赖 D[i,j-1]），不能简单地"读上一行"向量化。
    正确做法是把"从 (i,k) 横向走到 (i,j)"的开销写成
        D[i,j] = min( c_j + A[j],  Q[j] + min_{k<j}(D[i,k] - Q[k]) )
    其中 A[j]=min(D[i-1,j], D[i-1,j-1])、Q 为 c 的前缀和。右侧后缀项即
    np.minimum.accumulate(V) 的前缀最小（V[k]=c_k+A[k]-Q[k]），故整行可向量化且数值与 dtw() 一致。
    """
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    n, m = a.shape[0], b.shape[0]
    if band is None:
        band = max(n, m)
    INF = np.inf
    D = np.full((n + 1, m + 1), INF, dtype=np.float64)
    D[0, 0] = 0.0
    for i in range(1, n + 1):
        lo = max(1, i - band)
        hi = min(m, i + band)
        if lo > hi:
            continue
        ai = a[i - 1]
        # 仅在 band 窗口 [lo, hi] 内计算，避免带外 inf 列参与前缀和（inf-inf=nan）
        W = hi - lo + 1
        cw = (ai - b[lo - 1:hi]) ** 2                       # (W,) 本行各列步进代价
        Aw = np.minimum(D[i - 1, lo - 1:hi], D[i - 1, lo:hi + 1])   # A[j]=min(D[i-1,j],D[i-1,j-1])
        Qw = np.cumsum(cw)                                  # 带内前缀和 sum_{t=lo}^{j} c_t
        # 行内前缀最小（min-plus 累积）：D[i,j] = min(c_j+A[j], Q[j] + min_{k<j}(D[i,k]-Q[k]))
        Vw = cw + Aw - Qw
        pmin_w = np.minimum.accumulate(Vw)
        shift_w = np.empty(W)
        shift_w[0] = INF
        shift_w[1:] = pmin_w[:-1]                           # min_{k<j} V[k]
        Dlocal = np.minimum(cw + Aw, Qw + shift_w)
        D[i, lo:hi + 1] = Dlocal
    return math.sqrt(D[n, m] / (n + m))


def find_local_extrema(seq):
    """严格局部极值索引（含首尾），用于拐点短周期切分。"""
    n = len(seq)
    ext = [0]
    for i in range(1, n - 1):
        if (seq[i] > seq[i - 1] and seq[i] > seq[i + 1]) or \
           (seq[i] < seq[i - 1] and seq[i] < seq[i + 1]):
            ext.append(i)
    ext.append(n - 1)
    # 去重相邻
    return ext


def ret_std(seq):
    """对数收益率标准差（波动率）。"""
    if len(seq) < 2:
        return 0.0
    rs = [math.log(seq[i + 1] / seq[i]) for i in range(len(seq) - 1)]
    m = sum(rs) / len(rs)
    var = sum((v - m) ** 2 for v in rs) / len(rs)
    return math.sqrt(var)


# ---------------- 匹配结果 ----------------
class MatchResult:
    def __init__(self, stock, pre_raw, post_raw, dtw_d, corr_r,
                 side, segments, vol_ratio, sigma_post, sigma_pre):
        self.stock = stock
        self.pre_raw = pre_raw          # 前周期（原始价，用于绘图）
        self.post_raw = post_raw        # 后续周期（原始价，镜像 BTC 未来）
        self.dtw_d = dtw_d
        self.corr_r = corr_r
        self.side = side                # +1 多 / -1 空 / 0 中性
        self.segments = segments        # [{a,b,sign,ret}] 拐点短周期
        self.vol_ratio = vol_ratio      # 后/前 周期波动比
        self.sigma_post = sigma_post
        self.sigma_pre = sigma_pre

    def to_dict(self):
        return {
            "code": self.stock["code"],
            "name": self.stock["name"],
            "market": self.stock["market"],
            "pre_raw": self.pre_raw,
            "post_raw": self.post_raw,
            "dtw_d": round(self.dtw_d, 4),
            "corr_r": round(self.corr_r, 4),
            "side": self.side,
            "side_label": {1: "做多 LONG", -1: "做空 SHORT", 0: "中性"}[self.side],
            "segments": self.segments,
            "vol_ratio": round(self.vol_ratio, 4),
            "sigma_post": round(self.sigma_post, 6),
            "sigma_pre": round(self.sigma_pre, 6),
        }


# ---------------- 主匹配函数 ----------------
def match(btc_closes, db, win=None, step=2, topk=15, dtw_band=18, exclude_code=None, end_index=None):
    """
    btc_closes: BTC 最近 1h 收盘价列表（长度 >= win）
    db: StockDB 实例
    exclude_code: 排除某股票（规则7b：清仓后找"其他"形态一致的股票）
    end_index: 回测防穿越——仅允许窗口起点使「投影段」完全结束于该索引之前
               （即 start+2N <= end_index），避免用到未来信息。默认 None=不限。
    返回 MatchResult
    """
    N = win or len(btc_closes)
    if len(btc_closes) < N:
        raise ValueError(f"BTC 序列长度 {len(btc_closes)} < 窗口 {N}")
    bz = zscore(btc_closes[-N:])

    # 1) 相关性预筛
    candidates = []  # (abs_r, start, stock, r)
    for s in db.stocks:
        if exclude_code and s["code"] == exclude_code:
            continue
        closes = s["closes"]
        L = len(closes)
        if L < 2 * N + 1:
            continue
        max_start = L - 2 * N + 1
        if end_index is not None:
            max_start = min(max_start, max(0, end_index - 2 * N + 1))
        best_local = None
        for start in range(0, max_start, step):
            w = closes[start:start + N]
            r = pearson(bz, w)
            sc = abs(r)
            if best_local is None or sc > best_local[0]:
                best_local = (sc, start, r)
        candidates.append((best_local[0], best_local[1], s, best_local[2]))

    if not candidates:
        raise RuntimeError("股票库样本不足，无法匹配（需至少 2N+1 长度）")

    candidates.sort(key=lambda c: -c[0])
    top = candidates[:topk]

    # 2) DTW 精排
    best = None
    for _, start, s, r in top:
        wz = zscore(s["closes"][start:start + N])
        d = dtw(bz, wz, band=dtw_band)
        if best is None or d < best["dtw"]:
            best = {"dtw": d, "start": start, "s": s, "r": r}

    s = best["s"]
    start = best["start"]
    pre_raw = s["closes"][start:start + N]
    post_raw = s["closes"][start + N:start + 2 * N]

    # 3) 方向：后续周期首步
    if len(post_raw) >= 2:
        side = 1 if post_raw[1] > post_raw[0] else (-1 if post_raw[1] < post_raw[0] else 0)
    else:
        side = 0

    # 4) 拐点短周期分解
    ext = find_local_extrema(post_raw)
    segments = []
    for k in range(len(ext) - 1):
        a, b = ext[k], ext[k + 1]
        slope = post_raw[b] - post_raw[a]
        seg_ret = (post_raw[b] / post_raw[a] - 1.0) if post_raw[a] else 0.0
        segments.append({
            "a": a, "b": b,
            "sign": 1 if slope > 0 else (-1 if slope < 0 else 0),
            "ret": round(seg_ret, 5),
        })

    # 5) 波动率投影
    sg_pre = ret_std(pre_raw)
    sg_post = ret_std(post_raw)
    vol_ratio = (sg_post / sg_pre) if sg_pre > 0 else 1.0

    return MatchResult(s, pre_raw, post_raw, best["dtw"], best["r"],
                       side, segments, vol_ratio, sg_post, sg_pre)


# ---------------- numpy 向量化快速匹配（大宇宙） ----------------
def match_np(btc_closes, db, win=None, topk=15, dtw_band=18, exclude_code=None, end_index=None, require_negative_corr=False):
    """
    与 match() 语义一致，但用 numpy 滑动窗口 + 批量点积做相关性预筛，
    可支撑数万只股票的大宇宙（纯 Python 版 match() 在万只级会极慢）。
    返回 MatchResult（结构完全一致，build_cycles 无需改动）。
    end_index: 回测防穿越，含义同 match()（start+2N <= end_index）。
    require_negative_corr: 仅从负相关候选中选最优（require_fit_negative 模式用）。
    """
    N = win or len(btc_closes)
    if len(btc_closes) < N:
        raise ValueError(f"BTC 序列长度 {len(btc_closes)} < 窗口 {N}")
    bz = np.asarray(zscore(btc_closes[-N:]), dtype=np.float64)   # 长度 N 的 z-score

    # 1) 相关性预筛（批量）
    candidates = []
    for s in db.stocks:
        if exclude_code and s["code"] == exclude_code:
            continue
        C = s["closes"]
        L = len(C)
        if L < 2 * N + 1:
            continue
        max_start = L - 2 * N + 1
        if end_index is not None:
            max_start = min(max_start, max(0, end_index - 2 * N + 1))
        if max_start < 1:
            continue
        C = np.asarray(C, dtype=np.float64)
        # 仅取允许范围内的窗口（防穿越）：[:max_start]
        wins = np.lib.stride_tricks.sliding_window_view(C, N)[:max_start]     # (max_start, N)
        if len(wins) == 0:
            continue
        wm = wins.mean(axis=1, keepdims=True)
        ws = wins.std(axis=1, keepdims=True)
        ws[ws == 0] = 1.0
        wz = (wins - wm) / ws                       # 标准 z-score（行）
        # 相关系数 r = (wz @ bz) / N （两边都已 z-score 归一）
        corrs = (wz @ bz) / N
        abs_c = np.abs(corrs)
        bi = int(np.argmax(abs_c))
        candidates.append((float(abs_c[bi]), bi, s, float(corrs[bi])))

    # require_fit_negative 模式：仅保留负相关候选（corr_r < 0）
    if require_negative_corr:
        candidates = [c for c in candidates if c[3] < 0]

    if not candidates:
        raise RuntimeError("股票库样本不足，无法匹配（需至少 2N+1 长度）")

    candidates.sort(key=lambda c: -c[0])
    top = candidates[:topk]

    # 2) DTW 精排（仅 topk，numpy 向量化 dtw_np）
    bz_f = bz.astype(np.float64)
    best = None
    for _, bi, s, r in top:
        w_raw = s["closes"][bi:bi + N]
        w_arr = np.asarray(w_raw, dtype=np.float64) if not isinstance(w_raw, np.ndarray) else w_raw
        wz = zscore_np(w_arr)
        d = dtw_np(bz_f, wz, band=dtw_band)
        if best is None or d < best["dtw"]:
            best = {"dtw": d, "bi": bi, "s": s, "r": r, "w_raw": w_raw}

    s = best["s"]
    bi = best["bi"]
    pre_raw = s["closes"][bi:bi + N]
    post_raw = s["closes"][bi + N:bi + 2 * N]
    pre_raw = pre_raw.tolist() if hasattr(pre_raw, "tolist") else list(pre_raw)
    post_raw = post_raw.tolist() if hasattr(post_raw, "tolist") else list(post_raw)

    # 3) 方向：后续周期首步
    if len(post_raw) >= 2:
        side = 1 if post_raw[1] > post_raw[0] else (-1 if post_raw[1] < post_raw[0] else 0)
    else:
        side = 0

    # 4) 拐点短周期分解
    ext = find_local_extrema(post_raw)
    segments = []
    for k in range(len(ext) - 1):
        a, b = ext[k], ext[k + 1]
        slope = post_raw[b] - post_raw[a]
        seg_ret = (post_raw[b] / post_raw[a] - 1.0) if post_raw[a] else 0.0
        segments.append({
            "a": a, "b": b,
            "sign": 1 if slope > 0 else (-1 if slope < 0 else 0),
            "ret": round(seg_ret, 5),
        })

    # 5) 波动率投影
    sg_pre = ret_std(pre_raw)
    sg_post = ret_std(post_raw)
    vol_ratio = (sg_post / sg_pre) if sg_pre > 0 else 1.0

    return MatchResult(s, pre_raw, post_raw, best["dtw"], best["r"],
                       side, segments, vol_ratio, sg_post, sg_pre)
