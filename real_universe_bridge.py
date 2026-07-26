# -*- coding: utf-8 -*-
"""
真实股票宇宙 · BTC↔股票镜像 桥接服务（WebSocket + HTTP）
=========================================================
把「独立面板」升级为「可加载真实 53k 股票宇宙的版本」的服务端。

职责
----
1. 加载真实全球股票宇宙（global_stock_db → 53k npz），用 MatrixMatcher 做矩阵化全库匹配。
2. 运行镜像策略循环（开仓 / SBD 共识清盘 / 移动跟踪止盈 / 动态跟涨止损 / 周期强平），
   含 2026-07-25 调参：min_corr↑、win↓(缩短窗口)、cost_penalty(成本惩罚)。
3. WebSocket(默认 8766) 向面板推送：BTC 窗口 / 匹配(真实股票) / 持仓 / 成交 / 权益曲线；
   并接收面板下发的 config / action。
4. HTTP(默认 8765) 托管升级后的面板，并提供 /api/state|fills|equity|session 供轮询/导出。
5. 本地落盘：runtime/fills.csv + fills.json（成交明细）、runtime/equity.csv（权益曲线）、
   runtime/session.json（最新快照）。面板侧也有 localStorage 落盘，二者互补。

数据源
------
- 默认 --sim：用确定性随机游走生成 BTC，使服务在任意环境（含离线）都能跑通演示与纸面测试。
- --live：从 Binance fapi 拉真实 BTC 1h K 线做匹配窗口、实时 ticker 做持仓管理（需联网）。
无论哪种，被匹配的「股票宇宙」都是真实 53k。

运行
----
  python real_universe_bridge.py                 # 全量 53k + sim BTC
  python real_universe_bridge.py --limit 5000   # 仅加载前 5000 只（更快）
  python real_universe_bridge.py --live          # 真实 BTC 行情
  python real_universe_bridge.py --win 30 --min-corr 0.95 --cost-penalty 1.5
"""

import os
import sys
import json
import time
import math
import asyncio
import threading
import datetime
import argparse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.join(HERE, "engine_core")
sys.path.insert(0, CORE)

import numpy as np
import websockets  # noqa: E402

from global_stock_db import GlobalStockDB  # noqa: E402
from matrix_matcher import MatrixMatcher  # noqa: E402
from matcher import zscore, pearson, ret_std  # noqa: E402


def resample(xs, m):
    """线性重采样到长度 m（与面板一致）。"""
    n = len(xs)
    if n == 0 or m <= 0:
        return []
    if n == 1:
        return [xs[0]] * m
    out = []
    for i in range(m):
        t = i * (n - 1) / (m - 1) if m > 1 else 0
        lo = int(math.floor(t))
        hi = min(lo + 1, n - 1)
        fr = t - lo
        out.append(xs[lo] * (1 - fr) + xs[hi] * fr)
    return out

REST = "https://fapi.binance.com"
CACHE_DEFAULT = r"C:/Users/diaoli/WorkBuddy/2026-06-28-13-48-25/btc_match_cache"

# ---------------- 调参默认值（2026-07-25 在 btc_stock_mirror 基础上继续调） ----------------
# 相对基线(0.93/60/无成本惩罚) 的改善方向：
#   min_corr   0.93 -> 0.95   (提高质量门槛 / 降频提质)
#   win        60   -> 30     (缩短窗口，更贴合 BTC 小时级结构、更灵敏)
#   cost_penalty 0 -> 1.5     (成本惩罚：把 min_corr 门槛按手续费等比例抬高，过滤低质微利单)
DEFAULT_CFG = {
    "leverage": 3,
    "notional": 50,
    "tp_pct": 1.0,
    "sl_pct": 1.0,
    "T": 2.5,
    "trail_dist": 2.5,
    "trailing": True,
    "paper": True,
    "force_sim": False,
    "fee_rate": 0.0004,
    "min_corr": 0.95,        # 提高
    "win": 30,               # 缩短窗口
    "cost_penalty": 1.5,     # 成本惩罚(启用)
    "use_segments": False,
    "use_ratchet": False,
    "ratchet_pct": 3.0,
}
# 成本惩罚换算系数：effective_min_corr = min_corr + cost_penalty * fee_rate * COST_K
COST_K = 20.0


# ==================== 数学工具（与 matcher / 面板一致） ====================
def atr_frac(highs, lows, closes, period=14):
    if len(closes) < period + 1:
        return 0.0
    trs = []
    for i in range(1, len(closes)):
        h, l, cp = highs[i], lows[i], closes[i - 1]
        trs.append(max(h - l, abs(h - cp), abs(l - cp)))
    atr = sum(trs[-period:]) / period
    return atr / closes[-1] if closes[-1] else 0.0


# ==================== 引擎 ====================
class BridgeEngine:
    def __init__(self, cfg, db, mm, live=False, loop=None, runtime_dir=None):
        self.cfg = dict(cfg)
        self.db = db
        self.mm = mm
        self.live = live
        self.loop = loop
        self.runtime_dir = runtime_dir or os.path.join(HERE, "runtime")
        os.makedirs(self.runtime_dir, exist_ok=True)

        self.running = False
        self.feed = "sim" if not live else "live"
        self.last_price = 60000.0
        self.btc_hist = []
        self.win = self.cfg["win"]
        self.sigma_btc = 0.006
        self.pos = None
        self.trades = []
        self.n_filled = 0  # 已成交(开仓)合约计数：开仓即 +1，与平仓无关
        self.match = None
        self.cum_net = 0.0
        self.equity_series = []  # [[ts_epoch, cum_net], ...]
        self.last_code = None
        self.last_hour_id = None
        self._hold_prices = []
        self._hold_post = None
        self.log = []
        self._lock = threading.RLock()
        self._timer = None
        self._sim_rng = np.random.default_rng(20260725)
        self._sim_idx = 0

        # 落盘句柄
        self.fills_csv = os.path.join(self.runtime_dir, "fills.csv")
        self.fills_json = os.path.join(self.runtime_dir, "fills.json")
        self.equity_csv = os.path.join(self.runtime_dir, "equity.csv")
        self.session_json = os.path.join(self.runtime_dir, "session.json")
        if not os.path.exists(self.fills_csv):
            with open(self.fills_csv, "w", encoding="utf-8") as f:
                f.write("open_ts,exit_ts,side,code,entry,exit,reason,pnl_pct,net_usdt,fee_usdt,leverage,fit\n")
        if not os.path.exists(self.equity_csv):
            with open(self.equity_csv, "w", encoding="utf-8") as f:
                f.write("ts_epoch,ts,cum_net,n_trades\n")

    # ---------- 日志 ----------
    def _log(self, msg):
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        line = "[%s] %s" % (ts, msg)
        with self._lock:
            self.log.insert(0, line)
            self.log = self.log[:80]
        print(line, flush=True)

    # ---------- 行情 ----------
    def _sim_step(self):
        # 确定性随机游走（含轻微周期结构），每 tick 推进一个价格点
        p = self.last_price
        shock = self._sim_rng.normal(0, 1)
        drift = 0.0003 * math.sin(self._sim_idx / 40.0)
        p *= (1.0 + 0.0015 * shock + drift)
        self.last_price = round(p, 1)
        self._sim_idx += 1
        return self.last_price

    def current_window(self):
        """返回 (window_list, sigma)。sim 直接取滚动窗口；live 拉真实 K 线。"""
        if self.live:
            try:
                url = "%s/fapi/v1/klines?symbol=BTCUSDT&interval=1h&limit=%d" % (REST, self.win + 5)
                req = urllib.request.Request(url, headers={"User-Agent": "btc-mirror/1.0"})
                with urllib.request.urlopen(req, timeout=15) as r:
                    data = json.loads(r.read().decode("utf-8"))
                closes = [float(k[4]) for k in data]
                highs = [float(k[2]) for k in data]
                lows = [float(k[3]) for k in data]
                self.last_price = closes[-1]
                self.sigma_btc = atr_frac(highs, lows, closes) or 0.006
                return closes[-self.win:], self.sigma_btc
            except Exception as e:
                self._log("live K线获取失败: %s，回退最近窗口" % e)
                return (self.btc_hist[-self.win:] if len(self.btc_hist) >= self.win else [self.last_price] * self.win), self.sigma_btc
        else:
            return self.btc_hist[-self.win:], self.sigma_btc

    def _live_tick_price(self):
        try:
            url = "%s/fapi/v1/ticker/price?symbol=BTCUSDT" % REST
            req = urllib.request.Request(url, headers={"User-Agent": "btc-mirror/1.0"})
            with urllib.request.urlopen(req, timeout=10) as r:
                return float(json.loads(r.read().decode("utf-8"))["price"])
        except Exception:
            return None

    # ---------- 有效 min_corr（含成本惩罚） ----------
    def effective_min_corr(self):
        cp = self.cfg.get("cost_penalty", 0.0) or 0.0
        return self.cfg["min_corr"] + cp * self.cfg["fee_rate"] * COST_K

    # ---------- 匹配 ----------
    def _match(self, window):
        try:
            res = self.mm.match(
                list(window), topk=15, dtw_band=18,
                exclude_code=self.last_code if self.last_code else None,
            )
            return res
        except Exception as e:
            self._log("匹配失败: %s" % e)
            return None

    # ---------- 开仓周期 ----------
    def open_new_cycle(self, price):
        window, sigma = self.current_window()
        if len(window) < self.win:
            return
        self.sigma_btc = sigma
        hour_id = int(time.time() // 75)  # sim 周期 ~75s
        exclude = self.last_code if hour_id == self.last_hour_id else None
        m = self._match(window)
        if m is None:
            return
        self.match = m
        self._hold_post = list(m.post_raw)
        self.last_code = m.stock["code"]
        self.last_hour_id = hour_id

        side = m.side
        if side == 0:
            self._log("匹配 %s 方向中性，本周期观望" % m.stock["code"])
            return
        emc = self.effective_min_corr()
        if abs(m.corr_r) < emc:
            self._log("匹配 %s 质量不足(|corr|=%.3f<%.3f[含成本惩罚])，观望"
                      % (m.stock["code"], abs(m.corr_r), emc))
            return
        entry = price
        sigma_proj = self.sigma_btc * m.vol_ratio
        band_frac = self.cfg["T"] * sigma_proj
        if side > 0:
            sl_price = entry * (1 - self.cfg["sl_pct"] / 100.0)
            sbd_price = entry * (1 - band_frac)
        else:
            sl_price = entry * (1 + self.cfg["sl_pct"] / 100.0)
            sbd_price = entry * (1 + band_frac)

        with self._lock:
            self.pos = {
                "side": side, "entry": entry, "notional": self.cfg["notional"],
                "leverage": self.cfg["leverage"], "qty": self.cfg["notional"] / entry,
                "sl_price": sl_price, "sl_init": sl_price, "sbd_price": sbd_price,
                "band_frac": band_frac, "sigma_proj": sigma_proj, "sigma_btc": self.sigma_btc,
                "trail_stop": entry, "trail_active": False, "peak_price": entry,
                "ratchet_on": False, "open_ts": time.time(), "peak_pnl_pct": 0.0,
                "phase": 0, "match_code": m.stock["code"],
            }
        self._hold_prices = [entry]
        self.n_filled = self.n_filled + 1   # 计数口径：合约一开仓(成交)即计入
        self._log("开仓 %s @ %.1f | 跟 %s | σ_proj=%.2f%% band=%.2f%% sl=%.2f%%"
                  % ("多" if side > 0 else "空", entry, m.stock["code"],
                     sigma_proj * 100, band_frac * 100, self.cfg["sl_pct"]))

    # ---------- 持仓管理 ----------
    def manage_position(self, price):
        with self._lock:
            p = self.pos
            if p is None:
                return
            side = p["side"]
            entry = p["entry"]
            self._hold_prices.append(price)
            if len(self._hold_prices) > 5000:
                self._hold_prices = self._hold_prices[-5000:]
            pnl_pct = (price / entry - 1) * 100 * p["leverage"] if side > 0 else (entry / price - 1) * 100 * p["leverage"]
            p["peak_pnl_pct"] = max(p["peak_pnl_pct"], pnl_pct)

            elapsed = time.time() - p["open_ts"]
            # 规则4：拐点短周期
            phase_factor = 1.0
            if self.cfg.get("use_segments") and self.match:
                segs = self.match.segments or []
                if segs:
                    prog = min(1.0, elapsed / 75.0)
                    idx = min(len(segs) - 1, int(prog * len(segs)))
                    p["phase"] = segs[idx]["sign"]
                else:
                    p["phase"] = 0
                phase_factor = 0.6 if (p["phase"] != 0 and p["phase"] != side) else 1.2
            else:
                p["phase"] = 0
            eff_sbd = entry + (p["sbd_price"] - entry) * phase_factor

            # 规则8：动态跟涨止损
            if side > 0:
                p["peak_price"] = max(p["peak_price"], price)
            else:
                p["peak_price"] = min(p["peak_price"], price)
            if self.cfg.get("use_ratchet"):
                r = (self.cfg.get("ratchet_pct", 3.0)) / 100.0
                if side > 0:
                    cand = p["peak_price"] * (1 - r)
                    if cand > p["sl_price"]:
                        if not p["ratchet_on"] and cand > p["sl_init"]:
                            p["ratchet_on"] = True
                            self._log("跟涨止损启动 sl↑ %.1f→%.1f" % (p["sl_price"], cand))
                        p["sl_price"] = cand
                else:
                    cand = p["peak_price"] * (1 + r)
                    if cand < p["sl_price"]:
                        if not p["ratchet_on"] and cand < p["sl_init"]:
                            p["ratchet_on"] = True
                            self._log("跟涨止损启动 sl↓ %.1f→%.1f" % (p["sl_price"], cand))
                        p["sl_price"] = cand

            hit_sl = (side > 0 and price <= p["sl_price"]) or (side < 0 and price >= p["sl_price"])
            hit_sbd = (side > 0 and price <= eff_sbd) or (side < 0 and price >= eff_sbd)
            if hit_sl:
                self.liquidate("跟涨止损锁盈" if p["ratchet_on"] else "硬止损触发", price)
                return
            if hit_sbd:
                self.liquidate("SBD共识清盘", price)
                return

            if self.cfg.get("trailing"):
                if not p["trail_active"] and pnl_pct >= self.cfg["tp_pct"]:
                    p["trail_active"] = True
                    p["trail_stop"] = price - side * self.cfg["trail_dist"] * p["sigma_btc"] * entry
                    self._log("跟踪止盈激活 @ pnl=%.2f%% trail=%.1f" % (pnl_pct, p["trail_stop"]))
                if p["trail_active"]:
                    new_stop = price - side * self.cfg["trail_dist"] * p["sigma_btc"] * entry
                    if side > 0:
                        p["trail_stop"] = max(p["trail_stop"], new_stop)
                        if price <= p["trail_stop"]:
                            self.liquidate("跟踪止盈离场", price)
                            return
                    else:
                        p["trail_stop"] = min(p["trail_stop"], new_stop)
                        if price >= p["trail_stop"]:
                            self.liquidate("跟踪止盈离场", price)
                            return
            if elapsed >= 75.0:
                self.liquidate("周期到时强平", price)
                return

    # ---------- 平仓 + 落盘 ----------
    def liquidate(self, reason, price):
        with self._lock:
            p = self.pos
            if p is None:
                return
            side = p["side"]
            entry = p["entry"]
            pnl_pct = (price / entry - 1) * 100 * p["leverage"] if side > 0 else (entry / price - 1) * 100 * p["leverage"]
            price_change_pct = (price / entry - 1) * 100 if side > 0 else (entry / price - 1) * 100
            pnl_usdt = p["notional"] * pnl_pct / 100.0
            fee_usdt = p["notional"] * p["leverage"] * self.cfg["fee_rate"] * 2.0
            net_usdt = pnl_usdt - fee_usdt
            self.cum_net += net_usdt

            # 吻合度 fit：持仓实际 BTC 走势 vs 匹配股票"后续周期"投影
            fit = None
            actual = self._hold_prices
            proj_full = resample(self._hold_post, len(actual)) if self._hold_post else []
            if actual and len(actual) >= 3 and len(proj_full) == len(actual):
                fit = pearson(zscore(actual), zscore(proj_full))
                if fit is not None and not math.isfinite(fit):
                    fit = None
            if fit is not None:
                fit = round(fit, 4)

            now = datetime.datetime.now()
            ts = now.strftime("%Y-%m-%d %H:%M:%S")
            ot = datetime.datetime.fromtimestamp(p["open_ts"])
            open_ts = ot.strftime("%Y-%m-%d %H:%M:%S")
            trade = {
                "ts": ts, "open_ts": open_ts, "side": "多" if side > 0 else "空",
                "code": p["match_code"], "entry": round(entry, 1), "exit": round(price, 1),
                "reason": reason, "pnl_pct": round(pnl_pct, 3), "price_change_pct": round(price_change_pct, 3),
                "pnl_usdt": round(pnl_usdt, 2),
                "fee_usdt": round(fee_usdt, 2), "net_usdt": round(net_usdt, 2),
                "notional": p["notional"], "leverage": p["leverage"], "fit": fit,
            }
            self.trades.insert(0, trade)
            self.trades = self.trades[:200]

            # 本地落盘
            with open(self.fills_csv, "a", encoding="utf-8") as f:
                f.write("%s,%s,%s,%s,%.1f,%.1f,%s,%.3f,%.2f,%.2f,%d,%s\n" % (
                    open_ts, ts, trade["side"], trade["code"], entry, price, reason,
                    pnl_pct, net_usdt, fee_usdt, p["leverage"], ("" if fit is None else ("%.4f" % fit))))
            try:
                with open(self.fills_json, "w", encoding="utf-8") as f:
                    json.dump(self.trades, f, ensure_ascii=False, indent=1)
            except Exception:
                pass
            # 权益曲线点
            t_epoch = time.time()
            self.equity_series.append([t_epoch, round(self.cum_net, 2)])
            if len(self.equity_series) > 5000:
                self.equity_series = self.equity_series[-5000:]
            with open(self.equity_csv, "a", encoding="utf-8") as f:
                f.write("%d,%s,%.2f,%d\n" % (int(t_epoch), ts, self.cum_net, len(self.trades)))

            self._log("平仓 [%s] %s 毛 %+.2fu 费 -%.2fu 净 %+.2fu"
                      % (reason, "多" if side > 0 else "空", pnl_usdt, fee_usdt, net_usdt))
            self.pos = None

    # ---------- 对外控制 ----------
    def start(self):
        if self.running:
            return
        self.running = True
        self._log("引擎启动（PAPER 纸面模拟 · 真实 %d 只股票宇宙）" % self.db.size)

    def pause(self):
        self.running = False
        self._log("引擎暂停")

    def force_close(self):
        if self.pos:
            self.liquidate("手动强平", self.last_price)
            self._log("手动强平当前持仓")

    def reset(self):
        self.pause()
        with self._lock:
            self.pos = None
            self.trades = []
            self.n_filled = 0
            self.match = None
            self.cum_net = 0.0
            self.equity_series = []
            self._hold_prices = []
            self._hold_post = None
            self.last_code = None
        self._log("状态重置（内存）")

    def apply_config(self, kw):
        with self._lock:
            rebuild = False
            for k, v in kw.items():
                if k in self.cfg:
                    if k == "win" and v != self.cfg["win"]:
                        rebuild = True
                    self.cfg[k] = v
            if rebuild:
                self._log("窗口 win=%d 变更，重建 MatrixMatcher..." % self.cfg["win"])
                self._rebuild_matcher()
        self._log("参数已更新: %s" % ", ".join("%s=%s" % (k, v) for k, v in kw.items() if k in self.cfg))

    def _rebuild_matcher(self):
        try:
            self.mm = MatrixMatcher(self.db, win=self.cfg["win"], win_step=self._win_step)
            self.win = self.cfg["win"]
        except Exception as e:
            self._log("MatrixMatcher 重建失败: %s" % e)

    # ---------- 主循环 ----------
    def run(self, tick_sec=1.0, cycle_match_interval=3.0):
        last_match = 0.0
        while True:
            try:
                if self.running:
                    if self.live:
                        px = self._live_tick_price()
                        if px:
                            self.last_price = px
                    else:
                        self._sim_step()
                    self.btc_hist.append(self.last_price)
                    if len(self.btc_hist) > 6000:
                        self.btc_hist = self.btc_hist[-6000:]
                    now = time.time()
                    if self.pos is None:
                        if now - last_match >= cycle_match_interval:
                            last_match = now
                            self.open_new_cycle(self.last_price)
                    else:
                        self.manage_position(self.last_price)
                    # 周期落盘 session 快照（轻量）
                    self._dump_session()
                    self._broadcast({"type": "tick", **self.snapshot()})
                else:
                    time.sleep(tick_sec)
            except Exception as e:
                self._log("循环异常: %s" % e)
                time.sleep(tick_sec)

    # ---------- 快照（与面板 snapshot() 字段对齐，便于面板复用渲染） ----------
    def snapshot(self):
        pos = None
        with self._lock:
            if self.pos:
                p = self.pos
                side = p["side"]
                entry = p["entry"]
                price = self.last_price
                pnl_pct = (price / entry - 1) * 100 * p["leverage"] if side > 0 else (entry / price - 1) * 100 * p["leverage"]
                pnl_usdt = p["notional"] * pnl_pct / 100.0
                elapsed = time.time() - p["open_ts"]
                pos = {
                    "side": side, "side_label": "做多 LONG" if side > 0 else "做空 SHORT",
                    "entry": round(entry, 1), "price": round(price, 1),
                    "notional": p["notional"], "leverage": p["leverage"], "qty": round(p["qty"], 6),
                    "pnl_pct": round(pnl_pct, 3), "pnl_usdt": round(pnl_usdt, 2),
                    "sl_price": round(p["sl_price"], 1), "sl_init": round(p["sl_init"], 1),
                    "peak_price": round(p["peak_price"], 1), "ratchet_on": p["ratchet_on"],
                    "sbd_price": round(p["sbd_price"], 1), "band_frac": round(p["band_frac"] * 100, 3),
                    "sigma_proj": round(p["sigma_proj"] * 100, 3), "sigma_btc": round(p["sigma_btc"] * 100, 3),
                    "trail_active": p["trail_active"], "trail_stop": round(p["trail_stop"], 1),
                    "elapsed_sec": int(elapsed), "remain_sec": max(0, int(75 - elapsed)),
                    "phase": p["phase"], "phase_label": {1: "顺势", -1: "逆势", 0: "中性"}[p["phase"]],
                    "match_code": p["match_code"],
                }
            match_d = self.match.to_dict() if self.match else None
            return {
                "running": self.running, "paper": self.cfg["paper"], "feed": self.feed,
                "price": round(self.last_price, 1) if self.last_price else None,
                "sigma_btc": round(self.sigma_btc * 100, 4),
                "config": dict(self.cfg),
                "effective_min_corr": round(self.effective_min_corr(), 4),
                "btc_closes": [round(x, 1) for x in self.btc_hist[-self.win:]],
                "btc_hist": [round(x, 1) for x in self.btc_hist[-400:]],
                "match": match_d, "position": pos,
                "trades": self.trades[:30], "log": self.log[:20],
                "n_filled": self.n_filled,
                "db_size": self.db.size,
                "equity": {
                    "cum_net": round(self.cum_net, 2),
                    "n_trades": len(self.trades),
                    "series": [[int(t), round(v, 2)] for t, v in self.equity_series[-200:]],
                },
                "persistence": {
                    "fills_csv": self.fills_csv, "fills_json": self.fills_json,
                    "equity_csv": self.equity_csv, "session_json": self.session_json,
                },
            }

    def _dump_session(self):
        try:
            with open(self.session_json, "w", encoding="utf-8") as f:
                json.dump(self.snapshot(), f, ensure_ascii=False, default=str)
        except Exception:
            pass

    def _broadcast(self, msg):
        if self.loop is None:
            return
        try:
            asyncio.run_coroutine_threadsafe(_broadcast_ws(msg), self.loop)
        except Exception:
            pass


# ==================== WebSocket ====================
CLIENTS = set()


async def _broadcast_ws(msg):
    dead = set()
    for ws in CLIENTS:
        try:
            await ws.send(json.dumps(msg, default=str))
        except Exception:
            dead.add(ws)
    for ws in dead:
        CLIENTS.discard(ws)


async def ws_handler(websocket, engine):
    CLIENTS.add(websocket)
    try:
        await websocket.send(json.dumps({"type": "hello", "db_size": engine.db.size,
                                         "config": engine.cfg, "server": "real_universe_bridge"}, default=str))
        async for message in websocket:
            try:
                data = json.loads(message)
            except Exception:
                continue
            t = data.get("type")
            if t == "config":
                engine.apply_config(data.get("config", {}))
            elif t == "action":
                a = data.get("action")
                if a == "start":
                    engine.start()
                elif a == "pause":
                    engine.pause()
                elif a == "close":
                    engine.force_close()
                elif a == "reset":
                    engine.reset()
    finally:
        CLIENTS.discard(websocket)


# ==================== HTTP（托管面板 + 状态/落盘接口） ====================
class HttpHandler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/panel", "/panel.html", "/standalone", "/standalone.html"):
            self._serve_file("BTC_Stock_Mirror_Standalone.html", "text/html; charset=utf-8")
        elif path == "/api/state":
            self._send(200, ENGINE.snapshot())
        elif path == "/api/fills":
            self._send(200, {"trades": ENGINE.trades, "file": ENGINE.fills_json})
        elif path == "/api/equity":
            self._send(200, {"cum_net": ENGINE.cum_net, "n_trades": len(ENGINE.trades),
                             "series": ENGINE.equity_series, "file": ENGINE.equity_csv})
        elif path == "/api/session":
            self._send(200, ENGINE.snapshot())
        else:
            self._send(404, {"error": "not found"})

    def _serve_file(self, name, ctype):
        fp = os.path.join(HERE, name)
        if os.path.exists(fp):
            with open(fp, "rb") as f:
                self._send(200, f.read(), ctype)
        else:
            self._send(404, {"error": "file not found: %s" % name})

    def log_message(self, *args):
        pass


ENGINE = None


# ==================== 主入口 ====================
def main():
    global ENGINE
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--http-port", type=int, default=8765)
    ap.add_argument("--ws-port", type=int, default=8766)
    ap.add_argument("--limit", type=int, default=None,
                    help="加载前 N 只股票；默认 None=完整宇宙(约 48.6k 只，全量扫描)")
    ap.add_argument("--full", action="store_true",
                    help="显式加载完整宇宙（默认即此行为，等价 --limit 不传；全量 53k 匹配）")
    ap.add_argument("--win", type=int, default=DEFAULT_CFG["win"])
    ap.add_argument("--win-step", type=int, default=3)
    ap.add_argument("--min-corr", type=float, default=DEFAULT_CFG["min_corr"])
    ap.add_argument("--cost-penalty", type=float, default=DEFAULT_CFG["cost_penalty"])
    ap.add_argument("--markets", default=None, help="逗号分隔市场前缀，如 US,HK")
    ap.add_argument("--cache-dir", default=CACHE_DEFAULT)
    ap.add_argument("--live", action="store_true", help="使用真实 Binance BTC 行情")
    ap.add_argument("--no-auto-start", action="store_true")
    args = ap.parse_args()

    # 加载真实股票宇宙（默认完整宇宙；--full 显式等价；--limit N 仅试点用）
    markets = args.markets.split(",") if args.markets else None
    eff_limit = None if args.full else args.limit   # None = 全量
    mode = "完整宇宙(全量扫描)" if eff_limit is None else ("前 %d 只" % eff_limit)
    print("[bridge] 加载真实股票宇宙 (%s, markets=%s) ..." % (mode, markets))
    t0 = time.time()
    db = GlobalStockDB(cache_dir=args.cache_dir, limit=eff_limit, markets=markets, min_points=121)
    print("[bridge] 已加载 %d 只（默认即完整宇宙），耗时 %.1fs" % (db.size, time.time() - t0))

    print("[bridge] 预计算 MatrixMatcher (win=%d, win_step=%d) ..." % (args.win, args.win_step))
    t0 = time.time()
    mm = MatrixMatcher(db, win=args.win, win_step=args.win_step, verbose=True)
    print("[bridge] MatrixMatcher 就绪，耗时 %.1fs" % (time.time() - t0))

    cfg = dict(DEFAULT_CFG)
    cfg["win"] = args.win
    cfg["min_corr"] = args.min_corr
    cfg["cost_penalty"] = args.cost_penalty

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    ENGINE = BridgeEngine(cfg, db, mm, live=args.live, loop=loop, runtime_dir=os.path.join(HERE, "runtime"))
    ENGINE._win_step = args.win_step
    if not args.no_auto_start:
        ENGINE.start()

    # 引擎线程（阻塞循环）
    t = threading.Thread(target=ENGINE.run, kwargs={"tick_sec": 1.0, "cycle_match_interval": 3.0}, daemon=True)
    t.start()

    # HTTP 服务线程
    httpd = ThreadingHTTPServer((args.host, args.http_port), HttpHandler)
    ht = threading.Thread(target=httpd.serve_forever, daemon=True)
    ht.start()
    print("[bridge] HTTP  面板:  http://%s:%d/   (WebSocket 8766)" % (args.host, args.http_port))

    # WebSocket 服务（asyncio）
    async def _serve():
        async with websockets.serve(lambda ws: ws_handler(ws, ENGINE), args.host, args.ws_port):
            print("[bridge] WebSocket: ws://%s:%d  (面板自动连接)" % (args.host, args.ws_port))
            await asyncio.Future()  # 永久运行

    try:
        loop.run_until_complete(_serve())
    except KeyboardInterrupt:
        print("\n[bridge] 已停止")


if __name__ == "__main__":
    main()
