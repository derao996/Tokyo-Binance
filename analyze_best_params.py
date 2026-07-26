# -*- coding: utf-8 -*-
"""
纸面测试 · 最佳参数自动寻优
============================
目标：把「独立面板 PAPER 纸面模拟」的开平仓逻辑（硬止损 / SBD 共识清盘 /
移动跟踪止盈 / 动态跟涨止损 / 周期强平）忠实搬到离线回测里，用**真实 BTC 1h**
数据 + **真实股票宇宙**做参数网格寻优，自动给出最佳可调参数组合。

核心设计（可扩展、可复现）
--------------------------
1. 匹配器只跑一遍生成开仓候选（常规匹配，昂贵部分只做一次）：
   每个候选记录 side / corr_r / entry / sigma_btc / vol_ratio / 未来 Hmax 根 BTC 收盘价路径。
   候选缓存到 candidates_cache.json，重复寻优无需再跑匹配器。
2. 退出模拟：逐根前向 K 线复刻 real_universe_bridge.BridgeEngine.manage_position 的
   判定顺序（peak→ratchet→hit_sl→hit_sbd→trailing→timeout），与面板/桥接完全一致。
3. 网格扫描：min_corr / sl_pct / tp_pct / T / trail_dist / trailing / use_ratchet /
   ratchet_pct。杠杆、仓位、win、H 固定。
4. 排名：综合净收益 + 风险指标（胜率/方向准确/最大回撤/盈亏比/夏普式），输出：
     - best_by_net        : 净收益最高（满足最小样本量）
     - best_risk_adjusted : 风险调整最优（net / maxdd）
     - 当前面板默认        : 作为对照基线
   结果落盘 best_params_result.json，供报告页读取。

诚实披露
--------
- 「周期强平」在真实 1h 数据上以最大持仓 H 根 K 线近似（面板 sim 周期≈75s，本处 H=12h，
  沿用 backtest_1h 的 horizon 约定），使退出规则真正生效；绝对数值随 H/数据窗口变化，
  故结论以「相对排名 + 方向」为准。
- sigma_btc 用开仓窗口对数收益率标准差 ret_std(window)（与 matcher.ret_std 一致）。
"""
import argparse
import itertools
import json
import math
import os
import sys
import time
import urllib.request

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "engine_core"))

from global_stock_db import GlobalStockDB          # noqa: E402
from matrix_matcher import MatrixMatcher           # noqa: E402
from matcher import ret_std                        # noqa: E402

CACHE_DEFAULT = r"C:/Users/diaoli/WorkBuddy/2026-06-28-13-48-25/btc_match_cache"
FEE_RATE = 0.0004
COST_K = 20.0   # effective_min_corr = min_corr + cost_penalty*fee_rate*COST_K（此处直接扫 min_corr 门槛）


# ==================== BTC 数据 ====================
def fetch_btc(interval="1h", limit=1000):
    for host in ("https://data-api.binance.vision", "https://api.binance.com"):
        try:
            url = f"{host}/api/v3/klines?symbol=BTCUSDT&interval={interval}&limit={limit}"
            req = urllib.request.Request(url, headers={"User-Agent": "opt/1.0"})
            with urllib.request.urlopen(req, timeout=25) as r:
                data = json.loads(r.read().decode("utf-8"))
            return [float(row[4]) for row in data]
        except Exception as e:
            print(f"  [warn] {host} 拉取失败: {e}")
    raise RuntimeError("BTC 1h 数据拉取失败（所有源）")


# ==================== 候选生成（匹配器两遍） ====================
def build_candidates(db, mm, btc, win, Hmax, t_step, topk=15, dtw_band=18):
    """沿 BTC 历史滚动，对每个开仓时刻生成常规匹配候选。"""
    btc = np.asarray(btc, dtype=np.float64)
    L = len(btc)
    normal = []
    t0 = time.time()
    n_scan = 0
    for t in range(win, L - Hmax, t_step):
        w = btc[t - win:t]
        sigma_btc = ret_std(w.tolist())
        if sigma_btc <= 0:
            continue
        entry = float(btc[t])
        fwd = [float(x) for x in btc[t + 1:t + 1 + Hmax]]
        n_scan += 1
        try:
            m = mm.match(list(w), topk=topk, dtw_band=dtw_band)
            if m.side != 0:
                normal.append({"i": t, "side": int(m.side), "corr_r": float(m.corr_r),
                               "entry": entry, "sigma_btc": float(sigma_btc),
                               "vol_ratio": float(m.vol_ratio), "code": m.stock["code"],
                               "fwd": fwd})
        except Exception:
            pass
        if n_scan % 100 == 0:
            print(f"    扫描 {n_scan} 时刻... normal={len(normal)} "
                  f"({time.time()-t0:.0f}s)", flush=True)
    print(f"  候选生成完成：扫描 {n_scan} 时刻 → normal={len(normal)} "
          f"耗时 {time.time()-t0:.0f}s")
    return {"normal": normal,
            "meta": {"win": win, "Hmax": Hmax, "t_step": t_step, "n_scan": n_scan,
                     "btc_len": L, "btc_first": float(btc[0]), "btc_last": float(btc[-1])}}


# ==================== 单笔退出模拟（复刻 manage_position 判定顺序） ====================
def simulate_trade(c, P):
    """返回 (net_usdt, pnl_pct, reason)。P 为参数字典。"""
    side = c["side"]; entry = c["entry"]; sigma_btc = c["sigma_btc"]; vol_ratio = c["vol_ratio"]
    fwd = c["fwd"]
    lev = P["leverage"]; notional = P["notional"]
    fee = notional * lev * FEE_RATE * 2.0
    band_frac = P["T"] * (sigma_btc * vol_ratio)
    if side > 0:
        sl = entry * (1 - P["sl_pct"] / 100.0); sbd = entry * (1 - band_frac)
    else:
        sl = entry * (1 + P["sl_pct"] / 100.0); sbd = entry * (1 + band_frac)
    sl_init = sl
    peak = entry; trail_active = False; trail_stop = entry; ratchet_on = False
    H = min(P["H"], len(fwd))
    exit_price = None; reason = None
    for k in range(H):
        price = fwd[k]
        # peak
        peak = max(peak, price) if side > 0 else min(peak, price)
        # 规则8：动态跟涨止损
        if P["use_ratchet"]:
            r = P["ratchet_pct"] / 100.0
            if side > 0:
                cand = peak * (1 - r)
                if cand > sl:
                    if not ratchet_on and cand > sl_init:
                        ratchet_on = True
                    sl = cand
            else:
                cand = peak * (1 + r)
                if cand < sl:
                    if not ratchet_on and cand < sl_init:
                        ratchet_on = True
                    sl = cand
        hit_sl = (side > 0 and price <= sl) or (side < 0 and price >= sl)
        hit_sbd = (side > 0 and price <= sbd) or (side < 0 and price >= sbd)
        if hit_sl:
            exit_price = price; reason = "ratchet" if ratchet_on else "sl"; break
        if hit_sbd:
            exit_price = price; reason = "sbd"; break
        # 移动跟踪止盈
        pnl_pct = ((price / entry - 1) if side > 0 else (entry / price - 1)) * 100 * lev
        if P["trailing"]:
            if not trail_active and pnl_pct >= P["tp_pct"]:
                trail_active = True
                trail_stop = price - side * P["trail_dist"] * sigma_btc * entry
            if trail_active:
                new_stop = price - side * P["trail_dist"] * sigma_btc * entry
                if side > 0:
                    trail_stop = max(trail_stop, new_stop)
                    if price <= trail_stop:
                        exit_price = price; reason = "trail"; break
                else:
                    trail_stop = min(trail_stop, new_stop)
                    if price >= trail_stop:
                        exit_price = price; reason = "trail"; break
        if k == H - 1:
            exit_price = price; reason = "timeout"
    if exit_price is None:
        exit_price = fwd[H - 1]; reason = "timeout"
    pnl_pct = ((exit_price / entry - 1) if side > 0 else (entry / exit_price - 1)) * 100 * lev
    pnl = notional * pnl_pct / 100.0
    net = pnl - fee
    return net, pnl_pct, reason


# ==================== 一个参数组合的回测汇总 ====================
def eval_config(cands_normal, P, want_curve=False):
    src = cands_normal
    nets = []
    n_dir_ok = 0
    reasons = {}
    for c in src:
        if abs(c["corr_r"]) < P["min_corr"]:
            continue
        net, pnl_pct, reason = simulate_trade(c, P)
        nets.append(net)
        if pnl_pct > 0:
            n_dir_ok += 1
        reasons[reason] = reasons.get(reason, 0) + 1
    n = len(nets)
    if n == 0:
        base = {"n_trades": 0, "total_net": 0.0, "mean_net": 0.0, "winrate_pct": 0.0,
                "dir_acc_pct": 0.0, "max_dd": 0.0, "profit_factor": 0.0, "sharpe": 0.0,
                "reasons": reasons}
        if want_curve:
            base["curve"] = []
        return base
    arr = np.asarray(nets, dtype=np.float64)
    total = float(arr.sum())
    wins = int((arr > 0).sum())
    gains = float(arr[arr > 0].sum())
    losses = float(-arr[arr < 0].sum())
    equity = np.cumsum(arr)
    peak = np.maximum.accumulate(equity)
    dd = float((peak - equity).max()) if n else 0.0
    std = float(arr.std())
    stats = {
        "n_trades": n,
        "total_net": round(total, 2),
        "mean_net": round(total / n, 4),
        "winrate_pct": round(100.0 * wins / n, 1),
        "dir_acc_pct": round(100.0 * n_dir_ok / n, 1),
        "max_dd": round(dd, 2),
        "profit_factor": round(gains / losses, 3) if losses > 0 else (999.0 if gains > 0 else 0.0),
        "sharpe": round((total / n) / std, 3) if std > 0 else 0.0,
        "reasons": reasons,
    }
    if want_curve:
        stats["curve"] = [round(float(x), 2) for x in equity]
    return stats


def cfg_signature(P):
    keys = ["min_corr", "sl_pct", "tp_pct", "T", "trail_dist",
            "trailing", "use_ratchet", "ratchet_pct"]
    return {k: P[k] for k in keys}


# ==================== 主流程 ====================
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None, help="加载股票只数；None=全量")
    ap.add_argument("--btc-bars", type=int, default=1200)
    ap.add_argument("--win", type=int, default=30)
    ap.add_argument("--win-step", type=int, default=3)
    ap.add_argument("--hmax", type=int, default=24, help="缓存的前向K线根数")
    ap.add_argument("--hold", type=int, default=12, help="周期强平最大持仓根数 H")
    ap.add_argument("--t-step", type=int, default=1, help="开仓时刻扫描步长")
    ap.add_argument("--leverage", type=float, default=3.0)
    ap.add_argument("--notional", type=float, default=50.0)
    ap.add_argument("--min-trades", type=int, default=15, help="best_by_net 的最小样本量护栏")
    ap.add_argument("--cache-dir", default=CACHE_DEFAULT)
    ap.add_argument("--rebuild", action="store_true", help="忽略候选缓存，强制重算")
    args = ap.parse_args()

    cand_file = os.path.join(HERE, "candidates_cache.json")
    btc_src = None

    if (not args.rebuild) and os.path.exists(cand_file):
        print(f"[opt] 载入候选缓存 {cand_file}")
        with open(cand_file, "r", encoding="utf-8") as f:
            cands = json.load(f)
        meta = cands["meta"]
        if meta.get("win") != args.win or meta.get("Hmax") != args.hmax:
            print("  缓存 win/Hmax 与参数不符，改为重算。")
            cands = None
        else:
            btc_src = meta.get("btc_source", "缓存")
    else:
        cands = None

    if cands is None:
        print(f"[opt] 加载股票宇宙 (limit={args.limit or '全量'}) ...")
        t0 = time.time()
        db = GlobalStockDB(cache_dir=args.cache_dir, limit=args.limit, min_points=2 * args.win + 1)
        print(f"  已加载 {db.size} 只，耗时 {time.time()-t0:.1f}s")
        print(f"[opt] 预计算 MatrixMatcher(win={args.win}, win_step={args.win_step}) ...")
        t0 = time.time()
        mm = MatrixMatcher(db, win=args.win, win_step=args.win_step, verbose=True)
        print(f"  就绪，耗时 {time.time()-t0:.1f}s")
        print(f"[opt] 拉取真实 BTC 1h K线 {args.btc_bars} 根 ...")
        try:
            btc = fetch_btc("1h", args.btc_bars)
            btc_src = "Binance 1h (真实)"
        except Exception as e:
            raise SystemExit(f"BTC 数据不可用：{e}")
        print(f"  BTC {len(btc)} 根：{btc[0]:.1f} → {btc[-1]:.1f}")
        print(f"[opt] 生成开仓候选（常规匹配）...")
        cands = build_candidates(db, mm, btc, args.win, args.hmax, args.t_step)
        cands["meta"]["btc_source"] = btc_src
        cands["meta"]["db_size"] = db.size
        with open(cand_file, "w", encoding="utf-8") as f:
            json.dump(cands, f, ensure_ascii=False)
        print(f"  候选已缓存: {cand_file}")

    cn = cands["normal"]
    meta = cands["meta"]
    print(f"[opt] 候选就绪：normal={len(cn)} | BTC={meta.get('btc_source')} "
          f"db_size={meta.get('db_size')}")

    # ---------------- 网格 ----------------
    GRID = {
        "min_corr":   [0.90, 0.92, 0.94, 0.95],
        "sl_pct":     [0.5, 0.8, 1.0, 1.5, 2.0, 3.0],
        "tp_pct":     [0.8, 1.0, 1.5, 2.0],
        "T":          [2.0, 2.5, 3.0],
        "trail_dist": [1.5, 2.0, 2.5],
        "trailing":   [True],
    }
    RATCHET = [(False, 3.0), (True, 2.0), (True, 3.0)]  # (use_ratchet, ratchet_pct)

    fixed = {"leverage": args.leverage, "notional": args.notional, "H": args.hold}
    combos = list(itertools.product(
        GRID["min_corr"], GRID["sl_pct"], GRID["tp_pct"],
        GRID["T"], GRID["trail_dist"], GRID["trailing"], RATCHET))
    print(f"[opt] 网格组合数 = {len(combos)}，开始扫描 ...")

    results = []
    t0 = time.time()
    for i, (mc, sl, tp, T, tr, trl, (ur, rp)) in enumerate(combos):
        P = dict(fixed, min_corr=mc, sl_pct=sl, tp_pct=tp, T=T,
                 trail_dist=tr, trailing=trl, use_ratchet=ur, ratchet_pct=rp)
        st = eval_config(cn, P)
        st["cfg"] = cfg_signature(P)
        results.append(st)
        if (i + 1) % 500 == 0:
            print(f"    {i+1}/{len(combos)} ({time.time()-t0:.0f}s)", flush=True)
    print(f"[opt] 扫描完成，耗时 {time.time()-t0:.0f}s")

    # ---------------- 排名 ----------------
    valid = [r for r in results if r["n_trades"] >= args.min_trades]
    by_net = sorted(valid, key=lambda r: -r["total_net"])
    # 风险调整：net / (maxdd+eps)，要求正净收益
    def risk_score(r):
        if r["total_net"] <= 0:
            return -1e9
        return r["total_net"] / (r["max_dd"] + 1.0)
    by_risk = sorted([r for r in valid if r["total_net"] > 0], key=lambda r: -risk_score(r))

    # 当前面板默认组合
    default_P = dict(fixed, min_corr=0.93, sl_pct=1.0, tp_pct=1.0,
                     T=2.5, trail_dist=2.5, trailing=True,
                     use_ratchet=False, ratchet_pct=3.0)
    default_stat = eval_config(cn, default_P, want_curve=True)
    default_stat["cfg"] = cfg_signature(default_P)

    best_net = by_net[0] if by_net else None
    best_risk = by_risk[0] if by_risk else None

    # 为 best 补权益曲线
    def with_curve(r):
        if r is None:
            return None
        P = dict(fixed, **r["cfg"])
        full = eval_config(cn, P, want_curve=True)
        full["cfg"] = r["cfg"]
        return full
    best_net_full = with_curve(best_net)
    best_risk_full = with_curve(best_risk)

    # ---------------- 敏感性（单因子边际，其余固定为 best_by_net） ----------------
    sens = {}
    if best_net:
        base_cfg = dict(best_net["cfg"])
        for factor, values in (("sl_pct", GRID["sl_pct"]),
                               ("use_ratchet", [False, True])):
            rows = []
            for v in values:
                cfg2 = dict(base_cfg)
                cfg2[factor] = v
                if factor == "use_ratchet" and v is False:
                    cfg2["ratchet_pct"] = base_cfg.get("ratchet_pct", 3.0)
                P = dict(fixed, **cfg2)
                s = eval_config(cn, P)
                rows.append({"value": v, "total_net": s["total_net"],
                             "n_trades": s["n_trades"], "winrate_pct": s["winrate_pct"],
                             "max_dd": s["max_dd"]})
            sens[factor] = rows

    payload = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "meta": meta,
        "fixed": fixed,
        "grid_size": len(combos),
        "min_trades_guard": args.min_trades,
        "default": default_stat,
        "best_by_net": best_net_full,
        "best_risk_adjusted": best_risk_full,
        "top10_by_net": [{k: r[k] for k in ("cfg", "n_trades", "total_net", "mean_net",
                                            "winrate_pct", "dir_acc_pct", "max_dd",
                                            "profit_factor", "sharpe")} for r in by_net[:10]],
        "top10_by_risk": [{k: r[k] for k in ("cfg", "n_trades", "total_net", "mean_net",
                                             "winrate_pct", "dir_acc_pct", "max_dd",
                                             "profit_factor", "sharpe")} for r in by_risk[:10]],
        "sensitivity": sens,
    }
    out = os.path.join(HERE, "best_params_result.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"[opt] 结果已保存: {out}")

    # ---------------- 控制台摘要 ----------------
    def fmt(r, tag):
        if not r:
            print(f"  [{tag}] 无满足样本量的组合")
            return
        c = r["cfg"]
        print(f"  [{tag}] net={r['total_net']:+.2f}u n={r['n_trades']} 胜率={r['winrate_pct']}% "
              f"maxDD={r['max_dd']} PF={r['profit_factor']} | "
              f"mc={c['min_corr']} sl={c['sl_pct']} tp={c['tp_pct']} "
              f"T={c['T']} tr={c['trail_dist']} ratchet={c['use_ratchet']}/{c['ratchet_pct']}")
    print("=" * 78)
    fmt(default_stat, "当前默认")
    fmt(best_net_full, "净收益最优")
    fmt(best_risk_full, "风险调整最优")
    print("=" * 78)


if __name__ == "__main__":
    main()
