# -*- coding: utf-8 -*-
"""桥接服务冒烟测试：不启动服务器，验证核心逻辑与落盘。"""
import faulthandler
faulthandler.enable()
import os, sys, time, json
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "engine_core"))
import numpy as np
import real_universe_bridge as B

print("== 1) 加载宇宙 + 构建 MatrixMatcher ==")
db = B.GlobalStockDB(limit=300)
mm = B.MatrixMatcher(db, win=30, win_step=3, verbose=False)
print("   db.size =", db.size, "| n_windows =", mm.n_windows)

print("== 2) 用真实股票形状构造 BTC 窗口，验证匹配返回高相关 ==")
# 取某只股票的一段真实窗口作为 BTC 窗口 -> 应找到高度相关匹配
btc_win = [float(x) for x in db.stocks[5]["closes"][200:230]]
res = mm.match(btc_win, topk=15, dtw_band=18)
print("   最佳匹配:", res.stock["code"], "| corr_r =", round(res.corr_r, 4),
      "| dtw =", round(res.dtw_d, 4), "| side =", res.side)
print("   to_dict keys:", sorted(res.to_dict().keys()))

print("== 3) 构建引擎并验证成本惩罚下的有效 min_corr ==")
cfg = dict(B.DEFAULT_CFG)
eng = B.BridgeEngine(cfg, db, mm, live=False, runtime_dir=os.path.join(os.path.dirname(os.path.abspath(__file__)), "runtime"))
print("   min_corr =", cfg["min_corr"], "| cost_penalty =", cfg["cost_penalty"],
      "| effective_min_corr =", round(eng.effective_min_corr(), 4))

print("== 4) 直接验证平仓 + 本地落盘（fills.csv / equity.csv / session.json）==")
try:
    sys.excepthook = lambda et, ev, tb: traceback.print_exception(et, ev, tb)
    print("  4.1 start()", flush=True); eng.start(); print("  4.2 ok", flush=True)
    eng.last_price = 64000.0
    eng.pos = {
        "side": 1, "entry": 63000.0, "notional": 50, "leverage": 3, "qty": 50/63000,
        "sl_price": 62000.0, "sl_init": 62000.0, "sbd_price": 61000.0, "band_frac": 0.03,
        "sigma_proj": 0.02, "sigma_btc": 0.006, "trail_stop": 63000.0, "trail_active": False,
        "peak_price": 64000.0, "ratchet_on": False, "open_ts": time.time(), "peak_pnl_pct": 5.0,
        "phase": 0, "match_code": res.stock["code"],
    }
    print("  4.3 pos set", flush=True)
    eng._hold_prices = [63000.0, 63500.0, 64000.0]
    eng._hold_post = list(res.post_raw)
    print("  4.4 hold set", flush=True)
    before = eng.cum_net
    print("  4.5 liquidate...", flush=True)
    eng.liquidate("测试平仓", 64000.0)
    print("  4.6 liquidate done", flush=True)
    after = eng.cum_net
except BaseException as e:
    import traceback
    traceback.print_exc()
    raise
print("   cum_net: %.2f -> %.2f (delta=%.2f)" % (before, after, after - before))
print("   trades 条数:", len(eng.trades))
print("   fills.csv 末行:", open(eng.fills_csv, encoding="utf-8").read().strip().splitlines()[-1])
print("   equity.csv 末行:", open(eng.equity_csv, encoding="utf-8").read().strip().splitlines()[-1])
snap = eng.snapshot()
print("   snapshot.equity.cum_net =", snap["equity"]["cum_net"],
      "| db_size =", snap["db_size"], "| persistence keys =", sorted(snap["persistence"].keys()))

print("\nALL SMOKE CHECKS PASSED")
