# -*- coding: utf-8 -*-
"""
同频 1h 形态镜像回测（westock 1h 宇宙 + 真实 BTC 1h）
====================================================
目的：把"形态镜像"范式放到**真正同频**的场景验证——股票宇宙与 BTC 查询都是 1h，
消除原日线股票 vs 小时 BTC 的尺度错配。

数据：
  - 股票宇宙：stock_db_1h.json（由 fetch_westock_1h.py 生成；当前为 npz 日线占位 1h，
    真实 1h 需重连 westock MCP 后 `fetch_westock_1h.py --from-records` 重建后重跑本脚本）。
  - BTC 1h：默认从 Binance data-api（公开无需 Key）拉取真实数据；网络失败时回退合成 BTC 并标注。

方法（与 tune_backtest 一致，look-ahead-free）：
  沿 BTC 历史滚动：t 时刻用 BTC[t-win:t] 匹配 1h 股票库，取被匹配股票"后续窗口"首步方向
  作 side，以 BTC 未来固定 horizon 根真实收益结算；手续费按 名义×杠杆×fee_rate×2 计。
  仅当 |corr_r| >= effective_min_corr 且 side!=0 才计入。对比 BASELINE vs TUNED。

诚实披露：
  - 当前 1h 宇宙是占位数据（日线冒充），绝对数值仅作管线演示；真实结论需 westock 1h 重跑。
  - 固定 horizon 一周期持仓是引擎"1h 周期强平"的简化，不含 SBD/跟踪止盈，故只做相对期望对比。

用法：
  python backtest_1h.py                         # 默认 universe=stock_db_1h.json, horizon=12
  python backtest_1h.py --universe stock_db_1h.json --horizon 6
  python backtest_1h.py --btc-bars 1500 --notional 50 --leverage 3
"""
import argparse
import json
import math
import os
import time
import urllib.request

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys_path = os.path.join(HERE, "engine_core")
import sys
sys.path.insert(0, sys_path)

from json_stock_db import JsonStockDB
from matrix_matcher import MatrixMatcher

FEE_RATE = 0.0004
COST_K = 20.0

CONFIGS = {
    "BASELINE": {"min_corr": 0.93, "win": 60, "cost_penalty": 0.0},
    "TUNED":    {"min_corr": 0.95, "win": 30, "cost_penalty": 1.5},
}


def effective_min_corr(min_corr, cost_penalty, fee_rate=FEE_RATE):
    return min(0.999, float(min_corr) + float(cost_penalty) * float(fee_rate) * COST_K)


def fetch_btc(interval="1h", limit=1000):
    url = (f"https://data-api.binance.vision/api/v3/klines"
           f"?symbol=BTCUSDT&interval={interval}&limit={limit}")
    req = urllib.request.Request(url, headers={"User-Agent": "bt/1.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.loads(r.read().decode("utf-8"))
    return [float(row[4]) for row in data]


def synth_btc_like(universe, n):
    """网络不可达时的回退：用宇宙波动率合成一段 BTC 1h（仅管线演示，不代表真实价格）。"""
    import numpy as _np
    # 取宇宙收益率波动的中位尺度
    rets = []
    for s in universe.stocks:
        c = s["closes"]
        if len(c) > 2:
            rets.append(np.diff(np.log(c)))
    sigma = np.median(np.std(np.array(rets), axis=1)) if rets else 0.01
    r = np.random.randn(n) * sigma
    px = 30000.0 * np.exp(np.cumsum(r))
    return px.tolist()


def run_config(name, cfg, db, btc, horizon, notional, leverage, fee_rate,
               win_step, topk, verbose=True):
    win = int(cfg["win"])
    eff_mc = effective_min_corr(cfg["min_corr"], cfg["cost_penalty"], fee_rate)
    t0 = time.time()
    mm = MatrixMatcher(db, win=win, win_step=win_step, verbose=False)
    if verbose:
        print(f"[{name}] MatrixMatcher 就绪 win={win} 耗时 {time.time()-t0:.1f}s | "
              f"effective_min_corr={eff_mc:.4f}")

    btc = np.asarray(btc, dtype=np.float64)
    L = len(btc)
    fee = notional * leverage * fee_rate * 2.0
    dtw_band = max(4, min(18, win // 2))

    taken = []
    n_scanned = 0
    n_neutral = 0
    t1 = time.time()
    for t in range(win, L - horizon):
        w = btc[t - win:t]
        try:
            res = mm.match(w, topk=topk, dtw_band=dtw_band)
        except Exception:
            continue
        n_scanned += 1
        side = res.side
        if side == 0:
            n_neutral += 1
            continue
        if abs(res.corr_r) < eff_mc:
            continue
        entry = btc[t]
        exit_px = btc[t + horizon]
        fut_ret = (exit_px / entry - 1.0) if entry else 0.0
        pnl = side * fut_ret * notional * leverage
        net = pnl - fee
        taken.append({
            "corr_r": round(float(res.corr_r), 4),
            "side": int(side),
            "match_code": res.stock["code"],
            "fut_ret": round(float(fut_ret), 5),
            "net": round(float(net), 4),
            "win_flag": 1 if net > 0 else 0,
            "dir_ok": 1 if ((side > 0 and fut_ret > 0) or (side < 0 and fut_ret < 0)) else 0,
        })
    dur = time.time() - t1

    n = len(taken)
    if n:
        nets = [x["net"] for x in taken]
        total_net = sum(nets)
        winrate = 100.0 * sum(x["win_flag"] for x in taken) / n
        dir_acc = 100.0 * sum(x["dir_ok"] for x in taken) / n
        mean_net = total_net / n
    else:
        total_net = winrate = dir_acc = mean_net = 0.0
    stats = {
        "config": name, "min_corr": cfg["min_corr"], "win": win,
        "cost_penalty": cfg["cost_penalty"], "effective_min_corr": round(eff_mc, 4),
        "n_scanned": n_scanned, "n_neutral": n_neutral, "n_trades": n,
        "trade_rate_pct": round(100.0 * n / n_scanned, 2) if n_scanned else 0.0,
        "winrate_pct": round(winrate, 1), "dir_acc_pct": round(dir_acc, 1),
        "total_net": round(total_net, 2), "mean_net": round(mean_net, 4),
        "scan_sec": round(dur, 1),
    }
    if verbose:
        print(f"[{name}] 扫描 {n_scanned} 时刻 → 开仓 {n} 笔（成交率 {stats['trade_rate_pct']}%）"
              f" | 胜率 {stats['winrate_pct']}% 方向准确 {stats['dir_acc_pct']}%"
              f" | 累计净 {stats['total_net']:+.2f}u 均净 {stats['mean_net']:+.4f}u"
              f" | {dur:.1f}s")
    return stats, taken


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", default=os.path.join(HERE, "stock_db_1h.json"))
    ap.add_argument("--interval", default="1h")
    ap.add_argument("--btc-bars", type=int, default=1000)
    ap.add_argument("--horizon", type=int, default=12, help="固定持仓 1h 根数（同频）")
    ap.add_argument("--notional", type=float, default=50.0)
    ap.add_argument("--leverage", type=float, default=3.0)
    ap.add_argument("--fee-rate", type=float, default=FEE_RATE)
    ap.add_argument("--win-step", type=int, default=1, help="1h 宇宙很小，默认 1（全密度）")
    ap.add_argument("--topk", type=int, default=15)
    ap.add_argument("--out", default=None)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    print(f"[1h] 加载同频股票宇宙: {args.universe}")
    t0 = time.time()
    db = JsonStockDB(args.universe, min_points=61)
    print(f"[1h] 已加载 {db.size} 只，耗时 {time.time()-t0:.1f}s"
          + (f" | meta={db.meta}" if db.meta else ""))
    if db.meta:
        print(f"     宇宙来源: {db.meta.get('source')} / 频率: {db.meta.get('frequency')}")
        if db.meta.get("frequency") != "1h":
            print("     ⚠️ 注意：当前宇宙是占位频率（非真实 1h），绝对数值仅作管线演示；"
                  "请重连 westock MCP 后 `fetch_westock_1h.py --from-records` 重建再跑。")

    print(f"[1h] 拉取真实 BTC {args.interval} K 线 {args.btc_bars} 根 ...")
    try:
        btc = fetch_btc(args.interval, args.btc_bars)
        btc_src = "Binance data-api (真实)"
    except Exception as e:
        np.random.seed(args.seed)
        btc = synth_btc_like(db, args.btc_bars)
        btc_src = f"合成回退 (fetch 失败: {e})"
    print(f"[1h] BTC {len(btc)} 根：{btc[0]:.1f} → {btc[-1]:.1f}  来源={btc_src}")

    print(f"[1h] 同频回测 horizon={args.horizon} 1h | 名义 {args.notional}u × {args.leverage}X"
          f" | 费率 {args.fee_rate} | win_step={args.win_step}")
    print("=" * 78)

    results, trades_by_cfg = {}, {}
    for name, cfg in CONFIGS.items():
        stats, taken = run_config(name, cfg, db, btc, args.horizon, args.notional,
                                   args.leverage, args.fee_rate, args.win_step, args.topk,
                                   verbose=True)
        results[name] = stats
        trades_by_cfg[name] = taken
        print("-" * 78)

    base, tuned = results["BASELINE"], results["TUNED"]
    d_net = tuned["total_net"] - base["total_net"]
    d_mean = tuned["mean_net"] - base["mean_net"]
    d_win = tuned["winrate_pct"] - base["winrate_pct"]
    d_n = tuned["n_trades"] - base["n_trades"]

    print("同频 1h 对比汇总（TUNED − BASELINE）")
    print(f"  开仓笔数:   {base['n_trades']:>6} → {tuned['n_trades']:>6}   Δ={d_n:+d}")
    print(f"  胜率:       {base['winrate_pct']:>6.1f}% → {tuned['winrate_pct']:>6.1f}%   Δ={d_win:+.1f}pt")
    print(f"  方向准确率: {base['dir_acc_pct']:>6.1f}% → {tuned['dir_acc_pct']:>6.1f}%")
    print(f"  累计净收益: {base['total_net']:>+8.2f}u → {tuned['total_net']:>+8.2f}u   Δ={d_net:+.2f}u")
    print(f"  单笔均净:   {base['mean_net']:>+8.4f}u → {tuned['mean_net']:>+8.4f}u   Δ={d_mean:+.4f}u")
    print(f"  结论: 单笔期望 {'改善（负期望减轻/转正）' if d_mean > 0 else '未改善'}"
          f"（Δ均净 {d_mean:+.4f}u）")
    print("=" * 78)

    out = args.out or os.path.join(HERE, "backtest_1h_result.json")
    payload = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "scope": "same-frequency 1h (westock 1h universe + BTC 1h)",
        "btc_source": btc_src,
        "universe_meta": db.meta,
        "params": {
            "db_size": db.size, "btc_bars": len(btc), "interval": args.interval,
            "horizon": args.horizon, "notional": args.notional, "leverage": args.leverage,
            "fee_rate": args.fee_rate, "win_step": args.win_step, "topk": args.topk,
            "COST_K": COST_K,
        },
        "results": results,
        "delta_tuned_minus_baseline": {
            "n_trades": d_n, "winrate_pct": round(d_win, 1),
            "total_net": round(d_net, 2), "mean_net": round(d_mean, 4),
            "expectation_improved": bool(d_mean > 0),
        },
    }
    with open(out, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"[1h] 结果已保存: {out}")


if __name__ == "__main__":
    main()
